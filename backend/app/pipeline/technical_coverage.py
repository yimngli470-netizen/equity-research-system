"""Bounded refresh of the technical universe outside the four-week holdings rotation."""
import argparse
import asyncio
import json
import logging
from datetime import date, datetime, time, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func, select

from app.accountability.store import lock, save_evidence
from app.assessments.history import HOUSE_ONLY
from app.assessments.portfolio_audit import export
from app.database import async_session
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentRun
from app.models.financial import Financial
from app.models.portfolio import PortfolioPosition
from app.models.price import DailyPrice
from app.pipeline.portfolio_review import coordinate, pair
from app.pipeline.weekly_review import PACIFIC, require_workers, results
from app.valuation_model.routes import route_for

KIND = "outside_portfolio_technical_coverage_v1"
MANIFEST = Path(__file__).resolve().parents[2] / "config/research/paper/forward-010/manifest.json"
SPECIAL = {"bank", "fund", "utility", "reit"}


def selection(universe, held, dates, profiles, today):
    queue, blocked = [], {}
    for t in sorted(set(universe) - held):
        period, price, run = dates[t]
        if not profiles[t] or profiles[t] in SPECIAL:
            blocked[t] = "Specialist inputs or model needed"
        elif not period or not 0 <= (today-period).days <= 150:
            blocked[t] = "Missing or stale reporting period"
        elif not price or not 0 <= (today-price).days <= 7:
            blocked[t] = "Missing or stale quote"
        elif not run or (today-run).days >= 28:
            queue.append(t)
    queue.sort(key=lambda t: (dates[t][2] or date.min, t))
    return queue, blocked


async def plan(db, today, run=False, manifest=MANIFEST):
    rules = json.loads(manifest.read_text())["rules"]
    if rules["id"] != "technical-010" or rules["model"] != "gpt-6.3-astra" or len(rules["universe"]) != 23:
        raise ValueError("Unexpected coverage registration")
    if run:
        await lock(db, KIND)
    universe = sorted(rules["universe"])
    held = set(await db.scalars(select(PortfolioPosition.ticker)))
    async def latest(model, field, *conditions):
        return dict((await db.execute(select(model.ticker, func.max(field))
            .where(model.ticker.in_(universe), *conditions).group_by(model.ticker))).all())
    periods = await latest(Financial, Financial.period_end_date, Financial.source == "edgar",
                           Financial.filed_date <= today)
    prices = await latest(DailyPrice, DailyPrice.date, DailyPrice.date <= today, DailyPrice.close > 0)
    runs = await latest(AssessmentRun, AssessmentRun.as_of, AssessmentRun.origin != "archived_vintage")
    profiles = {t:(route_for(t) or {}).get("profile") for t in universe}
    dates = {t:(periods.get(t), prices.get(t),runs.get(t)) for t in universe}
    due, blocked = selection(universe, held, dates, profiles, today)
    saved = (await db.scalars(select(ResearchEvidence.payload).where(
        ResearchEvidence.payload["kind"].astext == KIND,
        ResearchEvidence.payload["day"].astext == str(today)))).all()
    if len(saved) > 1:
        raise ValueError("Conflicting technical coverage assignments")
    assigned = saved[0]["symbols"] if saved else due[:2]
    if len(set(assigned)) != len(assigned) or len(assigned) > 2 or set(assigned) - set(universe):
        raise ValueError("Invalid pair")
    if run and not saved:
        await save_evidence(db, dict(kind=KIND, day=str(today), symbols=assigned, coverage_mode=HOUSE_ONLY))
    mode = saved[0].get("coverage_mode", "legacy_full") if saved else HOUSE_ONLY
    return dict(day=str(today), coverage_mode=mode, reserved=bool(saved or run), symbols=assigned,
        excluded=sorted(set(assigned) & (held | set(blocked))), blocked=blocked,
        outside=len(set(universe)-held), remaining=[s for s in due if s not in assigned],
        latest={t:dict(profile=profiles[t], filed_period=str(periods.get(t)), close=str(prices.get(t)),
                       last_review=str(runs.get(t))) for t in universe})


async def execute(run):
    today = datetime.now(PACIFIC).date()
    if run:
        require_workers(house_only=True)
        if today.weekday() >= 5:
            raise ValueError("No weekend batches")
    async with async_session.begin() as db:
        info = await plan(db, today, run)
    batch = uuid5(NAMESPACE_URL, f"equity-research/{KIND}/{today}")
    print(json.dumps(dict(info, batch_id=str(batch)),indent=2), flush=True)
    if not info["reserved"] or not info["symbols"]:
        return
    active = [s for s in info["symbols"] if s not in info["excluded"]]
    # Pre-change assignments keep their original receipts. Do not resubmit them.
    if run and active and info["coverage_mode"] == HOUSE_ONLY:
        # Release the shared coordinator before the Monday portfolio window. Do not sleep through a weekly reset.
        end = min(datetime.combine(today, time(16, 30), PACIFIC), datetime.now(PACIFIC)+timedelta(minutes=55))
        await pair(batch, active, info["symbols"], until=end, house_only=True)
        await export(batch, info["symbols"])
    async with async_session() as db:
        print(json.dumps(await results(db, batch, info["symbols"]),indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Reserve or resume only this Pacific day's two names")
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    if args.run:
        coordinate(execute, True)
    else:
        asyncio.run(execute(False))
