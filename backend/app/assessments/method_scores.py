"""Grade dated valuation legs without adding opinions to the analyst scorecard."""
from collections import defaultdict

# The sealed price model identifies both the issuer and the two market legs.
_WEIGHTED_MODELS = {
    "etn-cycle-2": ("ETN", "Price / operating cash flow", "EV / gross profit"),
    "etn-cash-1": ("ETN", "Price / operating cash flow", "EV / gross profit"),
    "amat-equipment-1": ("AMAT", "Equipment price / sales", "Equipment EV / operating income"),
    "googl-operating-1": ("GOOGL", "Price / operating cash flow", "EV / EBITDA"),
    "nvda-operating-2": ("NVDA", "Operating P/E", "EV / gross profit"),
    "msft-operating-1": ("MSFT", "Operating P/E", "EV / gross profit"),
    "now-cash-1": ("NOW", "EV / gross profit", "P / operating cash flow"),
}
_MARKET_TICKERS = {
    **{model: spec[0] for model, spec in _WEIGHTED_MODELS.items()},
    "amzn-segments-1": "AMZN",
}
_FUNDAMENTAL = "Fundamental base"


def _fundamental_price(body, row, model, due):
    """Only grade a prospective benchmark sealed with the matching published decision."""
    from .performance import after, positive

    saved = body.get("fundamental_value")
    if (not isinstance(saved, dict) or saved.get("version") != "fundamental-1"
            or saved.get("status") != "ready" or saved.get("reconstructed") is not False
            or not isinstance(model, str) or _MARKET_TICKERS.get(model) != row["ticker"]
            or saved.get("ticker") != row["ticker"] or body.get("status") != "ready"
            or type(saved.get("forecast_id")) is not int or saved["forecast_id"] <= 0
            or type(body.get("forecast_id")) is not int or saved["forecast_id"] != body["forecast_id"]
            or row.get("deferred") or body.get("method_disagreement")
            or not positive(row.get("target")) or not positive(saved.get("value"))
            or saved.get("as_of") != str(row["day"]) or body.get("valuation_day") != saved["as_of"]
            or due != after(row["day"], 12) or row.get("target_day") != due
            or saved.get("target_date") != str(due) or body.get("target_date") != str(due)
            or any(f["level"] == "existing" for f in (body.get("reconciliation") or {}).get("findings", []))):
        return None
    return saved["value"]


def _weighted_estimates(body, row, due, primary, check):
    """Rebuild the three 12-month estimates only from the same published run."""
    from .performance import positive

    cases = body.get("scenarios") or {}
    weights = body.get("probabilities") or {}
    names = ("bull", "base", "bear")
    if (body.get("status") != "ready" or not isinstance(weights, dict) or weights.get("source") != "judge"
            or not positive(row.get("target")) or row.get("target_day") != due
            or any(type(weights.get(k)) not in (int, float) or not 0 <= weights[k] <= 1 for k in names)
            or abs(sum(weights[k] for k in names) - 1) > 1e-6):
        return {}
    fields = {primary: "multiple", check: "check_price", "DCF": "dcf"}
    for k in names:
        case = cases.get(k) or {}
        if (not isinstance(case, dict) or case.get("w_dcf") != 0 or case.get("blended") != case.get("multiple")
                or not all(positive(case.get(field)) for field in fields.values())):
            return {}
    values = {label: sum(weights[k] * cases[k][field] for k in names)
              for label, field in fields.items()}
    if abs(values[primary] - row["target"]) > .00501:
        return {}
    values[primary] = row["target"]
    return {name: round(value, 2) for name, value in values.items()}


def score_methods(rows, groups, bars, sessions):
    from .performance import day_of, grade, positive

    books = defaultdict(list)
    for row in rows:
        row.pop("method_estimates", None)
        row.pop("fundamental_estimate", None)
        if row.get("legacy") or row["author"] != "house" or row["status"] != "published":
            continue
        b = groups[row["key"]][2]["house"].body
        case = (b.get("scenarios") or {}).get("base") or {}
        if any(f["level"]=="block" for f in (b.get("reconciliation") or {}).get("findings",[])):
            continue
        due = day_of(b.get("target_date")) or row.get("target_day")
        if not due or not 348 <= (due-row["day"]).days <= 378:
            continue
        profile = (b.get("assignment") or {}).get("profile","unassigned")
        policy = b.get("scale_version") or (b.get("assignment") or {}).get("version",1)
        vintage = b.get("valuation_version") or "Earlier release"
        if b.get("status") not in {"ready", "review_required"}:
            continue
        model = (b.get("assignment") or {}).get("price_model")
        weighted = isinstance(model, str) and model in _WEIGHTED_MODELS
        if model == "googl-operating-1" and (b.get("assignment") or {}).get("cash_policy") != "2026q3-calendar-v2":
            # Preserve grading for archived contracts with the old fiscal window.
            weighted = False
        if weighted:
            ticker, primary, check = _WEIGHTED_MODELS[model]
            if row["ticker"] != ticker:
                continue
            legs = _weighted_estimates(b, row, due, primary, check)
            if not legs:
                continue
            vintage = model
            row["method_estimates"] = []
        else:
            if row["ticker"] == "NVDA" and (b.get("assignment") or {}).get("check_policy") == "nvda-forward-operating-v1":
                vintage = "nvda-forward-operating-v1"
            legs = {"DCF":case.get("dcf"),"P/S" if case.get("multiple_ps") else "P/E":case.get("multiple")}
        pair = all(positive(x) for x in legs.values())
        for index, (name, value) in enumerate(legs.items()):
            if not positive(value):
                continue
            result = grade(dict(row, target=value, target_day=due), bars[row["ticker"]],bars["SPY"],sessions,12)
            if weighted:
                row["method_estimates"].append(dict(
                    method=name, price=value, error=result.get("target_error"), hit=result.get("target_hit")))
            if name == "P/E" and b.get("peer_aggregation") == "earnings_yield_v1":
                name = "P/E · peer basket"
            # Keep older rows alphabetical and show weighted runs in decision order.
            issued = b.get("status") == "ready" and not row.get("deferred")
            key = (profile, policy, vintage, index if weighted else -1, name, pair, issued)
            books[key].append((result,row["ticker"],due))
        # Keep the benchmark outside the paired and judge-weighted legs. Its price
        # never replaces row["target"] or contributes an additional House opinion.
        value = _fundamental_price(b, row, model, due)
        if value is not None:
            result = grade(dict(row, target=value), bars[row["ticker"]], bars["SPY"], sessions, 12)
            row["fundamental_estimate"] = dict(method=_FUNDAMENTAL, price=value,
                                               error=result.get("target_error"), hit=result.get("target_hit"))
            key = (profile, policy, b["fundamental_value"]["version"], -1, _FUNDAMENTAL, False, False)
            books[key].append((result, row["ticker"], due))
    out = []
    for (profile, policy, vintage, index, name, pair, issued), values in sorted(books.items()):
        scored = [result for result,_,_ in values if result.get("target_hit") is not None]
        out.append(dict(profile=profile,policy=policy,vintage=vintage,method=name,paired=pair,
                        weighted=index >= 0,
                        issued=issued,total=len(values), due_first=min(day for _,_,day in values),
                        graded=len(scored),tickers=len({t for _,t,_ in values}),
                        hits=sum(x["target_hit"] for x in scored),
                        mae=sum(abs(x["target_error"]) for x in scored)/len(scored) if scored else None))
        if name == _FUNDAMENTAL:
            out[-1]["benchmark"] = True
    return out
