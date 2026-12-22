"""Join comparisons only after sealing the quote-independent owner valuation."""
from datetime import date
from decimal import Decimal as D

from .issuers.now_facts import ANCHOR, M

from .dilution import simulate
from .issuers.now import CASES, RATE, RESERVE, reprice
from .ledger import amount


def solve(case, key, target, *, horizon="today", rate=RATE):
    """One-variable increasing inversions. Return the bounds and forward check."""
    low, high = {"mature_margin": (D(".01"), D(".35")),
                 "extension_growth": (D(0), D(".35"))}[key]
    target = amount("target", target)

    def forward(x):
        changes = {key: x, "rate": rate}
        # Hold mature net investment constant. Price the implied EBIT too.
        if key == "mature_margin":
            changes["mature_nopat_margin"] = x+case["assumptions"]["net_reinvestment"]
        return reprice(case, **changes)[horizon]["per_share"]

    grid = [forward(low+(high-low)*i/8) for i in range(9)]
    audit = dict(horizon=horizon, driver=key, target=target, low=low, high=high,
                 lower_value=grid[0], upper_value=grid[-1], rate=rate)
    if any(x >= y for x, y in zip(grid, grid[1:])):
        return dict(audit, status="unavailable", reason="Non-monotone pricing")
    if not grid[0] <= target <= grid[-1]:
        return dict(audit, status="unavailable", reason="No solution in the policy interval")
    for _ in range(44):
        mid = (high+low)/2
        if forward(mid) < target:
            low = mid
        else:
            high = mid
    x = (high+low)/2
    check = forward(x)
    if abs(check-target) > D(".0001"):
        raise ArithmeticError("Reverse calculation failed repricing")
    return dict(audit, status="ready", required=x, repriced=check)


def pair(value):
    return {k: value[k]["per_share"] for k in ("today", "month_12")}


def _house(issuer, base):
    report = issuer.get("house") or {}
    target = report.get("valuation") or {}
    market = (target.get("method") or {}).get("market_model") or {}
    packet = (target.get("method") or {}).get("scenario_packet") or {}
    forecast = issuer["forecast"]
    if (not target or not (report.get("body") or {}).get("targets")
            or target.get("as_of") != base["value"]["today"]["as_of"]
            or packet.get("target_date") != base["value"]["month_12"]["as_of"]
            or report.get("body", {}).get("forecast_id") != forecast["id"]
            or packet.get("forecast_id") != forecast["id"]
            or market.get("forecast") != forecast["content_sha256"]
            or market.get("ticker") != "NOW" or target.get("horizon_months") != 12
            or (target.get("method") or {}).get("status") != "ready"):
        return dict(status="unavailable", reason="No comparable sealed House target")
    original = target["scenarios"]
    cases = {k: {j: amount(j, original[k][j]) for j in
                 ("dcf_today", "dcf", "blended", "check_price")} for k in CASES}
    result = dict(status="ready", cases=cases, report_id=report["report_id"],
                  market_label=market["primary_label"], check_label=market["check_label"],
                  reference=target["price_at"], reference_day=market["quote_date"])
    weights = target.get("probabilities") or {}
    if weights.get("source") == "judge" and all(weights.get(c) is not None for c in CASES):
        w = {k: amount("weight", weights[k]) for k in CASES}
        if sum(w.values()) == 1:
            result["weights"] = w
    rates = (target.get("sensitivity") or {}).get("rates") or []
    if len(rates) == 3 and target["sensitivity"].get("discount_basis") == "cost_of_equity":
        rate = amount("legacy equity rate", rates[1])
        if abs(rate-D(str(target["wacc"]["cost_of_equity"]))) <= D(".00005"):
            result.update(rate=rate, matched_rate=pair(reprice(base, rate=rate)))
    return result


