"""Score dated base-price legs, separately from published recommendations."""
from collections import defaultdict


def score_methods(rows, groups, bars, sessions):
    from .performance import day_of, grade, positive

    books = defaultdict(list)
    for row in rows:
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
        legs = {"DCF":case.get("dcf"),"P/S" if case.get("multiple_ps") else "P/E":case.get("multiple")}
        pair = all(positive(x) for x in legs.values())
        for name, value in legs.items():
            if not positive(value):
                continue
            result = grade(dict(row, target=value, target_day=due), bars[row["ticker"]],bars["SPY"],sessions,12)
            if name == "P/E" and b.get("peer_aggregation") == "earnings_yield_v1":
                name = "P/E · peer basket"
            key = (profile,policy,vintage,name,pair,b.get("status")=="ready" and not row.get("deferred"))
            books[key].append((result,row["ticker"],due))
    out = []
    for (profile,policy,vintage,name,pair,issued),values in sorted(books.items()):
        scored = [result for result,_,_ in values if result.get("target_hit") is not None]
        out.append(dict(profile=profile,policy=policy,vintage=vintage,method=name,paired=pair,
                        issued=issued,total=len(values), due_first=min(day for _,_,day in values),
                        graded=len(scored),tickers=len({t for _,t,_ in values}),
                        hits=sum(x["target_hit"] for x in scored),
                        mae=sum(abs(x["target_error"]) for x in scored)/len(scored) if scored else None))
    return out
