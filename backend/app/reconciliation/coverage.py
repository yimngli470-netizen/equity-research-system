"""Explain each saved valuation using only that run's observations and decisions."""
from app.forecast.model import ScenarioPath, aggregate, compile_scenario
from app.forecast.near_term import from_review, quarter_bridge
from .audit import CASES, iso, numeric


def coverage(facts, value, judge):
    from .specialist import identified
    method = value.get("method") or {}
    status = method.get("status")
    issues = method.get("issues") or []
    text = str(issues[0]) if issues else ""
    rows = facts.get("financials") or []
    releases = [d["period_end"] for d in facts.get("issuer_disclosures") or []
                if d.get("kind") == "earnings_release" and d.get("period_end")]
    end = max((str(q.get("period_end_date") or "") for q in rows), default="")
    cases = value.get("scenarios") or {}
    quote = value.get("price_at")
    challenge = (judge.get("scenario_review") or {}).get("status") == "challenged"
    data = dict(quote=quote, status=status, category="unavailable", reason=text[:240])
    if method.get("disagreement") and status == "ready":
        data.update(category="method disagreement", reason=method["disagreement"]["message"])
    elif status == "ready" and numeric(value.get("price_target")):
        data.update(category="approved", reason="Reviewed and priced.")
    elif challenge and status == "review_required" and text.startswith("Judge challenged"):
        data.update(category="challenged", reason="The judge declined to assign probabilities.")
    elif " ETF" in (facts.get("company", {}).get("name") or "").upper():
        data.update(category="fund", reason="A fund needs holdings and distributions. The company model has no issuer forecast.")
    elif identified(method):
        data.update(category="specialist review", reason=text[:240] or "The dated specialist cases need review.")
    elif not (method.get("scenario_packet") or {}).get("forecast_id"):
        if releases and max(releases) > end:
            data.update(category="stale statements",
                        reason=f"Release through {max(releases)}. Structured statements through {end or 'unknown'}.")
        else:
            usable = sum(numeric(q.get("revenue")) for q in rows)
            data.update(category="missing forecast",
                        reason=f"No linked forecast. {usable} of {len(rows)} starting quarters contain sales. Verify reporting units and share basis.")
    elif "stock-compensation" in text:
        count = sum(numeric(q.get("stock_based_comp")) for q in rows[:8])
        data.update(category="share compensation",
                    reason=f"{count} of {len(rows[:8])} starting quarters report share compensation. Reconcile dilution and buyback costs.")
    elif "earnings and FCF" in text:
        count = sum(numeric(q.get("free_cash_flow")) for q in rows[:8])
        data.update(category="cash flow", reason=f"Free cash flow in {count} of {len(rows[:8])} starting quarters. Check whether an equity or capital model is needed.")
    elif "Unstable earnings-to-cash" in text:
        conversion = (method.get("cash_conversion") or {}).get("observed_conversion")
        if numeric(conversion):
            data.update(category="reinvestment", reason=f"Historical FCF / net income {conversion:.1%}. Model reinvestment explicitly.")
    elif "funding gap" in text:
        data.update(category="funding", reason=text[:240])
    if set(cases) == set(CASES) and numeric(quote) and quote > 0:
        prices = [cases[k].get("blended") for k in CASES]
        if all(map(numeric, prices)):
            data.update(case_prices=prices, maximum_upside=round(max(prices) / quote - 1, 6),
                        dcf_only=all(cases[k].get("w_dcf") == 1 for k in CASES))
            anchor = method.get("comparable_anchor") or {}
            if data["dcf_only"]:
                data["multiple_limit"] = anchor.get("reason") or (
                    "Insufficient own through-cycle multiple history." if method.get("normalized_net_income")
                    and anchor.get("pe") is None else "No multiple applied by the valuation policy.")
    return data


def preview(forecast, inputs):
    """Apply the new quarter rule to prior saved assumptions, without issuing a forecast."""
    drivers = inputs["drivers"]
    revenue = [d["revenue"] for d in drivers[-4:]]
    shares = next(d["shares"] for d in reversed(drivers) if d.get("shares"))
    periods = from_review(drivers[-1]["period"], forecast.assumptions.get("guidance_review") or [],
                          forecast.as_of)
    scenario = forecast.assumptions["scenarios"]["base"]
    path = ScenarioPath.from_llm(scenario, inputs["medians"], actual_revenue=revenue,
                                 recent_growth=[q.get("revenue_yoy") for q in drivers[-4:]])
    bridge = quarter_bridge("base", path, scenario, revenue[0], shares, periods)
    rows = compile_scenario(path, revenue, iso(drivers[-1]["end"]), shares, next_quarter_factor=bridge["factor"])
    original = forecast.projections["base"]
    if rows[1:] != original["quarters"][1:]:
        return None
    return dict(bridge=bridge, issued_eps=original["quarters"][0]["eps"],
                issued_ntm=original["ntm_eps"], preview_ntm=aggregate(rows)["ntm_eps"])
