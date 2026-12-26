"""Coverage jobs remain eligible for study 012 but never enter either analyst queue."""
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4, uuid5

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.assessments import worker
from app.assessments.history import begin_run, record_report
from app.assessments.performance import performance
from app.models.stock import Stock
from app.models.portfolio import PortfolioPosition
from app.pipeline import portfolio_review as runner, weekly_review, technical_coverage as coverage
from app.models.financial import Financial
from app.models.price import DailyPrice


@pytest.mark.asyncio
async def test_house_job_skips_workers_can_resume_and_manual_runs_stay_full(db, client, engine, monkeypatch):
    db.add(Stock(ticker="XYZ", name="Example"))
    await db.commit()
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    for module in (runner, worker):
        monkeypatch.setattr(module, "async_session", sessions)
    seen = []

    async def refresh(ticker, data_only):
        assert data_only
        return SimpleNamespace(prices=0, financials=0, warnings=[], errors=[])

    async def fake_house(ticker, key, *, house_only):
        assert house_only
        seen.append(ticker)
        async with sessions.begin() as session:
            await record_report(session, key, "house", status="published", model="house",
                                event_at=datetime.now(timezone.utc), verdict="HOLD",
                                body={"report_markdown": "House conclusion"}, evidence={})
        return SimpleNamespace(ok=True)

    monkeypatch.setattr(runner, "ingest_ticker", refresh)
    monkeypatch.setattr(runner, "_run_one", fake_house)
    batch = uuid4()
    key = str(uuid5(batch, "XYZ"))
    for _ in range(2):
        await runner.pair(batch, ["XYZ"], ["XYZ"], house_only=True)
    assert seen == ["XYZ"]
    from app.models.assessment import AssessmentRun
    at = (await db.get(AssessmentRun, key)).as_of
    usage = await coverage.coverage_usage(db, at)
    assert usage == dict(started=1, house_published=1, house_failed=0, pending=0,
                         independent_attempts=0, covered=["XYZ"], independent_requests_skipped=2)
    assert (await coverage.coverage_usage(db, at+timedelta(days=28)))["started"] == 0
    with pytest.raises(ValueError, match="scope"):
        await runner.pair(batch, ["XYZ"], ["XYZ"])
    url = "/api/independent-assessments/XYZ/runs"
    assert (await client.get(url)).json()[0]["house_only"]
    assert (await client.get(f"{url}/{key}")).json()["house_only"]
    expected = {"opus": "not_requested", "astra": "not_requested"}
    assert (await client.get(f"{url}/{key}/status")).json() == expected
    status = (await weekly_review.results(db, batch, ["XYZ"]))["XYZ"]
    assert status["house"]["status"] == "published" and expected.items() <= status.items()
    rows = [r for r in (await performance(db))["rows"] if r["key"] == key]
    assert [r["author"] for r in rows] == ["house"]
    with pytest.raises(ValueError, match="scope"):
        await begin_run(db, "XYZ", key, "batch_pipeline")
    await db.rollback()
    manual = uuid4()
    async with sessions.begin() as s:
        await begin_run(s, "XYZ", manual)
    dispatched = []

    async def intercept(job):
        dispatched.append((job["run_id"], job["author"]))
        return True

    monkeypatch.setattr(worker, "collect_and_save", intercept)
    for author in ("opus", "astra"):
        assert await worker.process_next(author, limit=1)
    assert dispatched == [(str(manual), a) for a in ("opus", "astra")]
    assert await coverage.coverage_usage(db, at) == usage


