"""No web access, no inference, no trades. Replay data-only and receipt boundaries."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.accountability.store import save_evidence
from app.assessments import worker
from app.config import settings
from app.ingestion import daily_job, pipeline
from app.kill_signals import evaluator
from app.kill_signals.observations import observation
from app.models.accountability import ResearchEvidence as Evidence
from app.models.analysis import AnalysisReport
from app.models.assessment import AssessmentReport, AssessmentRun
from app.models.financial import Financial
from app.models.kill_signal import KillSignalEvaluation as Evaluation, TickerKillSignal as Signal
from app.models.price import DailyPrice
from app.models.stock import Stock
from app.monitoring import (
    SWEEP, _warning_counts, evidence_changes, feed_health, job_status, last_refresh,
    monitoring_metrics, monitoring_summary, record_check,
)

NOW = datetime(2026, 12, 21, 12, 10, tzinfo=timezone.utc)
CLOSE = date(2026, 12, 18)
Q3 = date(2026, 9, 30)


def loaded(**kwargs):
    return pipeline.IngestionResult("ABC", prices=40, financials=6, valuation=True,
                                    analyst_estimates=2, news=1, **kwargs)


async def seed(db):
    stock = Stock(ticker="ABC", name="First")
    stmt = Financial(ticker="ABC", period="Q3", period_end_date=Q3, revenue=100,
                     source="edgar", filed_date=date(2026, 10, 25))
    quote = DailyPrice(ticker="ABC", date=CLOSE, close=100, adj_close=100,
                       low=99, high=101, open=100, volume=100)
    earnings = AnalysisReport(ticker="ABC", agent_type="earnings", report={}, run_date=date(2026, 11, 1),
                              input_fingerprint={"financials": str(Q3)})
    db.add_all([stock, stmt, quote, earnings])
    await db.commit()
    return stmt, quote


def test_required_optional_cached_and_holiday(monkeypatch):
    monkeypatch.setattr(settings, "fmp_api_key", "fake")
    now = datetime(2026, 12, 28, 12, 30, tzinfo=timezone.utc)
    last = date(2026, 12, 24)
    broken = loaded(errors=["earnings_surprises: HTTP 402 https://example.test/?secret=key"])
    status, reason, feeds = feed_health(broken, now, last, str(Q3), {})
    assert status == "degraded" and reason == "earnings surprises (subscription)"
    assert "secret" not in str(feeds) and feeds["prices"]["last_success_at"] == now.isoformat()
    assert feeds["earnings_surprises"]["last_success_at"] is None
    broken.errors.append("financials: verified currency required")
    status, reason, again = feed_health(broken, now + timedelta(minutes=1), last, str(Q3), feeds)
    assert status == "blocked" and "currency" in reason
    assert again["financials"]["last_success_at"] == now.isoformat()
    broken = loaded()
    broken.prices = 0
    assert feed_health(broken, now, last, str(Q3), {})[0] == "blocked"
    assert feed_health(loaded(), now, CLOSE, str(Q3), {})[2]["prices"]["state"] == "stale"


async def test_revision_preserved_across_outage_and_refresh(db, monkeypatch):
    monkeypatch.setattr(settings, "daily_data_job", True)
    monkeypatch.setattr(settings, "daily_data_job_hour", 7)
    monkeypatch.setattr(settings, "daily_data_job_timezone", "America/New_York")
    statement, quote = await seed(db)
    assert (await monitoring_summary(db, ["ABC"], now=NOW))["status"] == "unknown"
    one = await record_check(db, "a", "ABC", loaded(), checked=NOW, scheduled=True)
    assert one["changes"] == [] and one["status"] == "current"
    assert await record_check(db, "a", "ABC", None, checked=NOW) == one
    with pytest.raises(ValueError, match="Out-of-order"):
        await record_check(db, "late", "ABC", None, checked=NOW - timedelta(minutes=1))
    quote.close = 200
    statement.as_of = NOW.date()
    await db.flush()
    same = await record_check(db, "b", "ABC", loaded(), checked=NOW + timedelta(minutes=1))
    assert same["observation_id"] == one["observation_id"] and not same["changes"]
    statement.revenue = 101
    await db.flush()
    changed = await record_check(db, "c", "ABC", loaded(), checked=NOW + timedelta(minutes=2))
    assert changed["observation_id"] != one["observation_id"]
    assert changed["changes"][0]["fields"] == ["revenue"]
    assert (await db.get(Evidence, one["observation_id"])).payload["financials"][0]["revenue"] == 100
    outage = await record_check(db, "d", "ABC", None, checked=NOW + timedelta(minutes=3))
    assert outage["observation_id"] == changed["observation_id"] and outage["status"] == "blocked"
    same = await record_check(db, "e", "ABC", loaded(), checked=NOW + timedelta(minutes=4))
    assert same["changes"] == [] and same["pending"] == changed["changes"]
    await db.commit()
    before = await db.scalar(select(func.count()).select_from(Evidence))
    for _ in range(2):
        latest = await monitoring_summary(db, now=NOW + timedelta(minutes=5))
        assert latest["tickers"]["ABC"]["changes"][0]["kind"] == "correction"
        assert latest["status"] == "current"
    overdue = await monitoring_summary(db, now=NOW + timedelta(days=1, hours=2))
    assert overdue["status"] == "blocked"
    stats = await monitoring_metrics(db)
    assert stats["checked"] == stats["on_time"] == 1 and not stats["failed"]
    assert stats["confirmed"] is None
    assert before == await db.scalar(select(func.count()).select_from(Evidence))


async def test_new_results_and_warning_delay(db):
    await seed(db)
    await record_check(db, "a", "ABC", loaded(), checked=NOW)
    db.add(Financial(ticker="ABC", period="Q4", period_end_date=date(2026, 12, 31),
                     source="edgar", revenue=102, filed_date=date(2027, 1, 18)))
    later = NOW + timedelta(days=30)
    await db.flush()
    new = await record_check(db, "b", "ABC", loaded(), checked=later)
    assert new["changes"][0]["kind"] == "results"
    assert new["status"] == "blocked"  # still missing the latest close
    assert (await monitoring_metrics(db))["median_days_to_warning"] == 2


async def test_sweep_heartbeat_restart_and_busy(db, engine, client, monkeypatch):
    await seed(db)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(daily_job, "async_session", sessions)
    monkeypatch.setattr(daily_job, "_PAUSE_BETWEEN_TICKERS", 0)
    calls = []

    async def no_network(ticker, *, data_only):
        assert data_only is True
        calls.append(ticker)
        raise RuntimeError("outage")

    import sys
    async def fake_capture():
        calls.append("capture")
    monkeypatch.setitem(sys.modules, "app.assessments.opportunities", SimpleNamespace(capture_close=fake_capture))
    monkeypatch.setattr(pipeline, "ingest_ticker", no_network)
    async with sessions.begin() as guard:
        await guard.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('research:daily-refresh', 0))"))
        assert await daily_job.run_daily_data_refresh() == {"status": "busy"}
        assert calls == []
    run = await daily_job.run_daily_data_refresh()
    assert run["failed"] == ["ABC"] and run["ok"] == 0 and run["status"] == "blocked"
    assert calls == ["ABC"]
    run = await daily_job.run_daily_data_refresh(scheduled=True)
    monkeypatch.setattr(daily_job, "_last_run", None)
    status = (await client.get("/api/ingestion/daily-refresh/status")).json()
    assert status["run_id"] == run["run_id"] and status["monitoring"]["status"] == "blocked"
    assert calls == ["ABC", "ABC", "capture"]


async def test_interrupted_sweep_is_not_a_success(db):
    await save_evidence(db, dict(kind=SWEEP, status="running", started_at=NOW.isoformat()))
    assert (await last_refresh(db, NOW + timedelta(hours=2)))["status"] == "overdue"


async def test_interrupted_run_counts_unchecked_holdings_including_inactive_and_unlinked(db):
    from app.models.portfolio import PortfolioPosition
    from app.monitoring import monitoring_names

    await seed(db)
    db.add_all([Stock(ticker="XYZ", name="Held", active=False),
                Stock(ticker="OFF", name="Inactive", active=False),
                PortfolioPosition(ticker="ABC", shares=1),
                PortfolioPosition(ticker="XYZ", shares=1),
                PortfolioPosition(ticker="UNLINKED", shares=1)])
    await db.flush()
    names = await monitoring_names(db)
    assert names == ["ABC", "UNLINKED", "XYZ"]
    start = await save_evidence(db, dict(kind=SWEEP, status="running", scheduled=True,
                                         started_at=NOW.isoformat(), symbols=names))
    await record_check(db, start.id, "ABC", loaded(), checked=NOW, scheduled=True)
    stats = await monitoring_metrics(db)
    assert (stats["expected"], stats["checked"], stats["missing"]) == (3, 1, 2)
    held = await monitoring_metrics(db, ["XYZ"])
    assert (held["expected"], held["checked"], held["missing"]) == (1, 0, 1)
    assert await db.get(Stock, "UNLINKED") is None


async def test_guidance_cannot_trip_reported_threshold_and_original_is_replayable(db, monkeypatch):
    await seed(db)
    sig = Signal(ticker="ABC", signal="Reported margins below 20%", status="active", source="judge",
                 created_at=datetime(2020, 1, 1, tzinfo=timezone.utc))
    db.add(sig)
    await db.flush()
    db.add(Evaluation(ticker="ABC", signal_id=sig.id, period_end_date=Q3,
                      verdict="not_tripped", evidence_quote="Prior 21%", as_of=date(2026, 11, 1)))
    await db.commit()
    monkeypatch.setattr(evaluator, "settings", SimpleNamespace(llm_configured=True))
    def fake_call(*args):
        return {"evaluations": [{"id": sig.id, "verdict": "tripped", "evidence_quote": "Outlook 17%"}]}
    monkeypatch.setattr(evaluator, "_call", fake_call)
    assert await evaluator.evaluate_kill_signals(db, "ABC") == 0
    assert await evaluator.evaluate_kill_signals(db, "ABC", force=True) == 1
    assert sig.status == "active"
    version = await db.scalar(select(Evidence.payload).where(Evidence.payload["kind"].astext == "condition-review-v1"))
    assert (await db.get(Evidence, version["previous_id"])).payload["evaluation"]["evidence_quote"] == "Prior 21%"
    assert (await db.get(Evidence, version["verdict_id"])).payload["evaluation"]["verdict"] == "approaching"


def test_condition_versions_and_first_comparable_outcome():
    signal = dict(id=1, status="active", signal="Reported growth below 10%",
                  evaluation=dict(verdict="approaching", evidence_quote="We expect 9%"))
    before, after = observation(signal), observation(dict(signal, signal="Reported growth below 12%"))
    assert before["state"] == "guidance"
    assert evidence_changes({"conditions": [before]}, {"conditions": [after]})[0]["kind"] == "condition_changed"
    def sample(key, period, **states):
        return dict(observation_id=key, readings={k: dict(state=v, period=period) for k, v in states.items()})
    rows = [sample("a", "2026-06-30", x="guidance", y="near", z="clear", w="near"),
            sample("b", "2026-09-30", x="clear", y="breach", z="breach", w="unknown"),
            sample("c", "2026-09-30", x="breach")]
    assert _warning_counts(rows) == dict(confirmed=1, false_alarms=1, missed=1, unresolved=1)
    retrospective = dict(rows[0], period="2026-09-30")
    assert _warning_counts([retrospective, rows[1]])["confirmed"] is None
    assert _warning_counts([sample("a", "2026-06-30", y="unknown"), rows[1]])["missed"] is None


async def test_status_uses_request_order_and_author_scope(db):
    await seed(db)
    facts = await save_evidence(db, {"coverage_mode": "technical_house_only_v1"})
    run = AssessmentRun(id=str(uuid4()), as_of=NOW.date(), event_at=NOW, evidence_id=facts.id,
                        origin="batch_pipeline", ticker="ABC")
    db.add(run)
    await db.flush()
    db.add(AssessmentReport(id=str(uuid4()), run_id=run.id, status="failed", author="house", attempt=1,
                            body={"usage_limited": True, "error": "secret"}, event_at=NOW, evidence_id=facts.id))
    await db.commit()
    health = await monitoring_summary(db, ["ABC"], now=NOW + timedelta(minutes=1))
    jobs = health["tickers"]["ABC"]["jobs"]
    assert list(jobs) == ["house"] and jobs["house"]["status"] == "quota"
    assert "secret" not in str(jobs)
    assert job_status(run, None, NOW + timedelta(hours=2))["status"] == "overdue"


def test_worker_wont_redispatch_ambiguous_attempt(tmp_path, monkeypatch):
    job = {"run_id": str(uuid4())}
    worker.publish(tmp_path / "started.json", {"at": NOW.isoformat(), "request_id": worker.digest(job)})
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *a, **k: pytest.fail("redispatch"))
    first = worker.opus_result(tmp_path, job)
    assert "interrupted" in first["error"] and first == worker.opus_result(tmp_path, job)
    key = worker.digest(job)
    root = tmp_path / "queue"
    dest = root / "jobs" / key
    dest.mkdir(parents=True)
    (root / "independent-web-v1.enabled").touch()
    (root / "inbox").mkdir()
    worker.publish(dest / "started.json", {"started_at": NOW.isoformat()})
    with pytest.raises(ValueError, match="interrupted"):
        worker.astra_result(root, job)
    assert list((root / "inbox").iterdir()) == []


async def test_same_period_correction_clears_only_against_matching_reread(db):
    statement, _ = await seed(db)
    start = await record_check(db, "old", "ABC", loaded(), checked=NOW)
    statement.eps = 1.25
    await db.flush()
    revised = await record_check(db, "new", "ABC", loaded(), checked=NOW + timedelta(minutes=1))

    async def publish(at, identity):
        run = AssessmentRun(id=str(uuid4()), ticker="ABC", event_at=at, as_of=at.date(),
                            origin="company_pipeline", evidence_id=identity)
        db.add(run)
        await db.flush()
        db.add(AssessmentReport(id=str(uuid4()), run_id=run.id, status="published", author="house",
                                event_at=at, body={"status": "ready"}, evidence_id=identity, attempt=1))
        await db.commit()
        return (await monitoring_summary(db, ["ABC"], now=at))["tickers"]["ABC"]["changes"]

    assert (await publish(NOW + timedelta(minutes=2), start["observation_id"]))[0]["kind"] == "correction"
    assert await publish(NOW + timedelta(minutes=3), revised["observation_id"]) == []
    assert (await db.get(Evidence, start["observation_id"])).payload["financials"][0]["eps"] is None


async def test_new_current_report_material_and_repeat_are_separate(db):
    from app.models.document import Document

    await seed(db)
    await record_check(db, "old", "ABC", loaded(), checked=NOW)
    doc = Document(ticker="ABC", doc_type="current_report", date=NOW.date(),
                   title="Issuer filing", source_url="https://example.org/8k.htm",
                   content="Item 5.02 Departure of directors.")
    db.add(doc)
    await db.flush()
    new = await record_check(db, "new", "ABC", loaded(), checked=NOW + timedelta(minutes=1))
    assert new["changes"][0]["kind"] == "disclosure"
    repeat = await record_check(db, "again", "ABC", loaded(), checked=NOW + timedelta(minutes=2))
    assert not repeat["changes"] and repeat["pending"] == new["changes"]
    assert repeat["observation_id"] == new["observation_id"]


async def test_data_only_checks_issuer_once_and_keeps_nonfatal_failure(engine, monkeypatch):
    from app.ingestion import earnings_disclosures, reference_fx, segments

    async def available(*args):
        return 1
    calls = []
    async def unavailable(db, ticker):
        calls.append(ticker)
        raise RuntimeError("temporary failure")

    monkeypatch.setattr(pipeline, "async_session", async_sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(settings, "fmp_api_key", "")
    for key in ("_update_stock_info", "ingest_prices", "ingest_benchmark_prices", "filed_statements",
                "ingest_valuation", "ingest_news", "ingest_estimates_yf"):
        monkeypatch.setattr(pipeline, key, available)
    monkeypatch.setattr(reference_fx, "refresh_euro_reference", available)
    monkeypatch.setattr(earnings_disclosures, "ingest_disclosures", unavailable)
    monkeypatch.setattr(segments, "persist_segments", available)
    result = await pipeline.ingest_ticker("ABC", data_only=True)
    assert calls == ["ABC"]
    assert not result.errors and result.warnings[0].startswith("SEC earnings release")
    assert feed_health(result, NOW, CLOSE, str(Q3), {})[0] == "blocked"



def test_worker_busy_does_not_attempt_or_mutate(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "queue_root", lambda: tmp_path)
    job = {"run_id": str(uuid4()), "author": "opus"}
    path = tmp_path / "independent" / job["run_id"] / job["author"]
    monkeypatch.setattr(worker, "opus_result", lambda *args: pytest.fail("concurrent dispatch"))
    with worker.exclusive(path) as acquired:
        assert acquired
        assert worker.collect(job) is None
        assert sorted(p.name for p in path.iterdir()) == ["writer.lock"]
