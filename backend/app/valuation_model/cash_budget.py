"""Reconcile annual cash assumptions before share funding. Inputs stay immutable."""
import math
import re
from datetime import date
from statistics import median
from urllib.parse import urlparse

from app.forecast.issuer_guidance import guidance_packet
from app.forecast.model import _add_months
from .economics import number, window_total
from .routes import cash_path

METRICS = ("operating_cash_margin", "capex_margin")
CALENDAR_V1 = "fy27-sales-weighted-v1"
CALENDAR_V2 = "fy27-rolling-reconciled-v2"

# Narrow on purpose. Do not turn a quarterly outlook, a capex run-rate, a
# segment number, net investment or a prior-year comparison into a cash plan.
_GUIDE = re.compile(
    r"(?:^|[•:]\s*)(?:we\s+)?(?:continue to\s+)?(?:expect|anticipate|project)\s+"
    r"(?:(?:full[- ]year|fiscal year|FY)\s*)?(20\d\d)\s+"
    r"(cash capital expenditures|cash capex|operating cash flow|cash from operations)"
    r"\s+(?:to be |of )?(?:approximately |about |around )?(?:between )?"
    r"\$([\d,]+(?:\.\d+)?)\s*(million|billion)?"
    r"(?:\s*(?:-|–|to|and)\s*\$?([\d,]+(?:\.\d+)?)\s*(million|billion))?"
    r"\s*[. •]*$", re.I)


def annual_guide(sources, year, at):
    candidates = {}
    for doc in guidance_packet(sources).values():
        url = urlparse(doc["source"])
        if (url.hostname not in {"sec.gov", "www.sec.gov"} or url.scheme != "https"
                or not url.path.startswith("/Archives/edgar/data/") or doc["date"] > str(at)):
            continue
        for text in (part for passage in doc["passages"].values() for part in passage.split("•")):
            if re.search(r"\b(withdraw\w*|suspend\w*|no longer expect\w*)\b", text, re.I) and re.search(
                    r"\b(cash capex|cash capital expenditures|operating cash flow|cash from operations)\b", text, re.I):
                raise ValueError("Review the withdrawal of issuer cash guidance before using earlier amounts.")
            match = _GUIDE.search(text.strip())
            if not match or int(match[1]) != year or not (match[4] or match[6]):
                continue
            key = METRICS[int(match[2].lower().startswith("cash cap"))]
            unit = {"million": 1e6, "billion": 1e9}
            low = float(match[3].replace(",", "")) * unit[(match[4] or match[6]).lower()]
            high = float(match[5].replace(",", "")) * unit[match[6].lower()] if match[5] else low
            if not 0 < low <= high or not math.isfinite(high+low):
                raise ValueError("Unusable issuer cash guidance.")
            prior = candidates.get(key)
            if prior and prior["date"] == doc["date"] and (low, high) != (prior["low"], prior["high"]):
                raise ValueError("Conflicting cash guidance on the same filing date.")
            if not prior or doc["date"] > prior["date"]:
                candidates[key] = dict(date=doc["date"], source=doc["source"], quote=match[0].strip(),
                                       year=year, low=low, high=high, annual=(low+high)/2)
    return candidates


