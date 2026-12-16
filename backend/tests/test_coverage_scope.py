"""Coverage jobs remain eligible for study 012 but never enter either analyst queue."""
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4, uuid5

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.assessments import worker
from app.assessments.history import begin_run, record_report
from app.assessments.performance import performance
from app.models.stock import Stock
from app.models.portfolio import PortfolioPosition
from app.pipeline import portfolio_review as runner, weekly_review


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


@pytest.mark.asyncio
async def test_holding_and_single_click_cannot_be_downgraded(db):
    db.add(Stock(ticker="XYZ", name="Example"))
    db.add(PortfolioPosition(ticker="XYZ", shares=1))
    await db.commit()
    for origin in ("company_pipeline", "batch_pipeline"):
        with pytest.raises(ValueError):
            await begin_run(db, "XYZ", uuid4(), origin, house_only=True)