@pytest.mark.asyncio
async def test_quote_refresh_is_bounded_and_cannot_open_a_failed_slot(db, monkeypatch, tmp_path):
    from app.ingestion import prices
    import pandas as pd

    day = date.today()
    recent, old = day-timedelta(days=1), day-timedelta(days=10)
    names = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF"] + [f"T{i}" for i in range(17)]
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(dict(rules=dict(id="technical-010", model="gpt-6.3-astra", universe=names))))
    monkeypatch.setattr(coverage, "route_for", lambda t: dict(profile="bank" if t == "BBB" else "cycle"))
    def quote(t, d):
        return DailyPrice(ticker=t, date=d, open=10, high=10, low=10, close=10, adj_close=10, volume=10)
    for t in names[:6]:
        db.add(Stock(ticker=t, name=t))
        db.add(Financial(ticker=t, period="Q1", period_end_date=old, filed_date=recent, source="edgar"))
    db.add(PortfolioPosition(ticker="AAA", shares=1))
    db.add_all([quote("CCC", old), quote("EEE", recent)])
    await db.commit()
    seen = []
    def history(t, **kwargs):
        seen.append(t)
        if t != "CCC":
            raise OSError("quote unavailable")
        return pd.DataFrame({k: [20, 20] for k in ("Open", "High", "Low", "Close", "Adj Close", "Volume")},
                            index=pd.to_datetime([old, recent]))
    monkeypatch.setattr(prices.yf, "Ticker", lambda t: SimpleNamespace(history=lambda **kw: history(t, **kw)))
    preview = await coverage.plan(db, day, manifest=manifest)
    assert preview["symbols"] == preview["quotes_to_refresh"] == ["CCC", "DDD"]
    assert not seen and not preview["reserved"]
    saved = await coverage.plan(db, day, run=True, manifest=manifest)
    assert saved["symbols"] == saved["quote_refresh_attempted"] == seen == ["CCC", "DDD"]
    assert saved["excluded"] == ["DDD"] and saved["remaining"] == ["EEE", "FFF"]
    assert saved["latest"]["CCC"]["close"] == str(recent)
    from sqlalchemy import select
    assert await db.scalar(select(DailyPrice.close).where(DailyPrice.date == old)) == 10
    db.add(quote("DDD", recent))
    await db.commit()
    later = await coverage.plan(db, day, run=True, manifest=manifest)
    assert later["symbols"] == seen == ["CCC", "DDD"] and later["excluded"] == ["DDD"]
    assert not later["quotes_to_refresh"] and later["coverage_mode"] == "technical_house_only_v1"


@pytest.mark.asyncio
async def test_failed_and_pending_house_jobs_do_not_count_as_saved_requests(db):
    db.add(Stock(ticker="XYZ", name="Example"))
    await db.commit()
    run = await begin_run(db, "XYZ", uuid4(), "batch_pipeline", house_only=True)
    assert (await coverage.coverage_usage(db, run.as_of))["pending"] == 1
    await record_report(db, run.id, "house", status="failed", model="house", verdict=None,
                        event_at=datetime.now(timezone.utc), body={"error": "unavailable"}, evidence={})
    usage = await coverage.coverage_usage(db, run.as_of)
    assert usage["house_failed"] == 1 and usage["independent_requests_skipped"] == usage["pending"] == 0


@pytest.mark.asyncio
async def test_holding_and_single_click_cannot_be_downgraded(db):
    db.add(Stock(ticker="XYZ", name="Example"))
    db.add(PortfolioPosition(ticker="XYZ", shares=1))
    await db.commit()
    for origin in ("company_pipeline", "batch_pipeline"):
        with pytest.raises(ValueError):
            await begin_run(db, "XYZ", uuid4(), origin, house_only=True)


@pytest.mark.asyncio
async def test_explicit_house_refresh_is_separate_from_click_and_technical_coverage(db):
    from app.assessments.history import house_only_ids, requested_authors, MANUAL_HOUSE
    db.add(Stock(ticker="XYZ", name="Example"))
    db.add(PortfolioPosition(ticker="XYZ", shares=1))
    await db.commit()
    key = uuid4()
    run = await begin_run(db, "XYZ", key, house_refresh=True)
    assert run.id in await house_only_ids(db, [run.id])
    assert requested_authors({"coverage_mode": MANUAL_HOUSE}) == ("house",)
    assert requested_authors({}) == ("house", "opus", "astra")
    assert (await coverage.coverage_usage(db, run.as_of))["pending"] == 0
    with pytest.raises(ValueError):
        await begin_run(db, "XYZ", key)
    with pytest.raises(ValueError):
        await begin_run(db, "XYZ", uuid4(), "batch_pipeline", house_refresh=True)
