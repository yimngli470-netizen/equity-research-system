"""Read-only, point-in-time snapshot. No model, ingest, portfolio or ledger writes."""
import asyncio
import json
import math
import sys
from datetime import date, timedelta

from sqlalchemy import select, text

from app.database import async_session
from app.decision.presentation import house_view
from app.models.assessment import AssessmentReport as Report, AssessmentRun as Run
from app.models.portfolio import PortfolioPosition
from app.models.price import DailyPrice as Price
from app.models.stock import Stock

from .calendar import NY, stamp
from .engine import POLICY


def opinion(run, report, enrolled, day):
    """Preserve the actual final House instruction. Never promote a thesis or a trial."""
    if not run:
        return {"status": "no_report"}
    info = dict(run=run.id, as_of=str(run.as_of), requested=min(run.event_at, run.recorded_at).isoformat())
    if min(run.event_at, run.recorded_at) <= enrolled:
        return dict(info, status="prelaunch")
    if not report or report.status != "published":
        return dict(info, status="failed" if report else "pending")
    body = report.body
    signal = report.verdict
    info.update(id=report.id, verdict=signal, issued=max(report.recorded_at, report.event_at).isoformat())
    if (min(report.event_at, report.recorded_at) <= enrolled
            or not 0 <= (day-run.as_of).days <= POLICY['validity_days']):
        return dict(info, status="expired")
    # SELL is an explicit full exit. A valuation gap must not delay a risk exit.
    if signal in ("SELL", "STRONG_SELL"):
        return dict(info, status="sell")
    if signal == "REDUCE":
        return dict(info, status="reduce")
    checks = body.get("reconciliation") or {}
    flags = any(i.get("level") in ("block", "existing") for i in checks.get("findings", []))
    view = house_view(signal, body.get("judge_leaning"), body.get("report_markdown"))
    if not view or view["review"]:
        return dict(info, status="review")
    if signal not in ("BUY", "STRONG_BUY"):
        return dict(info, status="hold" if signal == "HOLD" and not flags
                    and not body.get("method_disagreement") and body.get("status") == "ready" else "review")
    value = body.get("targets")
    if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], dict):
        return dict(info, status="review")
    target = value[0]
    quote, price = body.get("price_at"), target.get("usd")
    try:
        current = (date.fromisoformat(target["date"]) > day and
                   0 <= (run.as_of - date.fromisoformat(body["price_date"])).days <= 7)
    except (KeyError, ValueError, TypeError):
        current = False
    if (not current or view["ownership"] != "Positive" or flags or body.get("method_disagreement") or body.get("status") != "ready"
            or body.get("valuation_day") != str(run.as_of)
            or not all(type(v) in (float, int) and math.isfinite(v) and v > 0 for v in (quote, price))
            or (checks.get("measures") or {}).get("weighted_target") != price or price <= quote):
        return dict(info, status="review")
    return dict(info, status="buy", target=price, quote=quote, quote_day=body["price_date"])


async def snapshot(db, request, now):
    held = set(await db.scalars(select(PortfolioPosition.ticker)))
    active = set(await db.scalars(select(Stock.ticker).where(Stock.active.is_(True))))
    names = sorted(held | active)
    if not names:
        raise ValueError("No active coverage or holdings")
    result = dict(holdings=sorted(held), universe=names, observed=now.isoformat())
    if request["mode"] == "register":
        return result
    day = date.fromisoformat(request["day"])
    if day != now.astimezone(NY).date():
        raise ValueError("Host and database dates differ")
    enrolled = stamp(request["registered"])
    symbols = sorted(set(names) | set(request["carry"]))
    # Select the latest request first, including failures and unfinished attempts.
    runs = (await db.scalars(select(Run).where(
        Run.ticker.in_(symbols), Run.origin.in_(["company_pipeline", "batch_pipeline"]),
        Run.event_at <= now, Run.recorded_at <= now
    ).distinct(Run.ticker).order_by(Run.ticker, Run.event_at.desc(), Run.recorded_at.desc(), Run.id.desc()))).all()
    latest = {r.ticker:r for r in runs}
    reports = (await db.scalars(select(Report).where(
        Report.run_id.in_([r.id for r in runs]), Report.author == "house",
        Report.event_at <= now, Report.recorded_at <= now
    ).distinct(Report.run_id).order_by(Report.run_id, Report.event_at.desc(), Report.recorded_at.desc(),
                                     Report.attempt.desc(), Report.id.desc()))).all()
    by_id = {r.run_id:r for r in reports}
    result["opinions"] = {t:opinion(latest.get(t), by_id.get(getattr(latest.get(t), "id", None)), enrolled, day)
                          for t in symbols}
    # Only completed bars. Keep the previous mark for two-date adjusted returns and
    # a full chart window for timing requests. No current-session price is read.
    start = min(date.fromisoformat(request["through"]), day-timedelta(days=100))
    stocks = set(request["carry"]) | {"SPY"} | {
        t for t,v in result["opinions"].items() if v["status"] in ("buy", "reduce", "sell")}
    result["bars"] = {s:{} for s in sorted(stocks)}
    for p in await db.scalars(select(Price).where(
            Price.ticker.in_(stocks), Price.date >= start, Price.date < day).order_by(Price.date)):
        values = [p.open, p.high, p.low, p.close, p.volume, p.adj_close]
        if (all(v is not None and math.isfinite(v) and v > 0 for v in values)
                and p.low <= min(p.open,p.close) <= max(p.open,p.close) <= p.high):
            result["bars"][p.ticker][str(p.date)] = values
    return result


async def main():
    request = json.load(sys.stdin)
    async with async_session() as db:
        await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        now = await db.scalar(text("SELECT transaction_timestamp()"))
        print(json.dumps(await snapshot(db, request, now), allow_nan=False))


if __name__ == "__main__":
    asyncio.run(main())
