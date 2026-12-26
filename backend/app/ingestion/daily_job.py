"""Daily DATA refresh — the one scheduled thing in an otherwise pull-model system.

Why this doesn't violate the no-scheduler rule (CLAUDE.md, decision 2026-06-11): that rule exists
to prevent **unattended LLM spend**, and ANALYST_ROADMAP.md:649 already carves out the exception —
"the daily data job costs $0 in LLM; the pull model stays for all LLM analysis." This job calls
`ingest_ticker(..., data_only=True)`, which skips every LLM-touching step (bootstrap, archetype,
transcripts, KPI extraction). It runs no agents, no scoring, no decision.

What it buys: post-earnings detection. `earnings_watch.py` compares the newest reported quarter
against the quarter the earnings agent actually analyzed — but only if the newest quarter has been
ingested. Without a daily refresh, nothing notices a company reported until you click something,
which is precisely the notification the badge is supposed to give you.

The result is a notification, never an action: the watchlist shows "reported — analysis is behind"
and you decide whether to spend the Opus call.
"""

import asyncio
import logging
from datetime import datetime, timezone

from sqlalchemy import select, text

from app.accountability.store import save_evidence
from app.monitoring import SWEEP, monitoring_names, record_check

from app.config import settings
from app.database import async_session
from app.models.stock import Stock

logger = logging.getLogger(__name__)

# Sequential with a small gap: this is a background job with no deadline, and yfinance/EDGAR both
# rate-limit. Being slow and polite is strictly better than being fast and throttled.
_PAUSE_BETWEEN_TICKERS = 2.0

_last_run: dict | None = None


def get_last_run() -> dict | None:
    """Status of the most recent daily refresh, for the UI to show when data was last touched."""
    return _last_run


async def run_daily_data_refresh(*, scheduled=False) -> dict:
    """Only one concurrent sweep, including simultaneous API and scheduled triggers."""
    # Transaction lock on a dedicated connection. A process exit releases the lock,
    # while the start receipt and each committed check survive.
    async with async_session.begin() as guard:
        acquired = await guard.scalar(text(
            "SELECT pg_try_advisory_xact_lock(hashtextextended('research:daily-refresh', 0))"))
        if not acquired:
            return {"status": "busy"}
        return await _refresh(scheduled)


async def _refresh(scheduled):
    global _last_run
    started = datetime.now(timezone.utc)
    async with async_session.begin() as db:
        tickers = await monitoring_names(db)
        known = set(await db.scalars(select(Stock.ticker).where(Stock.ticker.in_(tickers))))
        start = dict(kind=SWEEP, status="running", scheduled=scheduled, started_at=started.isoformat(),
                     tickers=len(tickers), symbols=tickers)
        run_id = (await save_evidence(db, start)).id

    logger.info("[daily] data-only refresh starting for %d ticker(s) — no LLM calls", len(tickers))

    from app.ingestion.pipeline import ingest_ticker

    ok, failed, degraded = 0, [], []
    for ticker in tickers:
        result = None
        try:
            # Leave an unlinked position in the denominator without enrolling it.
            if ticker in known:
                result = await ingest_ticker(ticker, data_only=True)
        except Exception:
            logger.exception("[daily] refresh failed for %s", ticker)
        try:
            async with async_session.begin() as db:
                receipt = await record_check(db, run_id, ticker, result, scheduled=scheduled)
            if receipt["status"] == "current":
                ok += 1
            else:
                (failed if receipt["status"] == "blocked" else degraded).append(ticker)
                logger.warning("[daily] %s %s: %s", ticker, receipt["status"], receipt["reason"])
        except Exception:
            # Never count a monitoring failure as healthy or discard earlier observations.
            logger.exception("[daily] failed to record %s", ticker)
            failed.append(ticker)
            try:
                async with async_session.begin() as db:
                    await record_check(db, run_id, ticker, None, scheduled=scheduled)
            except Exception:
                logger.exception("[daily] failed to record outage for %s", ticker)
        await asyncio.sleep(_PAUSE_BETWEEN_TICKERS)

    alert_status = "ok"
    # Report what newly went stale, so the reason for a badge appearing is in the logs.
    try:
        from app.earnings_watch import earnings_alerts
        async with async_session() as db:
            alerts = [a for a in await earnings_alerts(db, tickers) if a["stale"]]
        if alerts:
            logger.info(
                "[daily] %d name(s) now need an earnings refresh: %s",
                len(alerts), ", ".join(f"{a['ticker']} ({a['reason']})" for a in alerts),
            )
    except Exception:
        logger.exception("[daily] earnings-alert summary failed")
        alerts = []
        alert_status = "unavailable"

    finished = datetime.now(timezone.utc)
    status = ("blocked" if failed or alert_status != "ok" else
              "degraded" if degraded else "current" if tickers else "unknown")
    summary = dict(start, status=status, run_id=run_id, finished_at=finished.isoformat(), ok=ok,
                   failed=failed, degraded=degraded, alert_status=alert_status,
                   stale_after=[a["ticker"] for a in alerts] if alert_status == "ok" else None)
    async with async_session.begin() as db:
        await save_evidence(db, summary)
    _last_run = summary
    logger.info("[daily] refresh done in %.0fs — %d ok, %d degraded, %d failed",
                (finished - started).total_seconds(), ok, len(degraded), len(failed))

    if scheduled:
        try:
            from app.assessments.opportunities import capture_close
            await capture_close()
        except Exception:
            logger.exception("[daily] could not capture the weekly opportunity list")
    return _last_run