def cash_inputs(fins, sources, at):
    history = []
    for row in fins[:12]:
        period = re.fullmatch(r"Q([1-4]) FY(20\d\d)", row.period or "")
        if (not period or row.source != "edgar" or not row.filed_date
                or not row.period_end_date <= row.filed_date <= at):
            break
        q, year = int(period[1]), int(period[2])
        if history and (year*4+q != history[-1]["index"]-1
                        or not 75 <= (date.fromisoformat(history[-1]["end"])-row.period_end_date).days <= 100):
            break
        rev, ocf, fcf = map(number, (row.revenue, row.operating_cash_flow, row.free_cash_flow))
        if not rev or rev <= 0 or ocf is None or fcf is None or ocf < fcf:
            break
        history.append(dict(index=year*4+q, quarter=q, year=year, end=str(row.period_end_date),
                            filed=str(row.filed_date), revenue=rev, operating_cash_margin=ocf,
                            capex_margin=ocf-fcf))
    weights = {}
    for k in METRICS:
        if len(history) >= 8:
            complete = history[:len(history)//4*4]
            ratios = [median(r[k]/r["revenue"] for r in complete if r["quarter"] == q)
                      for q in range(1, 5)]
            if min(ratios) > 0:
                weights[k] = ratios
    guide = {}
    last = history[0] if history else None
    if not last and fins:
        recent = re.fullmatch(r"Q([1-3]) FY(20\d\d)", fins[0].period or "")
        if recent and annual_guide(sources, int(recent[2]), at):
            raise ValueError("Incomplete fiscal year-to-date cash statements for issuer guidance.")
    if last and last["quarter"] != 4:
        guide = annual_guide(sources, last["year"], at)
        for key, item in guide.items():
            count = last["quarter"]
            if len(history) < count:
                raise ValueError("Incomplete fiscal year-to-date cash statements for issuer guidance.")
            actual = sum(x[key] for x in history[:count])
            if actual > item["high"]:
                raise ValueError("Reported cash already exceeds full-year guidance. Review dates and basis.")
            item.update(ytd=actual, remaining=max(0., item["annual"]-actual), quarters=4-count)
    return dict(history=history, weights=weights, guidance=guide,
                next_quarter=last["quarter"] % 4 + 1 if last else 1,
                basis="Quarterly median filed margins, rescaled to preserve rolling annual dollars before guidance. "
                      "Flat for insufficient or nonpositive seasonal history. Remaining fiscal-year guidance "
                      "uses the midpoint less reported YTD. Cash capex is interpreted as gross purchases "
                      "before proceeds and incentives.")


def allocate(rows, terms, budget, *, name=None):
    """Use seasonal allocations, with explicit overrides for dated cash assumptions."""
    path = cash_path(rows, terms)
    for key in METRICS:
        pattern = budget["weights"].get(key, [1.]*4)
        for start in range(0, len(path), 4):
            group = path[start:start+4]
            values = [pattern[(budget["next_quarter"]-1+i) % 4] for i in range(len(group))]
            sales = [q["revenue"] for q in group]
            if not all(number(v) and v > 0 for v in sales):
                raise ValueError("Positive sales required for cash allocation.")
            scale = terms[key][start//4]*sum(sales)/sum(x*y for x,y in zip(sales, values))
            for q, weight in zip(group, values):
                q[key] = scale*weight
        if "now_base" in budget and name == "base":
            from .software_cash import bridge
            bridge(path, key, budget)
        guide = budget["guidance"].get(key)
        if guide:
            covered = path[:guide["quarters"]]
            total = sum(q["revenue"]*q[key] for q in covered)
            if total <= 0:
                raise ValueError("Missing budget to allocate annual cash guidance.")
            for q in covered:
                q[key] *= guide["remaining"]/total
        if key == "capex_margin" and "fy2027_capex_usd" in terms:
            from .alphabet_cash import guidance
            annual = number(terms["fy2027_capex_usd"])
            year = path[1:5]
            if (guide != guidance() or annual is None or annual < 1e9 or not annual.is_integer() or
                    [str(q["end_approx"])[:7] for q in year] != ["2027-03", "2027-06", "2027-09", "2027-12"]):
                raise ValueError("Check Alphabet's fiscal 2027 capex amount, currency units and forecast periods.")
            subtotal = sum(q["revenue"]*q[key] for q in year)
            if subtotal <= 0:
                raise ValueError("Missing FY2027 capital spending weights.")
            # A rolling margin reset in October must not change the shape of a calendar
            # budget. Replay older saved plans with their original seasonal convention.
            policy = budget.get("calendar_capex")
            if policy in (CALENDAR_V1, CALENDAR_V2):
                calendar_sales = sum(q["revenue"] for q in year)
                for q in year:
                    q[key] = annual / calendar_sales
                if policy == CALENDAR_V2:
                    # Dec 2027 belongs to FY27 and to rolling year two. Allocate only
                    # the latter's residual to Mar–Sep 2028, preserving seasonality.
                    if [str(q["end_approx"])[:7] for q in path[5:8]] != ["2028-03", "2028-06", "2028-09"]:
                        raise ValueError("Check Alphabet's rolling year two forecast periods.")
                    rolling = terms[key][1] * sum(q["revenue"] for q in path[4:8])
                    residual = rolling - path[4]["revenue"] * path[4][key]
                    remaining = path[5:8]
                    seasonal = sum(q["revenue"] * q[key] for q in remaining)
                    if not 0 < residual < math.inf or not 0 < seasonal < math.inf:
                        raise ValueError("Alphabet's FY2027 capex conflicts with the rolling year two budget.")
                    for q in remaining:
                        q[key] *= residual / seasonal
            elif "calendar_capex" not in budget:
                for q in year:
                    q[key] *= annual / subtotal
            else:
                raise ValueError("Unknown calendar spending policy.")
        if any(not 0 <= q[key] <= 1 for q in path):
            raise ValueError("Reconciled cash margin is outside the supported range.")
    return path


def earnings_reference(projections, shares, price, sbc, pe, due):
    """Own trailing GAAP anchor, independently of DCF conversion or borrowing availability."""
    if not number(pe) or pe <= 0:
        return None
    cases = {}
    for name in ("bear", "base", "bull"):
        rows = projections[name]["quarters"]
        diluted = requested = shares
        start = _add_months(date.fromisoformat(rows[0]["end_approx"]), -3)
        income = window_total(rows, _add_months(due, -12), due, "net_income")
        for row in rows:
            end = date.fromisoformat(row["end_approx"])
            change = max(row["shares"]-requested, sbc*row["revenue"]/price)
            if start < due <= end:
                count = diluted + change*(due-start).days/(end-start).days
                if income is None or income <= 0 or count <= 0:
                    return None
                cases[name] = dict(income=income, shares=count, eps=income/count,
                                   price=round(income/count*pe, 2))
                break
            diluted, requested, start = diluted+change, row["shares"], end
    if len(cases) == 3:
        return dict(due=str(due), pe=pe, cases=cases,
                    basis="Own post-filing trailing GAAP P/E × target-year forecast profit per diluted share. "
                          "No buybacks. Forecast earnings as supplied, no separate debt or cash add-back. "
                          "An unweighted comparison only.")
