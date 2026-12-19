"""Run one book snapshot in pairs. Resume by supplying the same UUID and ordered symbols.

Initial independent requests are drained by the ordinary app workers. Only an
explicit subscription-limit rejection permits a new attempt, after the reset.
"""
import argparse
import asyncio
import fcntl
import logging
import re
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.assessments.history import begin_run, house_only_ids
from app.assessments.house import record_failure
from app.assessments.portfolio_audit import export
from app.assessments.worker import collect_and_save
from app.config import settings
from app.database import async_session
from app.ingestion.pipeline import ingest_ticker
from app.llm.astra_host import INDEPENDENT_MODEL
from app.llm.client import _is_usage_limit
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentReport, AssessmentRun
from app.models.portfolio import PortfolioPosition
from app.models.stock import Stock
from app.pipeline.runner import _run_one


def reset_at(at, message):
    # Unknown formats get a conservative five-hour cool-down. Never retry on a timer
    # when a weekly limit was reported without an interpretable reset date.
    match = re.search(r"resets?(?: at)?\s+(?:(\w+)\s+(\d+),?\s+)?(\d{1,2})(?::(\d\d))?(am|pm)\s*\(([^)]+)\)", message, re.I)
    if not match:
        return at + timedelta(hours=168 if "week" in message.lower() else 5)
    month, day, hour, minute, ap, zone = match.groups()
    local = at.astimezone(ZoneInfo(zone))
    goal = local.replace(hour=int(hour) % 12 + (12 if ap.lower() == "pm" else 0),
                         minute=int(minute or 0), second=0, microsecond=0)
    if month:
        goal = goal.replace(month=datetime.strptime(month[:3], "%b").month, day=int(day))
        if goal < local - timedelta(minutes=2):
            goal = goal.replace(year=goal.year + 1)
    elif goal < local - timedelta(minutes=2):
        goal += timedelta(days=1)
    return goal.astimezone(timezone.utc) + timedelta(minutes=2)


async def prepare(ticker, key, *, house_only=False, watchlist=False) -> bool:
    async with async_session() as db:
        existing = await db.get(AssessmentRun, str(key))
        if existing:
            if (existing.ticker != ticker or existing.origin != "batch_pipeline"
                    or house_only != (str(key) in await house_only_ids(db, [str(key)]))):
                raise ValueError("Batch identity or coverage scope changed")
            return True
    result = await ingest_ticker(ticker, data_only=True)
    print(ticker, "refresh", result.prices, result.financials, result.errors, result.warnings)
    async with async_session.begin() as db:
        if watchlist:
            # Ingestion can take minutes. Recheck before enqueuing any model.
            active = await db.scalar(select(Stock.active).where(Stock.ticker == ticker))
            held = await db.scalar(select(PortfolioPosition.id).where(PortfolioPosition.ticker == ticker))
            if not active or held is not None:
                return False
        await begin_run(db, ticker, key, "batch_pipeline", house_only=house_only)
    return True


async def perform(ticker, key, author, last, *, house_only=False):
    if author == "house":
        result = await _run_one(ticker, key, house_only=True) if house_only else await _run_one(ticker, key)
        if not result.ok:
            await record_failure(async_session, key, result.error, result.usage_limited)
        print(ticker, result)
    elif last:
        async with async_session() as db:
            saved = await db.get(ResearchEvidence, last.evidence_id)
            job = dict(saved.payload["request"], attempt=last.attempt + 1)
            assert job["author"] == "opus" and job["run_id"] == key
        while not await collect_and_save(job):
            await asyncio.sleep(6)


def check_window(until, at=None):
    if until and (at or datetime.now(timezone.utc)) >= until:
        raise RuntimeError("Review paused at the weekly boundary. Check the saved batch before proceeding.")


async def pair(batch, symbols, book, *, until=None, house_only=False, watchlist=False):
    check_window(until)
    keys = {t: uuid5(batch, t) for t in symbols}
    if watchlist and house_only:
        raise ValueError("Scheduled watchlist research requires all three authors")
    prepared = await asyncio.gather(*(prepare(t, key, house_only=house_only, watchlist=watchlist)
                                      for t, key in keys.items()))
    keys = {t: key for (t, key), ok in zip(keys.items(), prepared) if ok}
    if watchlist:
        book = list(keys)
    while keys:
        check_window(until)
        tasks, delays, pending, done = [], [], [], []
        async with async_session() as db:
            rows = await db.scalars(select(AssessmentReport).where(
                AssessmentReport.run_id.in_([str(k) for k in keys.values()])).order_by(AssessmentReport.attempt))
            latest = {(r.run_id, r.author): r for r in rows}
        for t, key in keys.items():
            for author in (("house",) if house_only else ("house", "opus", "astra")):
                last = latest.get((str(key), author))
                if last:
                    error = last.body.get("error", "")
                    # Retry an incomplete house JSON response only once. The smart cache
                    # retains completed stages and the rejected attempt remains in history.
                    malformed = author == "house" and last.attempt == 1 and any(
                        x in error for x in ("Expecting ',' delimiter", "Invalid control character",
                                             "Unterminated string", "Expecting property name"))
                    if malformed:
                        tasks.append((t, str(key), author, last))
                        continue
                    if (last.status == "published" or author == "astra"
                            or not (last.body.get("usage_limited") or _is_usage_limit(error))):
                        done.append((t, author, last.status, last.verdict, error[:120]))
                        continue
                    if last.attempt >= 4:
                        raise RuntimeError(f"Review repeated subscription blocks before continuing {t}/{author}")
                    wait = reset_at(last.event_at, error)
                    if wait > datetime.now(timezone.utc):
                        delays.append(wait)
                if not last and author != "house":
                    pending.append((t, author))
                else:
                    tasks.append((t, str(key), author, last))
        if delays:
            resume = max(delays)
            await export(batch, book)
            print("Subscription pause until", resume.isoformat())
            check_window(until, resume)
            await asyncio.sleep(max(1, (resume - datetime.now(timezone.utc)).total_seconds()))
        elif tasks:
            await asyncio.gather(*(perform(*args, house_only=house_only) for args in tasks))
        elif pending:
            await asyncio.sleep(10)
        else:
            print("Completed", done)
            break
    return list(keys)


async def review(batch, symbols, *, until=None):
    if settings.llm_backend != "claude_code" or INDEPENDENT_MODEL != "gpt-6.3-astra":
        raise RuntimeError("Expected Claude subscription and GPT-6.3 Astra")
    async with async_session() as db:
        held = set(await db.scalars(select(PortfolioPosition.ticker)))
    if set(symbols) - held or len(symbols) != len(set(symbols)):
        raise ValueError("Expected a unique ordered list from the book")
    for i in range(0, len(symbols), 2):
        print("Pair", symbols[i:i+2], datetime.now(timezone.utc))
        await pair(batch, symbols[i:i+2], symbols, until=until)
        await export(batch, symbols)


def coordinate(coro, *args):
    """Share the same exclusive lock for manual and scheduled reviews."""
    with open("/tmp/equity-portfolio-review.lock", "a") as stream:
        fcntl.flock(stream, fcntl.LOCK_NB | fcntl.LOCK_EX)
        asyncio.run(coro(*args))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", type=UUID, required=True)
    parser.add_argument("symbols", nargs="+")
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    coordinate(review, args.id, args.symbols)
