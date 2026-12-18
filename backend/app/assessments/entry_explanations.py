"""Read-only diagnostics for the sealed 012 review and subsequent house reports."""
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

from sqlalchemy import select

from app.assessments.entry_study import NY, classification
from app.assessments.history import LINKED_HOUSE_SINCE
from app.decision.presentation import house_view
from app.models.assessment import AssessmentRun as Run, AssessmentReport as Report
from app.reconciliation.audit import iso, numeric


def issues(row, day):
    b = row.body
    audit = b.get("reconciliation") or {}
    view = house_view(row.verdict, b.get("judge_leaning"), b.get("report_markdown"))
    review = (view or {}).get("review")
    notes = []
    if not view or not view["ownership"]:
        notes.append("Ownership view missing")
    if b.get("method_disagreement") or review == "method_disagreement":
        notes.append("Valuation methods disagree")
    codes = {item.get("code") for item in audit.get("findings", []) if item.get("level") in {"block", "existing"}}
    if "adjusted_eps" in codes or review == "adjusted_eps":
        notes.append("Adjusted EPS evidence on hold")
    if codes - {"adjusted_eps", "withheld"} or review == "financial_reconciliation":
        notes.append("Financial reconciliation on hold")
    if review == "valuation":
        notes.append("Entry deferred for valuation")
    if b.get("status") != "ready" or "withheld" in codes:
        detail = str(next(iter(b.get("issues") or []), ""))
        if detail.startswith("Judge challenged"):
            notes.append("Judge challenged the scenario range")
        elif detail.startswith("The judge reviewed a different"):
            notes.append("Reviewed and published scenarios differ")
        elif detail.startswith("Operating funding gap"):
            notes.append("Operating funding gap")
        elif detail.startswith("At least four consecutive"):
            notes.append("Incomplete quarterly earnings or cash flow")
        else:
            notes.append("Target withheld")
    if b.get("valuation_day") != str(row.as_of):
        notes.append("Valuation and run dates differ")
    quote, price = iso(b.get("price_date")), b.get("price_at")
    if (not quote or not 0 <= (row.as_of - quote).days <= 7 or not numeric(price) or price <= 0):
        notes.append("Quote missing, invalid or stale")
    targets = b.get("targets") or []
    target = targets[0] if len(targets) == 1 else {}
    due, value = iso(target.get("date")), target.get("usd")
    if b.get("status") == "ready" and (not due or due <= day or not numeric(value) or value <= 0 or
                                       (audit.get("measures") or {}).get("weighted_target") != value):
        notes.append("Dated target missing, expired or unreconciled")
    return notes


async def explain(db, review):
    """Link to the original run only, excluding subsequent corrections and out-of-window attempts."""
    day = date.fromisoformat(review["day"])
    cutoff = datetime.combine(day, time.min, NY)
    expected = {v["report"]:symbol for symbol,v in review["cohort"].items()
                if v.get("report") and v["reason"] == "No supported valuation"}
    incomplete = [s for s,v in review["cohort"].items() if v["reason"] == "Latest review incomplete at cutoff"]
    notes = {}
    if incomplete:
        # Only the date is needed to distinguish a legacy request from a pending publication.
        rows = await db.execute(select(Run.ticker, Run.as_of).where(
            Run.ticker.in_(incomplete), Run.origin.in_(["batch_pipeline", "company_pipeline"]),
            Run.event_at < cutoff, Run.recorded_at < cutoff
        ).order_by(Run.event_at, Run.recorded_at, Run.id))
        notes = {s:["Independent-only run before house history began"]
                 for s,d in dict(rows.all()).items() if d < LINKED_HOUSE_SINCE}
    if not expected:
        return notes
    rows = (await db.execute(select(
        Run.ticker, Run.as_of, Run.event_at.label("run_created"), Run.recorded_at.label("run_recorded"),
        Report.id, Run.id.label("run_id"), Report.event_at, Report.recorded_at,
        Report.status, Report.verdict, Report.body).join(Report, Report.run_id == Run.id)
        .where(Run.id.in_(expected), Report.author == "house", Report.status == "published",
               Report.event_at < cutoff, Report.recorded_at < cutoff))).all()
    notes.update({r.ticker:issues(r, day) for r in rows if r.ticker == expected[r.run_id]
                  and classification([r], day, r.ticker) == review["cohort"][r.ticker]})
    return notes


def _relative_to_quote(row):
    """Compare a single run's two base prices, never assign a rating."""
    b = row.body
    gap, case = b.get("method_disagreement"), (b.get("scenarios") or {}).get("base")
    if not isinstance(gap, dict) or not isinstance(case, dict):
        return None
    dcf, check, price = case.get("dcf"), case.get("multiple"), b.get("price_at")
    quoted, due = iso(b.get("price_date")), iso(b.get("target_date"))
    if (not all(numeric(x) and x > 0 for x in (dcf, check, price))
            or (dcf, check) != (gap.get("dcf"), gap.get("multiple"))
            or not quoted or not 0 <= (row.as_of - quoted).days <= 7
            or b.get("valuation_day") != str(row.as_of)
            or not due or not 364 <= (due - row.as_of).days <= 366):
        return None
    if min(dcf, check) > price:
        return "above"
    if max(dcf, check) < price:
        return "below"
    if min(dcf, check) < price < max(dcf, check):
        return "split"
    return None


