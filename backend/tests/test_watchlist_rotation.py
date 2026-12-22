"""Watchlist reservations use the normal two independent queues. No real inference."""
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.accountability.store import save_evidence
from app.assessments import worker
from app.assessments.history import record_report
from app.models.financial import Financial
from app.models.portfolio import PortfolioPosition
from app.models.price import DailyPrice
from app.models.stock import Stock
from app.pipeline import portfolio_review as batches, technical_coverage as rotation


@pytest.fixture
def tuesday(monkeypatch):
    class Tuesday(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 22, 9, tzinfo=rotation.PACIFIC).astimezone(tz or timezone.utc)
    monkeypatch.setattr(rotation, "datetime", Tuesday)
    monkeypatch.setattr(rotation, "route_for", lambda t: {"profile": "structural"})
    return Tuesday.now(rotation.PACIFIC).date()


@pytest.mark.asyncio
async def test_watchlist_dispatch_and_resume(tuesday, db, engine, monkeypatch):
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    for module in (rotation, batches, worker):
        monkeypatch.setattr(module, "async_session", sessions)
    monkeypatch.setattr(batches, "check_window", lambda *args: None)
    for t in ("AAA", "BBB", "CCC"):
        db.add(Stock(ticker=t, name=t))
        db.add(Financial(ticker=t, period="Q1", period_end_date=tuesday-timedelta(days=28),
                         filed_date=tuesday-timedelta(days=1), source="edgar"))
        db.add(DailyPrice(ticker=t, date=tuesday, open=10, high=12, low=9, close=10, adj_close=10, volume=10))
    await db.commit()
    launches, checks, exports = [], [], []

    async def ingest(ticker, data_only):
        assert data_only
        if ticker == "BBB":
            # A watchlist name became a holding during the data fetch.
            async with sessions.begin() as s:
                s.add(PortfolioPosition(ticker=ticker, shares=1))
        return SimpleNamespace(prices=0, financials=0, errors=[], warnings=[])

    async def save(key, author):
        launches.append((key, author))
        async with sessions.begin() as s:
            await record_report(s, key, author, status="published", model=author,
                                event_at=datetime.now(timezone.utc), verdict="HOLD",
                                body={"report_markdown": author+" report"}, evidence={})

    async def collect(job):
        assert job["kind"] == "independent-web-v1"
        assert job["prompt"]["ticker"] == "AAA"
        assert "starting_facts" not in job["prompt"]
        if job["author"] == "astra":
            assert job["model"] == "gpt-6.3-astra"
        await save(job["run_id"], job["author"])
        return True

    async def house(ticker, key):
        assert ticker == "AAA"
        await save(key, "house")
        for author in ("opus", "astra"):
            assert await worker.process_next(author)
        return SimpleNamespace(ok=True)

    async def export(batch, names):
        exports.append(names)

    monkeypatch.setattr(rotation, "require_workers", lambda house_only=False: checks.append(house_only))
    monkeypatch.setattr(rotation, "export", export)
    monkeypatch.setattr(batches, "ingest_ticker", ingest)
    monkeypatch.setattr(batches, "_run_one", house)
    monkeypatch.setattr(worker, "collect_and_save", collect)
    await rotation.execute(False, watchlist=True)
    assert not launches and not checks
    for _ in range(2):
        await rotation.execute(True, watchlist=True)
    assert checks == [False, False]
    assert exports == [["AAA"], ["AAA"]]
    assert [author for _, author in launches] == ["house", "opus", "astra"]
    assert len({key for key, _ in launches}) == 1
    recap = await rotation.plan(db, tuesday, watchlist=True)
    assert recap["symbols"] == ["AAA", "BBB"] and recap["excluded"] == ["BBB"]
    assert recap["usage_28d"] == dict(started=1, authors={
        author: dict(published=1, failed=0, pending=0) for author in ("house", "opus", "astra")})
    assert (await rotation.watchlist_usage(db, tuesday+timedelta(days=28)))["started"] == 0


@pytest.mark.asyncio
async def test_old_reservation_remains_read_only(tuesday, db, engine, monkeypatch):
    monkeypatch.setattr(rotation, "async_session", async_sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(rotation, "require_workers", lambda: None)
    monkeypatch.setattr(rotation, "pair", lambda *args, **kwargs: pytest.fail("Legacy rerun"))
    db.add(Stock(ticker="AAA", name="Example"))
    db.add(Financial(ticker="AAA", period="Q1", period_end_date=tuesday-timedelta(days=28),
                     filed_date=tuesday-timedelta(days=1), source="edgar"))
    db.add(DailyPrice(ticker="AAA", date=tuesday, open=10, high=12, low=9, close=10, adj_close=10, volume=10))
    await save_evidence(db, dict(kind=rotation.WATCHLIST, day=str(tuesday), symbols=["AAA"],
                                 coverage_mode=rotation.HOUSE_ONLY, excluded=[]))
    await db.commit()
    await rotation.execute(True, watchlist=True)
    preview = await rotation.plan(db, tuesday, watchlist=True)
    assert preview["coverage_mode"] == rotation.HOUSE_ONLY and not preview["excluded"]
    assert preview["usage_28d"]["started"] == 0