def cash_difference(base, fundamental):
    """Same calendar window, before financing. Fundamental reports USD millions."""
    start, end = (date.fromisoformat(base["value"][key]["as_of"]) for key in ("today", "month_12"))
    totals = {}
    prior = ANCHOR
    for q in base["quarters"]:
        close = date.fromisoformat(q["end"])
        w = D(max(0, (min(close, end)-max(prior, start)).days))/(close-prior).days
        src = q["ledger"]["inputs"]
        for k, value in dict(nopat=q["nopat"], da=src["depreciation"], wc=-src["delta_wc"],
                             capex=-src["capex"], acquisition=-src["acquisitions"],
                             fcff=q["fcff"]).items():
            totals[k] = totals.get(k, D(0))+value*w
        prior = close
    generic = D(str(fundamental["first_cash"]))*M
    implied = (D(str(fundamental["second_sales"]))-D(str(fundamental["first_sales"])))*M
    implied /= D(str(fundamental["sales_to_capital"]))
    return dict(start=str(start), end=str(end), generic=generic, implied_investment=implied,
                nopat_change=totals["nopat"]-generic-implied, **totals)


def compare(issuer, calculation):
    base, history = calculation["cases"]["base"], calculation["history"]
    if calculation["forecast_id"] != issuer["forecast"]["id"]:
        raise ValueError("Different forecasts")
    today = base["value"]["today"]["as_of"]
    due = base["value"]["month_12"]["as_of"]
    try:
        house = _house(issuer, base)
    except (KeyError, TypeError, ValueError):
        house = dict(status="unavailable", reason="Incomplete House cases or reference data")
    if house.get("weights"):
        w = house["weights"]
        for method, field in (("dcf_today", "fair_value"), ("blended", "price_target")):
            published = amount(field, issuer["house"]["valuation"][field])
            if abs(sum(w[k]*house["cases"][k][method] for k in CASES)-published) > D(".01"):
                raise ValueError("Saved weights do not reproduce the House result")
        house["weighted"] = {j: sum(w[k]*house["cases"][k][j] for k in CASES)
                             for j in ("dcf_today", "dcf", "blended", "check_price")}
        house["pilot_at_house_weights"] = {
            j: sum(w[k]*calculation["cases"][k]["value"][j]["per_share"] for k in CASES)
            for j in ("today", "month_12")}
    fundamental = issuer.get("fundamental") or {}
    if (fundamental.get("status") != "ready" or fundamental.get("target_date") != due
            or fundamental.get("forecast_hash") != issuer["forecast"]["content_sha256"]):
        fundamental = dict(status="unavailable", reason="No matched fundamental value")
    analysts = {}
    for k, report in issuer.get("reports", {}).items():
        body = report["body"]
        view = body.get("outlook_12m") or {}
        if (view.get("date") == due and report["as_of"] == today and view.get("target_usd")
                and body.get("quote_usd") and body.get("quote_date")):
            analysts[k] = dict(target=view["target_usd"], quote=body.get("quote_usd"),
                               reference_day=body.get("quote_date"), report_id=report["report_id"])
    result = dict(house=house, analysts=analysts, fundamental=fundamental)
    if fundamental.get("status") == "ready":
        result["cash_difference"] = cash_difference(base, fundamental)
    ref = issuer.get("quote") or {}
    if ref.get("date") != today or ref.get("ticker") != "NOW" or ref.get("currency") != "USD":
        return dict(result, market_status="unavailable", reason="No matching USD close")
    close = amount("close", ref["close"]).quantize(D(".01"))
    if not close:
        raise ValueError("Positive close required")
    result.update(market_status="ready", close=close,
                  reverse=dict(margin=solve(base, "mature_margin", close),
                               growth=solve(base, "extension_growth", close),
                               flat=solve(base, "mature_margin", close, horizon="month_12"),
                               hurdle=solve(base, "mature_margin", close*(1+RATE), horizon="month_12")),
                  dilution=simulate(base["quarters"], shares=1_037_917_000,
                                    cash=history["trailing"]["liquid"], reserve=RESERVE,
                                    debt=history["debt_face"], reference_price=close))
    if house.get("rate"):
        result["reverse"]["matched_rate"] = solve(base, "mature_margin", close, rate=house["rate"])
    return result
