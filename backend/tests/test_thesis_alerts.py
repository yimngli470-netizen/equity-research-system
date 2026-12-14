from datetime import date

import pytest

from app.models.kill_signal import KillSignalEvaluation as Evaluation, TickerKillSignal as Signal
from app.portfolio.alerts import thesis_alerts


@pytest.mark.asyncio
async def test_only_current_portfolio_risks(db):
    async def add(ticker, status, verdicts=()):
        s = Signal(ticker=ticker, signal="Test " + status, source="judge", status=status)
        db.add(s)
        await db.flush()
        for month, verdict in verdicts:
            db.add(Evaluation(ticker=ticker, signal_id=s.id, verdict=verdict,
                              period_end_date=date(2025, month, 1)))
            await db.flush()

    await add("ONE", "tripped")
    await add("ONE", "active", [(1, "approaching")])
    await add("TWO", "active", [(1, "clear"), (4, "approaching")])
    await add("THREE", "dismissed", [(1, "approaching")])
    await add("FOUR", "active", [(4, "clear"), (1, "approaching")])
    await add("FIVE", "tripped")
    assert await thesis_alerts(db, ["ONE", "TWO", "THREE", "FOUR"]) == {
        "tripped": ["ONE"], "approaching": ["TWO"]
    }
