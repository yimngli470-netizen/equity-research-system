"""The two live analysts source their own evidence. No subscription calls."""
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.accountability.store import save_evidence
from app.assessments import worker
from app.assessments.history import begin_run, read_run
from app.assessments.research import INPUT_POLICY, make_request, matching_inputs
from app.models.assessment import AssessmentRun
from app.models.stock import Stock
from app.reconciliation.service import replay_run


def test_replay_requires_exact_inputs_for_the_original_contract():
    run = SimpleNamespace(id="sample", ticker="ABC", as_of=date(2026, 12, 21))
    facts = {"company": {"ticker": "ABC"}, "prior_daily_close": {"price": 98765}}
    old = {"run_id": run.id, "prompt": {"starting_facts": facts}}
    assert matching_inputs(run, old, facts)
    assert not matching_inputs(run, old, {**facts, "prior_daily_close": None})
    new = dict(facts, independent_inputs=INPUT_POLICY)
    job = make_request(run, "astra", "opus")
    assert matching_inputs(run, job, new)
    assert not matching_inputs(run, dict(job, run_id="other"), new)
    assert not matching_inputs(run, dict(job, schema={"description": "House Buy"}), new)
    assert not matching_inputs(run, dict(job, input_policy="unknown"), new)
    for change in (dict(ticker="ABD"), dict(starting_facts=new), dict(assignment="See House"),
                   dict(target_date="2030-12-21"), dict(as_of="2026-12-22")):
        assert not matching_inputs(run, dict(job, prompt={**job["prompt"], **change}), new)
    assert not matching_inputs(run, {"run_id": run.id, "prompt": {"starting_facts": new}}, new)


@pytest.mark.parametrize("author", ["opus", "astra"])
def test_stored_request_cannot_substitute_a_different_prompt(tmp_path, author):
    run = SimpleNamespace(id="example", ticker="ABC", as_of=date(2026, 12, 21))
    fresh = make_request(run, author, "opus")
    prior = dict(fresh, prompt=dict(fresh["prompt"], starting_facts={"price": 30}))
    worker.publish(tmp_path / "request.json", prior)
    with pytest.raises(ValueError, match="isolated assignment"):
        worker.frozen_request(tmp_path, fresh)
    assert worker.load(tmp_path / "request.json") == prior


async def test_both_workers_ignore_every_local_financial_and_opinion(db, engine, monkeypatch):
    db.add(Stock(ticker="FLKR", name="Private name", sector="Private sector", industry="Private industry"))
    await db.commit()
    a = await begin_run(db, "FLKR", uuid4())
    day = a.as_of
    evidence = await save_evidence(db, dict(
        independent_inputs=INPUT_POLICY,
        company={"ticker": "FLKR", "name": "Local firm name"},
        prior_daily_close={"price": 98765, "date": str(day)},
        financials=[{"revenue": 54321, "period_end_date": "2025-12-31"}],
        issuer_disclosures=[{"excerpt": "Local release"}], private_portfolio="owned",
        opinions={"house": "Strong Buy", "prior": "Sell"}))
    b = AssessmentRun(id=str(uuid4()), ticker="FLKR", as_of=day, event_at=a.event_at,
                      origin="batch_pipeline", evidence_id=evidence.id)
    db.add(b)
    await db.commit()
    sent = []
    monkeypatch.setattr(worker, "async_session", async_sessionmaker(engine, expire_on_commit=False))

    def collect(job):
        sent.append(job)
        answer = dict(stance="Hold", target_usd=55, sources=["https://example.org"],
                      report_markdown="Independent answer.", quote_usd=45, quote_date=str(day),
                      required_return_pct=8, scenarios_36m=None,
                      outlook_12m=dict(stance="Buy", driver="Independent outlook", target_usd=49))
        return worker.report_from_response(job, dict(job_id=worker.digest(job),
            at=datetime.now(timezone.utc).isoformat(), response=dict(answer=answer)))
    monkeypatch.setattr(worker, "collect", collect)
    for author in ("opus", "astra"):
        assert await worker.process_next(author, limit=2)
        assert not await worker.process_next(author)

    assert len(sent) == 4
    prompt = sent[0]["prompt"]
    assert all(r["prompt"] == prompt and r["schema"] == sent[0]["schema"] for r in sent)
    assert prompt["ticker"] == "FLKR" and prompt["as_of"] == str(day)
    assert set(prompt) == {"ticker", "as_of", "target_date", "outlook_date", "assignment", "output"}
    assert "supplied dated financials" not in prompt["assignment"]
    for run in (a, b):
        replay = await replay_run(db, run)
        for author in ("opus", "astra"):
            row = replay["reports"][author]
            assert row["status"] == "published" and row["verdict"] == "Hold"
            assert row["measures"]["receipt_matched"]
            assert not any(f["code"] in {"same_day_quote", "starting_evidence"} for f in row["findings"])
    saved = await read_run(db, "FLKR", b.id)
    assert saved["evidence"]["prior_daily_close"]["price"] == 98765
    assert all(r["body"]["input_policy"] == INPUT_POLICY and r["body"]["quote_usd"] == 45
               and r["body"]["outlook_12m"]["target_usd"] == 49 for r in saved["reports"])
