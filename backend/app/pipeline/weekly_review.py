"""Opt-in four-week portfolio rotation. Default invocation only previews the queue."""
import argparse
import asyncio
import json
import logging
from datetime import date, datetime, time, timedelta
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.accountability.store import lock, save_evidence
from app.assessments.history import read_run
from app.assessments.worker import queue_root
from app.config import settings
from app.database import async_session
from app.earnings_watch import earnings_alerts
from app.llm.astra_host import INDEPENDENT_MODEL
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentRun
from app.models.portfolio import PortfolioPosition
from app.pipeline.portfolio_review import coordinate, review

PACIFIC = ZoneInfo("America/Los_Angeles")
KIND = "weekly_portfolio_review"
WEEK = timedelta(weeks=1)


def rotation(start, today, run=False):
    if start.weekday():
        raise ValueError("Start must be a Monday")
    if run and today < start:
        raise ValueError("Portfolio rotation has not started")
    weeks = max(0, (today - start) // WEEK)
    return start + weeks * WEEK, start + (weeks // 4) * 4 * WEEK


def distribute(held, assigned, alerts, remaining_weeks):
    # held is in oldest-review-first order. Python's stable sort preserves that
    # order within an event class. New alerts can only move unassigned names.
    queue = sorted((t for t in held if t not in assigned),
                   key=lambda t: {"reported": 0, "transcript": 1}.get(alerts.get(t), 2))
    budget = (len(held) + 3) // 4
    groups = []
    for left in range(remaining_weeks, 0, -1):
        count = min(budget, (len(queue) + left - 1) // left)
        groups.append(queue[:count])
        queue = queue[count:]
    return groups, queue


async def plan(db, start, today, run=False):
    week, cycle = rotation(start, today, run)
    if run:
        await lock(db, KIND)
    rows = await db.scalars(select(ResearchEvidence.payload).where(
        ResearchEvidence.payload["kind"].astext == KIND,
        ResearchEvidence.payload["week"].astext.between(str(cycle), str(week))))
    saved = {}
    for payload in rows:
        if payload["week"] in saved or payload["start"] != str(start):
            raise RuntimeError("Conflicting weekly assignments. Review the saved rotation.")
        saved[payload["week"]] = payload["symbols"]

    latest = func.max(AssessmentRun.event_at).filter(AssessmentRun.origin != "archived_vintage")
    held = list(await db.scalars(select(PortfolioPosition.ticker)
        .outerjoin(AssessmentRun, PortfolioPosition.ticker == AssessmentRun.ticker)
        .group_by(PortfolioPosition.ticker)
        .order_by(latest.asc().nulls_first(), PortfolioPosition.ticker)))
    alerts = {a["ticker"]: a["severity"] for a in await earnings_alerts(db, held) if a["stale"]}
    current = saved.get(str(week))
    assigned = {t for group in saved.values() for t in group}
    left = 4 - (week - cycle) // WEEK
    groups, overflow = distribute(held, assigned, alerts, left - int(current is not None))
    if current is not None:
        groups.insert(0, current)
    elif run:
        # Commit the assignment before any worker starts. Retries use these exact
        # keys even if the first pair's reports or new filings change priorities.
        await save_evidence(db, {"kind": KIND, "start": str(start), "week": str(week),
                                 "symbols": groups[0], "alerts": alerts})
    return {"week": str(week), "cycle": str(cycle), "reserved": run or current is not None,
            "holdings": len(held), "symbols": groups[0], "alerts": alerts,
            "removed": [t for t in groups[0] if t not in held],
            "provisional": {str(week + i * WEEK): group for i, group in enumerate(groups[1:], 1)},
            "outside_capacity": overflow}


async def results(db, batch, symbols):
    out = {}
    for symbol in symbols:
        data = await read_run(db, symbol, str(uuid5(batch, symbol)))
        status = {author: "pending" if data else "unstarted" for author in ("house", "opus", "astra")}
        if data and data.get("house_only"):
            status.update(opus="not_requested", astra="not_requested")
        for r in sorted((data or {}).get("reports", []), key=lambda r: r["attempt"]):
            label = (r.get("house_view") or {}).get("label") or r["verdict"]
            status[r["author"]] = {"status": r["status"], "attempt": r["attempt"],
                                   "label": label, "targets": r["body"].get("targets", [])}
            if r["body"].get("outlook_12m"):
                status[r["author"]]["outlook_12m"] = r["body"]["outlook_12m"]
        if data and data.get("differences"):
            status["differences"] = data["differences"]
        out[symbol] = status
    return out


def require_workers(*, house_only=False):
    if (settings.llm_backend != "claude_code" or not settings.llm_configured
            or not settings.opus_model.startswith("claude-opus-")):
        raise RuntimeError("Weekly reviews require the Claude subscription and Opus")
    if house_only:
        return
    root = queue_root()
    if (INDEPENDENT_MODEL != "gpt-6.3-astra" or root is None
            or not (root / "independent-web-v1.enabled").is_file()):
        raise RuntimeError("Expected the GPT-6.3 Astra subscription queue")


async def weekly(start, run):
    if run:
        require_workers()
    today = datetime.now(PACIFIC).date()
    async with async_session.begin() as db:
        info = await plan(db, start, today, run)
    batch = uuid5(NAMESPACE_URL, f"equity-research/{KIND}/{info['week']}")
    print(json.dumps(dict(info, batch_id=str(batch)), indent=2), flush=True)
    if not info["reserved"]:
        return
    active = [t for t in info["symbols"] if t not in info["removed"]]
    if run and active:
        end = datetime.combine(date.fromisoformat(info["week"]) + WEEK, time.min, PACIFIC)
        await review(batch, active, until=end)
    async with async_session() as db:
        print(json.dumps(await results(db, batch, info["symbols"]), indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, required=True, help="First Monday, YYYY-MM-DD")
    parser.add_argument("--run", action="store_true", help="Start or resume this Pacific week's batch")
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    if args.run:
        coordinate(weekly, args.start, True)
    else:
        asyncio.run(weekly(args.start, False))