def readiness(rows, symbols, as_at, specialist=()):
    """A provisional diagnostic at the next NY midnight. Never written to the ledger."""
    if as_at.tzinfo is None:
        raise ValueError("A dated coverage check needs a timezone")
    day = as_at.astimezone(NY).date() + timedelta(days=1)
    groups, relative = {}, {}
    # Retain a pending run even if its report was recorded after observation.
    visible = []
    for row in rows:
        if max(row.run_created, row.run_recorded) > as_at:
            continue
        if row.event_at and row.recorded_at and max(row.event_at, row.recorded_at) > as_at:
            row = SimpleNamespace(run_id=row.run_id, ticker=row.ticker, as_of=row.as_of,
                                  run_created=row.run_created, run_recorded=row.run_recorded,
                                  event_at=None, recorded_at=None)
        visible.append(row)
    rows = visible
    for symbol in sorted(set(symbols)):
        item = classification(rows, day, symbol)
        if item["group"] == "kept":
            reason = "buy"
        elif item["group"] == "skipped":
            reason = "pass"
        elif item.get("report"):
            last = max((r for r in rows if r.ticker == symbol and r.run_id == item["report"]
                        and r.event_at and r.recorded_at and max(r.event_at, r.recorded_at) <= as_at),
                       key=lambda r: (r.event_at, r.recorded_at, r.id))
            b = last.body or {}
            detail = str(next(iter(b.get("issues") or []), ""))
            if last.status == "failed":
                reason = "failed"
            elif item["reason"] != "No supported valuation":
                reason = "other"
            elif b.get("method_disagreement"):
                reason = "methods"
                side = _relative_to_quote(last)
                if side:
                    relative.setdefault(side, []).append(symbol)
            elif detail.startswith("Operating funding gap"):
                reason = "funding"
            elif "stock-compensation" in detail:
                reason = "compensation"
            else:
                reason = "other"
        else:
            recent = max((r for r in rows if r.ticker == symbol),
                         key=lambda r: (r.run_created, r.run_recorded, r.run_id), default=None)
            if recent and recent.as_of >= LINKED_HOUSE_SINCE:
                reason = "pending"
            else:
                reason = "specialist" if symbol in specialist else "uncovered"
        groups.setdefault(reason, []).append(symbol)
    eligible = len(groups.get("buy", []))
    return {"cutoff": str(day), "checked_at": as_at.isoformat(), "groups": groups, "relative_to_quote": relative,
            "total": sum(map(len, groups.values())), "qualified": eligible + len(groups.get("pass", [])),
            "eligible": eligible}


async def coverage_preview(db, cohort):
    """Show progress after the sealed review without forecasting any fills or decisions."""
    from app.pipeline.technical_coverage import SPECIAL
    from app.valuation_model.routes import route_for
    now = datetime.now(NY)
    # Keep a run visible even when its report is absent or has yet to be recorded.
    rows = (await db.execute(select(
        Run.ticker, Run.as_of, Run.event_at.label("run_created"), Run.recorded_at.label("run_recorded"),
        Report.id, Run.id.label("run_id"), Report.event_at, Report.recorded_at,
        Report.status, Report.verdict, Report.body)
        .outerjoin(Report, (Report.run_id == Run.id) & (Report.author == "house")
                   & (Report.event_at <= now) & (Report.recorded_at <= now))
        .where(Run.origin.in_(["batch_pipeline", "company_pipeline"]), Run.ticker.in_(list(cohort)),
               Run.event_at <= now, Run.recorded_at <= now))).all()
    specialist = {s for s in cohort if (route_for(s) or {}).get("profile") in SPECIAL}
    result = readiness(rows, cohort, now, specialist)
    # No quote pulls, reservations or analyst requests from a dashboard read.
    from app.pipeline.technical_coverage import PACIFIC, plan
    try:
        queue = await plan(db, now.astimezone(PACIFIC).date(), catch_up=True)
        if set(queue["latest"]) == set(cohort):
            missing = set(result["groups"].get("uncovered", []))
            waiting = [t for t in queue["symbols"] + queue["remaining"] if t in missing]
            repairs = {t: r for t, r in queue["blocked"].items() if t in missing}
            result["queue"] = {"waiting": waiting, "repairs": repairs, "reserved": queue["reserved"],
                               "assigned": queue["symbols"] if queue["reserved"] else [],
                               "blocked": queue["blocked"], "day": queue["day"]}
    except (OSError, ValueError, KeyError, TypeError):
        # A missing optional queue manifest cannot suppress the qualified count.
        pass
    return result
