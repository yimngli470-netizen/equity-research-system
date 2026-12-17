"""Describe the latest sealed 012 classifications. No eligibility or write path here."""
from datetime import date, datetime, time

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
