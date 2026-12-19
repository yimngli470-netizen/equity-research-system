"""Full research for the active watchlist and read-only legacy 012 diagnostics."""
import argparse
import asyncio
import json
import logging
from datetime import date, datetime, time, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import func, select

from app.accountability.store import lock, save_evidence
from app.assessments.history import HOUSE_ONLY, LINKED_HOUSE_SINCE
from app.assessments.portfolio_audit import export
from app.database import async_session
from app.models.accountability import ResearchEvidence
from app.ingestion.prices import ingest_prices
from app.models.assessment import AssessmentReport, AssessmentRun
from app.models.financial import Financial
from app.models.portfolio import PortfolioPosition
from app.models.price import DailyPrice
from app.models.stock import Stock
from app.pipeline.portfolio_review import coordinate, pair
from app.pipeline.weekly_review import PACIFIC, require_workers, results
from app.valuation_model.routes import route_for

KIND = "outside_portfolio_technical_coverage_v1"
WATCHLIST = "active_watchlist_016_v1"
# This tag only describes the reservation. Full research uses ordinary batch
# starting evidence so both independent workers see the same neutral inputs.
WATCHLIST_FULL = "watchlist_full_v1"


def batch_id(scope, day):
    return uuid5(NAMESPACE_URL, f"equity-research/{scope}/{day}")

MANIFEST = Path(__file__).resolve().parents[2] / "config/research/paper/forward-010/manifest.json"
SPECIAL = {"bank", "fund", "utility", "reit"}


def selection(universe, held, dates, profiles, today, *, allow_quote_refresh=False):
    queue, blocked = [], {}
    for t in sorted(set(universe) - held):
        period, price, run = dates[t]
        if not profiles[t] or profiles[t] in SPECIAL:
            blocked[t] = "Specialist inputs or model needed"
        elif not period or not 0 <= (today-period).days <= 150:
            blocked[t] = "Missing or stale reporting period"
        elif ((price and price > today)
              or (not allow_quote_refresh and (not price or (today-price).days > 7))):
            blocked[t] = "Missing or stale quote"
        elif not run or (today-run).days >= 28:
            queue.append(t)
    queue.sort(key=lambda t: (dates[t][2] or date.min, t))
    return queue, blocked


async def coverage_usage(db, today):
    """Count completed house coverage conservatively, with no inferred token cost."""
    rows = (await db.execute(
        select(AssessmentRun.id, AssessmentRun.ticker, AssessmentReport.author, AssessmentReport.status)
        .select_from(AssessmentRun)
        .join(ResearchEvidence, AssessmentRun.evidence_id == ResearchEvidence.id)
        .outerjoin(AssessmentReport, AssessmentReport.run_id == AssessmentRun.id)
        .where(AssessmentRun.origin == "batch_pipeline",
               AssessmentRun.as_of.between(today - timedelta(days=27), today),
               ResearchEvidence.payload["coverage_mode"].astext == HOUSE_ONLY)
    )).all()
    started = {key for key, _, _, _ in rows}
    published = {key: t for key, t, a, s in rows if a == "house" and s == "published"}
    failed = {key for key, _, a, s in rows if a == "house" and s == "failed"} - published.keys()
    unexpected = [key for key, _, a, _ in rows if a in {"opus", "astra"}]
    covered = sorted({published[key] for key in published.keys() - set(unexpected)})
    return dict(started=len(started), house_published=len(published), house_failed=len(failed),
                pending=len(started - published.keys() - failed), independent_attempts=len(unexpected),
                covered=covered, independent_requests_skipped=2 * len(covered))


