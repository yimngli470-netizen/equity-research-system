"""Offline screening is read-only. Duplicate or stale actions queue no pipeline."""
from datetime import date, datetime, timezone
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.api import universe
from app.models.financial import Financial
from app.models.price import DailyPrice
from app.models.score import StockScore
from app.models.stock import Stock
from app.universe import screen

NOW = datetime(2026, 12, 22, 14, tzinfo=timezone.utc)
DAY = date(2026, 12, 21)


async def setup_rows(db, monkeypatch):
    monkeypatch.setattr(screen, "load_snapshot", lambda: dict(as_of=str(DAY), tickers=["AAA"]))
    stock = Stock(ticker="AAA", name="Example", archetype="secular-grower", active=False,
                  coverage_tier="universe")
    score = StockScore(ticker="AAA", date=DAY, signal="BUY", growth_score=.5, profitability_score=.4,
                       valuation_score=.6, momentum_score=.6, sentiment_score=.5, risk_score=.5,
                       event_score=.5, composite_score=.5)
    db.add_all([stock, score, DailyPrice(ticker="AAA", date=DAY, open=100., close=101., high=102.,
                                       low=98., adj_close=101., volume=1000)])
    for quarter, end in enumerate(("2025-12-31","2026-03-31","2026-06-30","2026-09-30")):
        db.add(Financial(ticker="AAA", period=str(quarter), period_end_date=date.fromisoformat(end),
                         filed_date=date(2026, 11, 1), source="edgar", as_of=DAY, revenue=100., net_income=10.))
    await db.commit()
    return stock, score


async def test_freshness_and_cycle_checks_do_not_change_coverage(db, monkeypatch):
    pair = await setup_rows(db, monkeypatch)
    assert (await screen.checks(db, [pair], NOW))["AAA"]["screen_note"] is None
    pair[0].archetype = "cyclical-commodity"
    assert "8 consecutive" in (await screen.checks(db, [pair], NOW))["AAA"]["screen_note"]
    pair[0].archetype = "secular-grower"
    pair[1].date = date(2026, 12, 17)
    assert "predates" in (await screen.checks(db, [pair], NOW))["AAA"]["screen_note"]
    monkeypatch.setattr(screen, "load_snapshot", lambda: dict(as_of="2026-01-01", tickers=["AAA"]))
    rows = await universe.screen(db=db)
    assert rows[0].screen_note == "Index membership needs refresh"
    assert rows[0].active is False and rows[0].coverage_tier == "universe"


async def test_no_auto_enrollment_and_no_duplicate_jobs(db, monkeypatch):
    stock, _ = await setup_rows(db, monkeypatch)
    monkeypatch.setattr(universe, "_promotions", {})
    with patch.object(universe, "datetime", wraps=datetime) as clock, patch.object(universe, "asyncio") as aio:
        clock.now.return_value = NOW
        await universe.screen(db=db)
        with pytest.raises(HTTPException):
            await universe.promote("UNKNOWN", db)
        assert not aio.create_task.called
        stock.active = True
        await db.commit()
        with pytest.raises(HTTPException):
            await universe.promote("AAA", db)
        assert not aio.create_task.called
        stock.active = False
        await db.commit()
        aio.create_task.side_effect = lambda coroutine: coroutine.close()
        await universe.promote("AAA", db)
        with pytest.raises(HTTPException):
            await universe.promote("AAA", db)
        assert aio.create_task.call_count == 1
