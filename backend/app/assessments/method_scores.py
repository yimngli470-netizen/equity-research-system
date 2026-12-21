"""Grade dated valuation legs without adding opinions to the analyst scorecard."""
from collections import defaultdict

NVIDIA_MODEL = "nvda-operating-2"


def _nvidia_estimates(body, row, due):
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
    fields = {"Operating P/E": "multiple", "EV / gross profit": "check_price", "DCF": "dcf"}
    for k in names:
        case = cases.get(k) or {}
        if (not isinstance(case, dict) or case.get("w_dcf") != 0 or case.get("blended") != case.get("multiple")
                or not all(positive(case.get(field)) for field in fields.values())):
            return {}
    values = {label: sum(weights[k] * cases[k][field] for k in names)
              for label, field in fields.items()}
    if abs(values["Operating P/E"] - row["target"]) > .00501:
        return {}
    values["Operating P/E"] = row["target"]
    return {name: round(value, 2) for name, value in values.items()}


def score_methods(rows, groups, bars, sessions):
    from .performance import day_of, grade, positive

    books = defaultdict(list)
    for row in rows:
        row.pop("method_estimates", None)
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
        weighted = row["ticker"] == "NVDA" and model == NVIDIA_MODEL
        if weighted:
            legs = _nvidia_estimates(b, row, due)
            if not legs:
                continue
            vintage = model
            row["method_estimates"] = []
        else:
            if row["ticker"] == "NVDA" and (b.get("assignment") or {}).get("check_policy") == "nvda-forward-operating-v1":
                vintage = "nvda-forward-operating-v1"
            legs = {"DCF":case.get("dcf"),"P/S" if case.get("multiple_ps") else "P/E":case.get("multiple")}
        pair = all(positive(x) for x in legs.values())
        for name, value in legs.items():
            if not positive(value):
                continue
            result = grade(dict(row, target=value, target_day=due), bars[row["ticker"]],bars["SPY"],sessions,12)
            if weighted:
                row["method_estimates"].append(dict(
                    method=name, price=value, error=result.get("target_error"), hit=result.get("target_hit")))
            if name == "P/E" and b.get("peer_aggregation") == "earnings_yield_v1":
                name = "P/E · peer basket"
            key = (profile,policy,vintage,name,pair,b.get("status")=="ready" and not row.get("deferred"))
            books[key].append((result,row["ticker"],due))
    out = []
    for (profile,policy,vintage,name,pair,issued),values in sorted(books.items()):
        scored = [result for result,_,_ in values if result.get("target_hit") is not None]
        out.append(dict(profile=profile,policy=policy,vintage=vintage,method=name,paired=pair,
                        weighted=vintage == NVIDIA_MODEL,
                        issued=issued,total=len(values), due_first=min(day for _,_,day in values),
                        graded=len(scored),tickers=len({t for _,t,_ in values}),
                        hits=sum(x["target_hit"] for x in scored),
                        mae=sum(abs(x["target_error"]) for x in scored)/len(scored) if scored else None))
    return out
