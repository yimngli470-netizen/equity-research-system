"""Portfolio rollup of the same standing risks shown on the company page."""
from sqlalchemy import select
from app.kill_signals.baseline import status_expression

from app.models.kill_signal import KillSignalEvaluation as Evaluation, TickerKillSignal as Signal


async def thesis_alerts(db, tickers):
    """One read for the book. A triggered signal takes precedence over a warning."""
    verdict = (
        select(Evaluation.verdict)
        .where(Evaluation.signal_id == Signal.id, Evaluation.ticker == Signal.ticker)
        .order_by(Evaluation.period_end_date.desc(), Evaluation.id.desc())
        .limit(1).correlate(Signal).scalar_subquery()
    )
    stmt = select(Signal.ticker, status_expression(), verdict).where(
        Signal.ticker.in_(tickers), Signal.status.in_(("active", "tripped"))
    )
    triggered, near = set(), set()
    for ticker, status, latest in await db.execute(stmt):
        if status == "tripped":
            triggered.add(ticker)
        elif latest == "approaching":
            near.add(ticker)
    return {"tripped": sorted(triggered), "approaching": sorted(near - triggered)}
