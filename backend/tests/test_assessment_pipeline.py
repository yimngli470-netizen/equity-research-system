"""Independent research is pull-only, fresh per explicit run and recoverable per analyst."""
import json
from uuid import uuid4, uuid5

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.assessments import worker
from app.assessments.research import decode_answer
from app.llm import astra_host
from app.models.assessment import AssessmentReport, AssessmentRun
from app.models.stock import Stock
from app.pipeline import runner


def fake_research(seen, fail=None):
    def collect(job):
        author = job["author"]
        seen.append(job)
        assert job["input_policy"] == "public-ticker-v1"
        assert set(job["prompt"]) == {"ticker", "assignment", "as_of", "target_date", "outlook_date", "output"}
        return {"status": "failed" if author == fail else "published",
                "model": job["model"], "event_at": worker.datetime.now(worker.timezone.utc),
                "verdict": None if author == fail else "Hold",
                "body": {"error": "subscription unavailable"} if author == fail else {"report_markdown": "Independent view."},
                "evidence": {"request": job}}
    return collect


@pytest.mark.asyncio
async def test_individual_clicks_and_delivery_retry(db, client, engine, monkeypatch):
    db.add(Stock(ticker="MU", name="Micron")); await db.commit()
    calls = []
    monkeypatch.setattr(worker, "async_session", async_sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(worker, "collect", fake_research(calls, "opus"))
    url = "/api/independent-assessments/MU/runs"
    first, second = str(uuid4()), str(uuid4())
    for key in [first, first, second]:
        response = await client.post(url, json={"request_id": key})
        assert response.status_code == 202 and response.json()["id"] == key
    for author in worker.AUTHORS:
        assert await worker.process_next(author) and await worker.process_next(author)
        assert not await worker.process_next(author)
    assert len(calls) == 4
    assert {r["run_id"] for r in calls} == {first, second}
    assert all(r["prompt"] == calls[0]["prompt"] for r in calls)
    assert (await client.get(f"{url}/{first}/status")).json() == {"astra":"published", "opus":"failed"}
    assert (await client.get(url)).json()[0]["id"] == second
    assert (await client.get(f"/api/independent-assessments/ABC/runs/{first}/status")).status_code == 404


@pytest.mark.asyncio
async def test_batch_registers_every_active_company_even_if_house_stops(db, client, engine, monkeypatch):
    db.add_all([Stock(ticker="MU", name="Micron"), Stock(ticker="JPM", name="JPMorgan"),
                Stock(ticker="OFF", name="Inactive", active=False)])
    await db.commit()
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    for module in (worker, runner):
        monkeypatch.setattr(module, "async_session", sessions)
    calls = []
    monkeypatch.setattr(worker, "collect", fake_research(calls))
    async def limited(ticker, run_id):
        return runner.TickerOutcome(ticker, False, "house quota", True)
    monkeypatch.setattr(runner, "_run_one", limited)
    monkeypatch.setattr(runner, "_state", runner.RunAllState())
    key = uuid4()
    for _ in range(2):
        result = await client.post("/api/pipeline/run-all", json={"concurrency": 1, "request_id": str(key)})
        assert result.json()["total"] == 2
    for author in worker.AUTHORS:
        while await worker.process_next(author):
            pass
    await runner._task
    assert runner.get_run_all_status()["assessments_finished"] == 4
    assert len(calls) == 4
    batch = (await db.scalars(select(AssessmentRun))).all()
    assert {(r.ticker, r.id) for r in batch} == {(s, str(uuid5(key,s))) for s in ("MU","JPM")}
    assert all(r.origin == "batch_pipeline" for r in batch)
    assert len((await db.scalars(select(AssessmentReport))).all()) == 6


def test_host_accepts_web_events_only_for_open_research():
    events = [{"type":"thread.started"}, {"type":"turn.started"},
              {"type":"item.completed","item":{"type":"web_search","query":"issuer earnings"}},
              {"type":"item.completed","item":{"type":"agent_message","text":"report"}},
              {"type":"turn.completed","usage":{}}]
    stream = "\n".join(map(json.dumps,events))
    calls = []
    assert astra_host.inspect_turn(stream,calls)[0] == "report" and len(calls) == 1
    with pytest.raises(ValueError):
        astra_host.inspect_turn(stream)
    events[2]["item"]["type"] = "command_execution"
    with pytest.raises(ValueError):
        astra_host.inspect_turn("\n".join(map(json.dumps,events)), [])


def test_conclusions_and_sources_are_preserved_or_rejected():
    row = dict(stance="Buy", report_markdown="Long-term cash flow case", target_usd=None, sources=["https://example.org"])
    assert decode_answer(json.dumps(row)) == row
    for patch in ({"sources":["javascript:alert(1)"]}, {"stance":"unknown"}, {"target_usd":False}):
        with pytest.raises(ValueError):
            decode_answer({**row,**patch})


def test_slow_opus_startup_holds_lock_across_polls(tmp_path, monkeypatch):
    import os
    locks = []
    def pending(argv, *, pass_fds, **_):
        assert pass_fds == (int(argv[-1]),)
        locks.append(os.dup(pass_fds[0]))  # model the inherited FD before exec finishes

    monkeypatch.setattr(worker.subprocess, "Popen", pending)
    job = {"run_id":str(uuid4())}
    try:
        for _ in range(5):
            assert worker.opus_result(tmp_path, job) is None
        assert len(locks) == 1
        assert worker.opus_result(tmp_path, {"run_id":str(uuid4())}) is None
        assert len(locks) == 2
    finally:
        for fd in locks:
            os.close(fd)


def test_opus_child_survives_coordinator_exit_and_publishes_once(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys
    import time

    fake = tmp_path / "claude"
    seen = tmp_path / "calls"
    fake.write_text("""#!/usr/local/bin/python
import json, os, sys, time
from pathlib import Path
args = sys.argv
assert args[args.index('--tools') + 1] == 'WebSearch,WebFetch'
assert 'ANTHROPIC_API_KEY' not in os.environ and os.getenv('CLAUDE_CODE_OAUTH_TOKEN') == 'fixture'
with Path(os.environ['TEST_CALLS']).open('a') as calls:
    print('fresh session', file=calls)
time.sleep(1)
print(json.dumps({'type':'assistant','message':{'model':'claude-opus-5','content':[
    {'type':'tool_use','name':'WebSearch','input':{'query':'company earnings'}}]}}))
answer = {'stance':'Hold','report_markdown':'Dated cash-flow analysis.','target_usd':123,'sources':['https://example.org/']}
print(json.dumps({'type':'result','subtype':'success','result':json.dumps(answer),'usage':{}}))
""".replace("#!/usr/local/bin/python", "#!" + sys.executable))
    fake.chmod(0o700)
    monkeypatch.setenv("ALPHABET_ASTRA_QUEUE", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path) + ":" + os.environ["PATH"])
    monkeypatch.setenv("TEST_CALLS", str(seen))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "fixture")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "must-be-removed")
    monkeypatch.setenv("LLM_BACKEND", "claude_code")
    job = {"kind":"independent-web-v1", "run_id":str(uuid4()), "author":"opus", "model":"claude-opus-5",
           "effort":"high", "prompt":{"target_date":"2029-12-03"}}
    snippet = "import json,sys; from app.assessments.worker import collect; collect(json.loads(sys.argv[1]))"
    subprocess.run([sys.executable,"-c",snippet,json.dumps(job)], check=True)
    deadline = time.monotonic() + 45
    result = None
    while time.monotonic() < deadline:
        result = worker.collect(job)
        if result:
            break
        time.sleep(.1)
    assert result and result["status"] == "published" and result["body"]["web_tool_calls"] == 1
    assert worker.collect(job) == result
    assert seen.read_text().splitlines() == ["fresh session"]
