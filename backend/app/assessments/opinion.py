"""Separate a published ownership judgment from permission to price or trade it.

This policy is read-only. It cannot revise an analyst report, backfill a scored
decision, authorize an entry, or change the inputs of any execution experiment.
"""
from datetime import timedelta
from urllib.parse import urlsplit

from sqlalchemy import select

from app.assessments.performance import after, day_of, positive
from app.decision.presentation import house_view
from app.models.document import Document
from app.valuation_model.presentation import _current_method
from app.valuation_model.review import review_packet


def _normalized(text):
    return " ".join(text.split()) if isinstance(text, str) else ""


async def issuer_proof(db, ticker, day, action):
    """A risk-driven exit requires its originally verified issuer passage."""
    url = action.get("verified_source")
    quote = _normalized(action.get("issuer_quote"))
    if (action.get("exit_basis") != "business_impairment" or not url or not quote
            or not _normalized(action.get("mechanism")) or not isinstance(url, str)
            or not url.startswith("https://www.sec.gov/Archives/edgar/data/")
            or urlsplit(url).hostname != "www.sec.gov"):
        return False
    docs = await db.scalars(select(Document.content).where(
        Document.ticker == ticker, Document.source_url == url, Document.date <= day,
        Document.date >= day - timedelta(days=150),
        Document.doc_type.in_(("earnings_release", "current_exhibit", "current_report"))))
    return any(quote in _normalized(text) for text in docs)


def _linked_report(run, report, saved, price, period, today):
    """Check both the sealed decision and the still-current calculation, including same-day replacement."""
    if not run or not report or not saved or not price or report.status != "published":
        return False
    body = report.body
    original = saved.get("valuation") or {}
    method = original.get("method") or {}
    packet = method.get("scenario_packet") or {}
    judge = saved.get("judge") or {}
    live = price.method or {}
    day = run.as_of
    quote = day_of(body.get("price_date"))
    return bool(
        report.author == "house" and report.run_id == run.id and report.event_at >= run.event_at
        and run.ticker and run.evidence_id and judge.get("leaning")
        and saved.get("starting_evidence") == run.evidence_id and saved.get("decision") == body
        and judge.get("ticker") == run.ticker == price.ticker
        and judge.get("leaning") == body.get("judge_leaning")
        and packet and judge.get("reviewed_scenarios") == review_packet(packet)
        and day == price.as_of and price.horizon_months == 12
        and original.get("as_of") == body.get("valuation_day") == str(day)
        and day_of(packet.get("target_date")) == after(day, 12)
        and quote and 0 <= (day - quote).days <= 7 and positive(price.price_at)
        and price.price_at == body.get("price_at") == original.get("price_at") == packet.get("price")
        and body.get("price_date") == packet.get("price_date") == live.get("price_date")
        and packet.get("forecast_id") == body.get("forecast_id")
        and live.get("scenario_packet") == packet
        and live.get("version") == method.get("version")
        and body.get("status") == live.get("status") == method.get("status")
        and not any(f.get("level") == "block"
                    for source in (body, method, live)
                    for f in (source.get("reconciliation") or {}).get("findings", []))
        and not any(s.get("disagreement") for s in (method, live, packet))
        and not body.get("method_disagreement")
        and _current_method(live, as_of=day, forecast_as_of=price.forecast_as_of, today=today,
                            latest_financial_end=period)["status"] == body["status"])


