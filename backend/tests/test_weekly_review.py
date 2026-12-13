"""No provider, broker or persistent portfolio is used here."""
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4, uuid5

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.assessments.history import record_report
from app.decision.presentation import EPS_DEFERRAL
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentRun
from app.models.portfolio import PortfolioPosition
from app.models.stock import Stock
from app.pipeline import portfolio_review as coordinator, weekly_review as weekly


START = date(2026, 12, 14)
WEEK = timedelta(weeks=1)


def test_pacific_week_and_year_boundary():
    assert weekly.rotation(START, START - WEEK) == (START, START)
    with pytest.raises(ValueError, match="not started"):
        weekly.rotation(START, START - WEEK, True)
    with pytest.raises(ValueError, match="Monday"):
        weekly.rotation(START + timedelta(days=1), START)
    sunday = datetime(2027, 1, 11, 7, 59, tzinfo=timezone.utc).astimezone(weekly.PACIFIC)
    assert weekly.rotation(START, sunday.date()) == (START + 3 * WEEK, START)
    assert weekly.rotation(START, date(2027, 1, 11)) == (START + 4 * WEEK,) * 2


def test_distribution_caps_volume_even_after_a_missed_week():
    for size in range(40):
        names = [str(i) for i in range(size)]
        groups, remaining = weekly.distribute(names, set(), {}, 4)
        assert not remaining and sum(groups, []) == names
        assert max(map(len, groups)) - min(map(len, groups)) <= 1
    groups, overflow = weekly.distribute(names[:16], set(), {"15": "transcript", "14": "reported"}, 3)
    assert [len(group) for group in groups] == [4, 4, 4]
    assert groups[0] == ["14", "15", "0", "1"]
    assert overflow == ["10", "11", "12", "13"]


@pytest.mark.asyncio
async def test_rotation_freezes_a_week_prioritizes_events_and_skips_sales(db, monkeypatch):
    names = [f"S{i:02}" for i in range(16)]
    db.add_all([PortfolioPosition(ticker=t, shares=1) for t in names])
    db.add(Stock(ticker="WATCH", name="Only on watchlist"))
    await db.commit()
    preview = await weekly.plan(db, START, START)
    assert preview["symbols"] == names[:4] and not preview["reserved"]
    assert await db.scalar(select(func.count()).select_from(ResearchEvidence)) == 0
    first = await weekly.plan(db, START, START, True)
    await db.commit()
    assert first["reserved"] and first["symbols"] == names[:4]
    await db.delete(await db.scalar(select(PortfolioPosition).where(PortfolioPosition.ticker == names[0])))
    db.add(PortfolioPosition(ticker="NEW", shares=1))
    await db.commit()

    async def alerts(db, held):
        return [{"ticker": t, "stale": True, "severity": "reported"} for t in ("S15", "S02")]
    monkeypatch.setattr(weekly, "earnings_alerts", alerts)
    again = await weekly.plan(db, START, START + timedelta(days=3), True)
    assert again["symbols"] == first["symbols"] and again["removed"] == ["S00"]
    assert await db.scalar(select(func.count()).select_from(ResearchEvidence)) == 1
    groups = [(await weekly.plan(db, START, START + i * WEEK, True))["symbols"] for i in range(1, 4)]
    assert groups[0][0] == "S15"
    assert all(len(g) == 4 for g in groups)
    assert len(set(sum(groups, []) + first["symbols"])) == 16
    assert "WATCH" not in sum(groups, []) and "S02" not in sum(groups, [])
    assert "NEW" in sum(groups, [])
    assert await db.scalar(select(func.count()).select_from(AssessmentRun)) == 0


@pytest.mark.asyncio
async def test_two_pairs_resume_without_duplicate_reports(engine, db, monkeypatch):
    names = ["A", "B", "C", "D"]
    db.add_all([Stock(ticker=t, name=t) for t in names])
    db.add_all([PortfolioPosition(ticker=t, shares=1) for t in names])
    await db.commit()
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(coordinator, "async_session", sessions)
    monkeypatch.setattr(coordinator.settings, "llm_backend", "claude_code")
    batch, seen, checkpoints = uuid4(), [], []

    async def refresh(t, data_only):
        assert data_only
        return SimpleNamespace(prices=0, financials=0, errors=[], warnings=[])

    async def fake_house(ticker, key):
        seen.append(ticker)
        async with sessions.begin() as session:
            for author in ("house", "opus", "astra"):
                await record_report(session, key, author, attempt=1, model=author,
                                    event_at=datetime.now(timezone.utc), status="published",
                                    verdict="HOLD", body={"report_markdown": EPS_DEFERRAL}, evidence={})
        return SimpleNamespace(ok=True)

    async def export(key, book):
        assert key == batch and book == names
        checkpoints.append(set(seen))
        if len(checkpoints) == 1:
            raise RuntimeError("simulated interruption")

    monkeypatch.setattr(coordinator, "ingest_ticker", refresh)
    monkeypatch.setattr(coordinator, "_run_one", fake_house)
    monkeypatch.setattr(coordinator, "export", export)
    with pytest.raises(RuntimeError, match="interruption"):
        await coordinator.review(batch, names)
    assert checkpoints == [{"A", "B"}]
    await coordinator.review(batch, names)
    await coordinator.review(batch, names)
    assert sorted(seen) == names
    assert await db.get(AssessmentRun, str(uuid5(batch, "C")))
    assert await db.scalar(select(func.count()).select_from(AssessmentRun)) == 4
    statuses = await weekly.results(db, batch, names)
    assert all(author["status"] == "published" for row in statuses.values() for author in row.values())
    assert statuses["A"]["house"]["label"] == "Needs review"


def test_no_paid_fallback_or_quota_wait_across_weeks(monkeypatch):
    monkeypatch.setattr(weekly.settings, "llm_backend", "api")
    with pytest.raises(RuntimeError, match="Claude subscription"):
        weekly.require_workers()
    end = datetime(2027, 1, 4, tzinfo=weekly.PACIFIC)
    coordinator.check_window(end, end - timedelta(seconds=1))
    with pytest.raises(RuntimeError, match="weekly boundary"):
        coordinator.check_window(end, end.astimezone(timezone.utc))