_scheduler = None


async def refresh_checkpoint_prices():
    """Refresh the full scoring window so later dividends/splits adjust both endpoints."""
    from app.ingestion.prices import ingest_prices
    from app.models.assessment import AssessmentRun
    from app.models.decision import StockDecision
    async with async_session() as db:
        names = set(await db.scalars(select(AssessmentRun.ticker).union(select(StockDecision.ticker))))
        # Only fetch sectors needed by the comparison. No company runs here.
        from app.house_review.registry import benchmark_symbols
        names.update(await benchmark_symbols(db))
    for ticker in ["SPY", *sorted(names - {"SPY"})]:
        try:
            async with async_session() as db:
                await ingest_prices(db, ticker, lookback_days=1200)
        except Exception:
            logger.exception("No new checkpoint prices for %s", ticker)
        await asyncio.sleep(_PAUSE_BETWEEN_TICKERS)


def start_scheduler() -> None:
    """Start the daily data job if enabled. Called from the FastAPI lifespan."""
    global _scheduler
    if not settings.daily_data_job:
        logger.info("[daily] data job disabled (DAILY_DATA_JOB=false) — nothing scheduled")
        return
    if _scheduler is not None:
        return

    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger

    _scheduler = AsyncIOScheduler(timezone=settings.daily_data_job_timezone)
    _scheduler.add_job(
        run_daily_data_refresh,
        CronTrigger(hour=settings.daily_data_job_hour, minute=0, timezone=settings.daily_data_job_timezone),
        id="daily_data_refresh", kwargs={"scheduled": True},
        # If the container was down at the trigger time, run once on the next opportunity rather
        # than firing a backlog of missed runs.
        misfire_grace_time=3600,
        coalesce=True,
        max_instances=1,
    )
    _scheduler.add_job(
        refresh_checkpoint_prices, CronTrigger(day_of_week="mon-fri", hour=17, minute=30,
                                              timezone="America/New_York"),
        id="checkpoint_prices", misfire_grace_time=21600, coalesce=True, max_instances=1)
    _scheduler.start()
    logger.info(
        "[daily] data-only refresh scheduled for %02d:00 %s (no LLM calls; analysis stays pull-model)",
        settings.daily_data_job_hour, settings.daily_data_job_timezone,
    )


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