async def watchlist_usage(db, today):
    """Count actual publications by original reservation, regardless of current membership."""
    plans = await db.scalars(select(ResearchEvidence.payload).where(
        ResearchEvidence.payload["kind"].astext == WATCHLIST,
        ResearchEvidence.payload["coverage_mode"].astext == WATCHLIST_FULL,
        ResearchEvidence.payload["day"].astext.between(str(today - timedelta(days=27)), str(today))))
    keys = [str(uuid5(batch_id(WATCHLIST, item["day"]), ticker))
            for item in plans for ticker in item["symbols"] if ticker not in item["excluded"]]
    rows = (await db.execute(
        select(AssessmentRun.id, AssessmentReport.author, AssessmentReport.status)
        .select_from(AssessmentRun)
        .outerjoin(AssessmentReport, AssessmentReport.run_id == AssessmentRun.id)
        .where(AssessmentRun.id.in_(keys), AssessmentRun.origin == "batch_pipeline")
        .order_by(AssessmentReport.attempt)
    )).all()
    runs = {run_id for run_id, _, _ in rows}
    latest = {(run_id, author): status for run_id, author, status in rows}
    authors = {}
    for author in ("house", "opus", "astra"):
        statuses = [latest.get((run_id, author), "pending") for run_id in runs]
        authors[author] = {k: statuses.count(k) for k in ("published", "failed", "pending")}
    return dict(started=len(runs), authors=authors)


def restored_anchors(error, old, now):
    """One new scheduled attempt for a demonstrably repaired long-quarter failure."""
    from app.fiscal_periods import consecutive, long_fourths
    from app.reconciliation.audit import numeric

    if (
        not error.startswith(
            "forecast: Financial reconciliation failed. Check the quarterly revenue anchors ending "
        )
        or len(now) != 4
        or len(old) < 4
        or not consecutive(now)
    ):
        return False
    repaired = False
    long = long_fourths([(r.period, r.period_end_date) for r in reversed(now)])
    if not any(f"ending {day} against " in error for day in long):
        return False
    for before, current in zip(old, now):
        if (
            before.get("period_end_date") != str(current.period_end_date)
            or before.get("revenue") != current.revenue
            or not numeric(current.revenue)
            or current.revenue <= 0
        ):
            return False
        for field in ("free_cash_flow", "stock_based_comp", "buybacks"):
            if not numeric(getattr(current, field)):
                return False
            if before.get(field) is None:
                repaired = True
    return repaired


async def restored_failures(db, universe, held, runs, today):
    keys = {}
    for t in sorted(set(universe) - held):
        if not runs.get(t) or not 0 < (today - runs[t]).days < 28:
            continue
        rec = (
            await db.execute(
                select(AssessmentRun, AssessmentReport)
                .outerjoin(
                    AssessmentReport,
                    (AssessmentReport.run_id == AssessmentRun.id) & (AssessmentReport.author == "house"),
                )
                .where(AssessmentRun.ticker == t, AssessmentRun.as_of == runs[t])
                .order_by(AssessmentRun.recorded_at.desc(), AssessmentReport.attempt.desc())
            )
        ).first()
        if not rec or not rec[1] or rec[1].status != "failed":
            continue
        run, report = rec
        initial = (await db.get(ResearchEvidence, run.evidence_id)).payload
        if initial.get("coverage_mode") != HOUSE_ONLY:
            continue
        new = (
            await db.scalars(
                select(Financial)
                .where(Financial.ticker == t, Financial.source == "edgar", Financial.filed_date <= today)
                .order_by(Financial.period_end_date.desc())
                .limit(4)
            )
        ).all()
        if not restored_anchors(str(report.body.get("error")), initial.get("financials") or [], new):
            continue
        earlier = await db.scalar(
            select(ResearchEvidence.id).where(
                ResearchEvidence.payload["kind"].astext == KIND,
                ResearchEvidence.payload["restored"][t].astext == report.id,
            )
        )
        if not earlier:
            keys[t] = report.id
    return keys


def catch_up_queue(due, runs, today):
    """Extra slots cover missing first runs or expired reports only, never fresh abstentions."""
    return [t for t in due if not runs.get(t) or (today - runs[t]).days >= 35]


async def compensation_gaps(db, due, today):
    """Do not spend a subscription slot on a known unsupported eight-quarter input.

    Only pre-screen a full saved window. A short window can still be populated by
    normal ingestion. Read the same dated supplement as the valuation calculator.
    """
    if not due:
        return {}
    from app.valuation_model.compensation import supplement
    from app.valuation_model.target import _stock_comp_ratio

    rank = func.row_number().over(partition_by=Financial.ticker,
                                  order_by=Financial.period_end_date.desc()).label("n")
    newest = select(Financial.ticker, Financial.period_end_date, rank).where(
        Financial.ticker.in_(due), Financial.period_end_date <= today,
        Financial.filed_date <= today).subquery()
    records = await db.scalars(select(Financial).join(newest, (Financial.ticker == newest.c.ticker)
        & (Financial.period_end_date == newest.c.period_end_date)).where(newest.c.n <= 8).order_by(newest.c.n))
    histories = {t: [] for t in due}
    for row in records:
        histories[row.ticker].append(row)
    gaps = {}
    for ticker, rows in histories.items():
        if len(rows) != 8 or all(r.stock_based_comp is not None for r in rows):
            continue
        try:
            corrected, _ = supplement(ticker, rows, today)
            _stock_comp_ratio(corrected)
        except (ValueError, OSError):
            gaps[ticker] = "Missing or unreconciled stock compensation"
    return gaps