async def opinion_basis(db, row, run, report, saved, price, facts, specialist, today):
    """Return the justification for a non-entry opinion. All common checks still apply."""
    view = row.get("view") or {}
    if (view.get("review") or view.get("label") not in ("Hold", "Reduce", "Sell", "Strong Sell")
            or not report or report.status != "published"):
        return None
    body = report.body
    if body.get("status") not in {"unavailable", "review_required"}:
        return None
    try:
        linked = _linked_report(run, report, saved, price, row["period"], today)
    except (KeyError, TypeError, AttributeError, ValueError):
        # A malformed historical packet cannot provide an exception.
        return None
    if not linked or run.ticker != row["ticker"]:
        return None
    if body.get("targets") or price.price_target is not None or (saved["valuation"].get("price_target") is not None):
        return None
    judge = saved["judge"]
    action = judge.get("investment_action") or {}
    approved = house_view(report.verdict, body.get("judge_leaning"), body.get("report_markdown"))
    if not approved or not isinstance(action, dict) or not action.get("mechanism"):
        return None
    if view.get("eps_explanation"):
        if approved["review"] != "adjusted_eps" or view["label"] != "Hold":
            return None
    elif approved["review"] or approved["label"] != view["label"] or judge.get("adjusted_eps_review_required"):
        return None
    status = (judge.get("scenario_review") or {}).get("status")
    if {"unavailable": "unavailable", "review_required": "challenged"}[body["status"]] != status:
        return None
    if row.get("distribution"):
        # An explicit Hold of both rights can stand without valuing either security.
        # Never infer it from a fallback HOLD or carry it through the ex-date.
        from app.valuation_model.flex_package import EXPECTED, REVIEWED, flex_guard
        packet = judge["reviewed_scenarios"]
        if (run.ticker == "FLEX" and REVIEWED <= run.as_of <= today < EXPECTED
                and specialist and specialist["kind"] == "distribution" and specialist.get("multiple_low")
                and specialist.get("price_date") and specialist.get("high") and specialist.get("low")
                and body["status"] == "unavailable" and not packet.get("cases")
                and packet.get("issues") == body.get("issues") == [flex_guard("FLEX", run.as_of, after(run.as_of, 12))]
                and price.method.get("financial_end") == str(row["period"]) == "2026-09-25"
                and report.verdict == "HOLD" and view.get("label") == "Hold" and view.get("entry") == "Wait"
                and action.get("entry") == "wait" and action.get("exit_basis") == "none"
                and not judge.get("adjusted_eps_review_required")
                and "AXM" in _normalized(body.get("report_markdown"))
                and "AXM" in _normalized(action.get("review_trigger"))):
            return "The House explicitly assessed both FLEX and the conditional AXM right. Wait for separate trading."
        return None
    if body.get("specialist_id"):
        # Only a deliberate wait supported by the same reviewed specialist facts.
        # A missing model, unresolved EPS issue or default HOLD never qualifies.
        from .recommendations import _same_model
        if (specialist and specialist["kind"] in ("foreign", "bank")
                and specialist["current_basis"] and status == "challenged"
                and report.verdict == "HOLD" and view.get("label") == "Hold"
                and view.get("entry") == "Wait" and action.get("entry") == "wait"
                and judge.get("leaning") in ("neutral", "bull", "strong_bull")
                and _same_model(body, price) and price.method.get("specialist_model")
                and body["specialist_id"] == (body.get("reconciliation") or {}).get("measures", {}).get("specialist_id")):
            return "The House explicitly advised waiting. It reviewed the specialist cases and declined to weight them."
        return None
    if specialist:
        if report.verdict == "HOLD" and specialist["current_basis"] and specialist["kind"] == "fund" and action.get("entry") == "wait":
            return "The original fund Hold used the same verified holdings. Fund NAV is a separate check."
        return None
    q = (facts.get("financials") or [{}])[0]
    if (not row.get("period") or q.get("period_end_date") != str(row["period"])
            or q.get("source") != "edgar" or not positive(q.get("revenue"))
            or not body.get("forecast_id") or price.method.get("financial_end") != str(row["period"])):
        return None
    if report.verdict == "HOLD" and view["label"] == "Hold":
        if action.get("entry") == "wait":
            return "The House advised waiting on the business evidence. No 12-month target was approved."
        if (action.get("entry") == "eligible" and judge.get("leaning") in ("bull", "strong_bull")
                and any(f.get("level") == "critical" and f.get("category") == "valuation"
                        for f in body.get("risk_flags") or [])):
            return "The judge was positive. The recorded valuation risk capped the House rating at Hold."
    if (report.verdict in ("REDUCE", "SELL", "STRONG_SELL") and judge.get("leaning") in ("bear", "strong_bear")
            and await issuer_proof(db, row["ticker"], run.as_of, action)):
        return "The published risk view cites a verified issuer disclosure about the business. It does not depend on a price target."
    return None


def target_problem(body):
    """Give the specific failure. A missing DCF never substitutes for an equity opinion."""
    if body.get("method_disagreement"):
        return "The valuation methods disagree."
    first = str(next(iter(body.get("issues") or []), ""))
    if first.startswith("Judge challenged"):
        return "The judge challenged the modeled scenario range."
    if first.startswith("Operating funding gap"):
        return "Funding capacity is unresolved in the operating forecast."
    if "stock-compensation" in first:
        return "Stock compensation is missing from the dilution model."
    if first.startswith("No company forecast"):
        return "No matching operating forecast is available."
    return "The House withheld the valuation."
