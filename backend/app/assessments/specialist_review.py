"""Explain instrument-specific coverage gaps using the dated, linked assessment.

A neutral fund ownership view may stand on verified identical concentration inputs.
This module never creates a rating, target, weight or permission to trade.
"""
from app.reconciliation.audit import iso
from app.valuation_model.routes import route_for


def _result(kind, reason, test, checks=(), *, current=False):
    return dict(kind=kind, reason=reason, next_test=test, current_basis=current, checks=list(checks))


def specialist_review(ticker, row, facts, body, expected, *, as_of=None, quote=None):
    if not body or body.get("status") == "ready" and not row.get("distribution"):
        return None
    if row.get("distribution"):
        if ticker == "FLEX":
            from app.valuation_model.flex_package import flex_review
            package = flex_review(facts, expected, as_of, quote)
            if package:
                return package
        return _result("distribution",
            "The price comparison crosses a possible distribution. One listed price cannot value both claims.",
            "Verify the ex-date and entitlement ratio, then reconcile the continuing shares and distributed rights once.")
    card = row.get("investigation") or {}
    inst = card.get("instrument") or {}
    route = route_for(ticker) or body.get("assignment") or {}
    kind = "foreign" if route.get("reporting_currency") else route.get("profile")
    if kind in ("bank", "fund", "foreign"):
        test = {"bank": "Reconcile common book, loss provisions and regulatory capital before a new bank review.",
                "fund": "Refresh the sponsor’s same-day NAV, holdings, distributions and currency exposure.",
                "foreign": "Reconcile local filings, listing ratio and same-date FX before a new valuation."}[kind]
        if (inst.get("kind") != kind or inst.get("ticker") != ticker or not inst.get("valid")
                or not expected or iso(inst.get("latest_close")) != expected):
            detail = card.get("finding") if card.get("kind") == "evidence" else None
            return _result(kind, detail or "The specialist reference is missing, stale or unmatched.", test)
        through, period = inst["through"], inst["period"]
        checks = [dict(label="Instrument evidence", value=period,
                       detail=f"Reference close {through}. Scenarios are unweighted and cannot authorize an entry.")]
        if kind in ("bank", "foreign") and body.get("specialist_id"):
            return _result(kind, "The House reviewed the specialist scenarios and withheld a target.",
                           (body.get("gap_review") or {}).get("resolution_test") or test,
                           current=bool(inst.get("same_inputs") and body.get("status") == "review_required"))
        if kind == "bank":
            return _result(kind,
                "The bank check reconciles common equity and credit costs. An industrial cash-flow test cannot price a bank.",
                test, checks)
        if kind == "foreign":
            currency = route["reporting_currency"]
            return _result(kind,
                f"The {currency} earnings and listing check is available. The House still lacks a reviewed forecast in {currency}.",
                test, checks)
        view = row.get("view") or {}
        day = iso(row.get("day"))
        captured = iso(inst.get("captured"))
        same_hold = bool(
            inst.get("same_inputs") and day and captured and captured <= day
            and 0 <= (expected-day).days <= 35 and body.get("valuation_day") == str(day)
            and view.get("label") == "Hold" and view.get("ownership") == "Neutral"
            and view.get("entry") == "Wait" and not view.get("review")
            and not body.get("method_disagreement") and not body.get("targets")
            and body.get("judge_leaning") == "neutral" and body.get("status") == "unavailable"
            and not any(f.get("level") == "block" for f in
                        (body.get("reconciliation") or {}).get("findings", [])))
        checks.append(dict(label="Top two issuers", value=f"{inst['concentration']:.1%}",
                           detail=f"Fund holdings dated {period}. A company earnings test does not apply."))
        reason = (f"Fund holdings are dated {period}. The {through} NAV comparison is historical."
                  if inst.get("historical") else f"Fund holdings are dated {period}. NAV is a reference only.")
        if not same_hold:
            reason += " The original report needs a matched fund review."
        return _result(kind, reason, test, checks, current=same_hold)

    # An available release may carry EPS and guidance but cannot replace missing
    # cash-flow, capital and balance-sheet statements in a new forecast.
    if not expected:
        return None
    period = iso(row.get("period"))
    released = [(end, filed) for doc in facts.get("issuer_disclosures", [])
                if doc.get("kind") == "earnings_release"
                and (end := iso(doc.get("period_end"))) and (filed := iso(doc.get("date")))
                and end <= filed <= expected and (not period or end > period)]
    if released:
        end, filed = max(released)
        gap = f"stop at {period}" if period else "are missing"
        return _result("release_gap",
            f"The {filed} release covers {end}, but the filed statements used for forecasting {gap}.",
            f"Reconcile the full statement for {end} before forecasting the next quarter.",
            [dict(label="Reported period", value=str(end), detail=f"Earnings release observed for {filed}.")])
    return None
