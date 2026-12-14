"""Read-only paired entry study v1, specified before the first 010 review.

Apply a fixed fundamental filter to the technical analyst's buy calls. Preserve
the paper ledger's actual sizes, slippage, dividends and exits. Skips earn zero.
No reinvestment, replacement or inferred fills. No effect on either pipeline.
"""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.decision.presentation import house_view
from app.models.assessment import AssessmentRun as Run, AssessmentReport as Report
from app.reconciliation.audit import iso, numeric

FIRST = date(2026, 12, 14)
NY = ZoneInfo("America/New_York")
MAX_DAYS = 35


def classification(reports, day, symbol):
    cutoff = datetime.combine(day, time.min, NY)
    runs = [r for r in reports if r.ticker == symbol and max(r.run_created, r.run_recorded) < cutoff]
    if not runs:
        return dict(group="missing", reason="No prior house report")
    selected = max(runs, key=lambda r: (r.run_created, r.run_recorded, r.run_id))
    rows = [r for r in runs if r.run_id == selected.run_id and r.event_at and r.recorded_at
            and max(r.event_at, r.recorded_at) < cutoff]
    if not rows:
        return dict(group="missing", reason="Latest review incomplete at cutoff")
    # Never substitute an older successful rating for a newer failed or deferred review.
    last = max(rows, key=lambda r: (r.run_created, r.event_at, r.recorded_at, r.id))
    b = last.body
    info = dict(report=last.run_id, as_of=str(last.as_of), verdict=last.verdict)
    valid = last.status == "published" and 0 < (day - last.as_of).days <= MAX_DAYS
    if not valid:
        return dict(info, group="missing", reason="Unavailable or older than 35 days")
    audit = b.get("reconciliation") or {}
    targets = b.get("targets") or []
    target = targets[0] if len(targets) == 1 else {}
    value = target.get("usd")
    quote, quote_day, due = b.get("price_at"), iso(b.get("price_date")), iso(target.get("date"))
    view = house_view(last.verdict, b.get("judge_leaning"), b.get("report_markdown"))
    if (not view or view["review"] or not view["ownership"]
            or b.get("status") != "ready" or b.get("method_disagreement")
            or b.get("valuation_day") != str(last.as_of) or not quote_day or not due
            or not 0 <= (last.as_of - quote_day).days <= 7 or due <= day
            or not numeric(quote) or not numeric(value) or min(quote, value) <= 0
            or (audit.get("measures") or {}).get("weighted_target") != value
            or any(f.get("level") in {"block", "existing"} for f in audit.get("findings", []))):
        return dict(info, group="missing", reason="No supported valuation")
    keep = view["entry"] == "Eligible" and view["ownership"] == "Positive" and value > quote
    if view["entry"] == "Eligible" and not keep:
        return dict(info, group="missing", reason="Entry conflicts with the thesis or price")
    return dict(info, group="kept" if keep else "skipped", reason="House supports entry" if keep else "No house buy")


def compare(paper, reports):
    if not paper.get("verified") or paper.get("first") != str(FIRST):
        raise ValueError("No matching verification")
    account = paper["forward"]["ai"]
    rows = {}
    for r in paper["reviews"]:
        if r["status"] != "accepted":
            continue
        day = date.fromisoformat(r["review"])
        if day < FIRST or date.fromisoformat(r["session"]) >= day:
            raise ValueError("Invalid signal date")
        for d in r.get("decisions") or []:
            if d["action"] != "buy":
                continue
            symbol = d["symbol"]
            key = symbol, r["review"]
            if key in rows:
                raise ValueError("Duplicate technical call")
            rows[key] = dict(symbol=symbol, day=r["review"], signal=r["session"],
                             **classification(reports, day, symbol))
    for t in account["trades"]:
        row = rows.get((t["symbol"], t["entry_session"]))
        if (not row or "pnl" in row or row["signal"] != t["signal_session"] or not numeric(t["net_pnl"])
                or not iso(row["day"]) <= date.fromisoformat(t["exit_session"]) <= date.fromisoformat(paper["through"])):
            raise ValueError("Unmatched or invalid paper exit")
        row.update(pnl=t["net_pnl"], exit=t["exit_session"])
    closed = [r for r in rows.values() if "pnl" in r]
    total = round(sum(x["pnl"] for x in closed), 2)
    if (len(closed) != account["closed_trades"] or not numeric(account["realized_pnl"])
            or abs(total - account["realized_pnl"]) > .005):
        raise ValueError("Paper realized result does not reconcile")
    groups = {}
    for group in ("kept", "skipped", "missing"):
        subset = [r for r in closed if r["group"] == group]
        groups[group] = dict(n=len(subset), net=round(sum(x["pnl"] for x in subset), 2),
                             wins=sum(x["pnl"] > 0 for x in subset))
    kept = groups["kept"]["net"]
    return dict(version="entry-v1", calls=list(rows.values()), groups=groups, closed=len(closed),
                baseline=total, filtered=kept, difference=round(kept - total, 2))


def coverage(paper, reports, symbols):
    """Availability at the same cutoff as the last review, never a trade result."""
    day = max((date.fromisoformat(r["review"]) for r in paper["reviews"]), default=FIRST)
    groups = [classification(reports, day, symbol)["group"] for symbol in symbols]
    return dict(day=str(day), universe=len(groups), supported=len(groups) - groups.count("missing"),
                kept=groups.count("kept"))


async def entry_study(db, paper, rules):
    symbols = set(rules["universe"])
    if (not symbols or rules["id"] != "technical-010" or rules["first_review_session"] != str(FIRST)
            or rules["model"] != paper.get("model")):
        raise ValueError("Unknown entry study universe")
    reports = (await db.execute(select(
        Run.ticker, Run.as_of, Run.event_at.label("run_created"), Run.recorded_at.label("run_recorded"),
        Report.id, Run.id.label("run_id"), Report.event_at, Report.recorded_at, Report.status, Report.verdict, Report.body)
        .outerjoin(Report, (Report.run_id == Run.id) & (Report.author == "house")).where(
            Run.origin.in_(["batch_pipeline", "company_pipeline"]), Run.ticker.in_(symbols),
            Run.as_of >= FIRST - timedelta(days=MAX_DAYS)))).all()
    result = compare(paper, reports)
    if any(r["symbol"] not in symbols for r in result["calls"]):
        raise ValueError("Call outside the registered universe")
    day = max((date.fromisoformat(r["review"]) for r in paper["reviews"]), default=FIRST)
    cohort = {symbol: classification(reports, day, symbol) for symbol in sorted(symbols)}
    return dict(result, coverage=coverage(paper, reports, symbols), cohort=cohort)