async def plan(db, today, run=False, manifest=MANIFEST, *, catch_up=False, watchlist=False):
    kind = WATCHLIST if watchlist else KIND
    if run:
        await lock(db, kind)
    if watchlist:
        if catch_up:
            raise ValueError("016 uses the regular monthly rotation only")
        universe = sorted(await db.scalars(select(Stock.ticker).where(Stock.active.is_(True))))
    else:
        rules = json.loads(manifest.read_text())["rules"]
        if rules["id"] != "technical-010" or rules["model"] != "gpt-6.3-astra" or len(rules["universe"]) != 23:
            raise ValueError("Unexpected coverage registration")
        universe = sorted(rules["universe"])
    held = set(await db.scalars(select(PortfolioPosition.ticker)))
    async def latest(model, field, *conditions):
        return dict((await db.execute(select(model.ticker, func.max(field))
            .where(model.ticker.in_(universe), *conditions).group_by(model.ticker))).all())
    periods = await latest(Financial, Financial.period_end_date, Financial.source == "edgar",
                           Financial.filed_date <= today)
    async def completed_prices():
        return await latest(DailyPrice, DailyPrice.date, DailyPrice.date <= today,
                            DailyPrice.close > 0, DailyPrice.close < float("inf"), DailyPrice.volume > 0)
    prices = await completed_prices()
    # An old independent-only registration never attempted a house review. Keep the
    # cooldown for all actual attempts, including failed and in-flight work.
    linked = select(AssessmentReport.id).where(AssessmentReport.run_id == AssessmentRun.id,
                                               AssessmentReport.author == "house").exists()
    runs = await latest(AssessmentRun, AssessmentRun.as_of, AssessmentRun.origin != "archived_vintage",
                        (AssessmentRun.as_of >= LINKED_HOUSE_SINCE) | linked)
    profiles = {t:(route_for(t) or {}).get("profile") for t in universe}
    dates = {t:(periods.get(t), prices.get(t),runs.get(t)) for t in universe}
    # Rank by review age before refreshing. The final eligibility check stays strict.
    due, _ = selection(universe, held, dates, profiles, today, allow_quote_refresh=True)
    saved = (await db.scalars(select(ResearchEvidence.payload).where(
        ResearchEvidence.payload["kind"].astext == kind,
        ResearchEvidence.payload["day"].astext == str(today)))).all()
    if len(saved) > 1:
        raise ValueError("Conflicting technical coverage assignments")
    # A corrected input can take one of the regular two slots, once.
    # Do not change a reservation, backfill a review or repeat a published call.
    restored = (
        saved[0].get("restored", {})
        if saved
        else {} if watchlist else await restored_failures(db, universe, held, runs, today)
    )
    if restored and not saved:
        restored_dates = {t: (periods.get(t), prices.get(t), None) for t in restored}
        repair, _ = selection(restored, held, restored_dates, profiles, today, allow_quote_refresh=True)
        due = repair + [t for t in due if t not in repair]
    # Both modes share one reservation and one batch ID. A later invocation cannot
    # open another pair, change an assignment or rerun an ineligible name.
    if catch_up and not saved:
        due = catch_up_queue(due, runs, today)
    # Check gaps before the first reservation. Never replace a reserved symbol.
    gaps = await compensation_gaps(db, due, today)
    due = [t for t in due if t not in gaps]
    assigned = saved[0]["symbols"] if saved else due[:2]
    restored = {t: key for t, key in restored.items() if t in assigned}
    if len(set(assigned)) != len(assigned) or len(assigned) > 2 or (not watchlist and set(assigned) - set(universe)):
        raise ValueError("Invalid pair")
    refresh = [] if saved else [t for t in assigned if not prices.get(t) or (today-prices[t]).days > 7]
    if run and refresh:
        for ticker in refresh:
            try:
                async with db.begin_nested():
                    await asyncio.wait_for(ingest_prices(db, ticker, lookback_days=14,
                                                       append_in_transaction=True), timeout=45)
            except Exception:
                logging.exception("Coverage quote refresh failed for %s", ticker)
        prices = await completed_prices()
        dates = {t: (periods.get(t), prices.get(t), runs.get(t)) for t in universe}
    _, blocked = selection(universe, held, dates, profiles, today)
    blocked.update({t: reason for t, reason in gaps.items() if t not in assigned})
    excluded = (set(assigned) & (held | set(blocked))) | (set(assigned) - set(universe))
    if saved:
        # A later data import must not re-open a slot rejected at reservation.
        excluded.update(saved[0].get("excluded", []))
    reserve = run and not saved and (bool(assigned) or not catch_up)
    mode = WATCHLIST_FULL if watchlist else HOUSE_ONLY
    if saved:
        mode = saved[0].get("coverage_mode", "legacy_full")
    if reserve:
        await save_evidence(db, dict(kind=kind, day=str(today), symbols=assigned, coverage_mode=mode,
                                     catch_up=catch_up,
                                     quote_refresh_attempted=refresh, excluded=sorted(excluded), restored=restored))
    usage = await watchlist_usage(db, today) if watchlist else await coverage_usage(db, today)
    return dict(scope=kind, day=str(today), coverage_mode=mode, restored=restored, reserved=bool(saved or reserve),
        catch_up=saved[0].get("catch_up", False) if saved else catch_up, symbols=assigned,
        excluded=sorted(excluded), blocked=blocked, usage_28d=usage,
        quotes_to_refresh=[] if run else refresh,
        quote_refresh_attempted=saved[0].get("quote_refresh_attempted", []) if saved else (refresh if run else []),
        outside=len(set(universe)-held), remaining=[s for s in due if s not in assigned],
        latest={t:dict(profile=profiles[t], filed_period=str(periods.get(t)), close=str(prices.get(t)),
                       last_review=str(runs.get(t))) for t in universe})


async def execute(run, catch_up=False, watchlist=False):
    today = datetime.now(PACIFIC).date()
    if run:
        if not watchlist:
            raise ValueError("Study 012 retired. No new technical coverage batches.")
        if today.weekday() not in (1, 3):
            raise ValueError("016 watchlist batches run on Pacific Tuesdays and Thursdays")
        require_workers()
    async with async_session.begin() as db:
        info = await plan(db, today, run, catch_up=catch_up, watchlist=watchlist)
    batch = batch_id(info["scope"], today)
    print(json.dumps(dict(info, batch_id=str(batch)),indent=2), flush=True)
    if not info["reserved"] or not info["symbols"]:
        return
    active = [s for s in info["symbols"] if s not in info["excluded"]]
    # Pre-change assignments keep their original receipts. Do not resubmit them.
    if run and active and info["coverage_mode"] == WATCHLIST_FULL:
        # Keep the bounded window. A subscription failure cannot create a new reservation.
        end = min(datetime.combine(today, time(16, 30), PACIFIC), datetime.now(PACIFIC)+timedelta(minutes=55))
        async with async_session() as db:
            current = set(await db.scalars(select(Stock.ticker).where(Stock.active.is_(True))))
            held = set(await db.scalars(select(PortfolioPosition.ticker)))
            active = [t for t in active if t in current - held]
        if not active:
            return
        started = await pair(batch, active, active, until=end, watchlist=True)
        if started:
            await export(batch, started)
    async with async_session() as db:
        print(json.dumps(await results(db, batch, info["symbols"]),indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--watchlist", action="store_true", help="016 active non-holdings due after 28 days")
    parser.add_argument("--run", action="store_true", help="Reserve or resume only this Pacific day's two names")
    parser.add_argument("--catch-up", action="store_true", help="Only unattempted or expired house coverage")
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    if args.run:
        coordinate(execute, True, args.catch_up, args.watchlist)
    else:
        asyncio.run(execute(False, args.catch_up, args.watchlist))
