"""Dated FCFF research for the December 2026 pilot. USD millions, million shares."""
from datetime import date
from decimal import Context, Decimal as D, localcontext
from hashlib import sha256
from importlib import import_module
from pathlib import Path

from app.forecast.model import _add_months
from .extension import number, day
from .value import _discount, enterprise_terminal

AS_OF = date(2026, 12, 21)
TICKERS = ("AMZN", "MU", "TSLA", "FLEX")
DATES = {name: _add_months(AS_OF, n) for name, n in (("today", 0), ("month_12", 12), ("month_36", 36))}
FIELDS = ("revenue", "ebit", "tax", "da", "capex", "wc", "other")
ZERO = D(0)


def _terms(leg):
    t = {k: number(leg[k]) for k in ("cash", "debt", "other", "shares", "rate", "growth", "roic",
                                       "margin", "tax")}
    for k in ("facility", "annual_service", "borrowing_rate"):
        t[k] = number(leg.get(k, ".05" if k == "borrowing_rate" else 0))
    if (min(t["cash"], t["debt"], t["facility"], t["annual_service"], t["borrowing_rate"]) < 0
            or t["shares"] <= 0 or not 0 <= t["tax"] < 1 or not 0 < t["margin"] <= 1
            or not 0 <= t["growth"] < min(t["rate"], t["roic"]) or t["rate"] >= 1):
        raise ValueError("Invalid claims or unfunded perpetual growth")
    return t


def _ledger(leg, t):
    """Reconcile operating and investment routes. Financing affects retained funds only."""
    n = leg.get("quarter_count", 12)
    prev = day(leg["anchor"])
    if (type(n) is not int or n < 12 or len(leg["rows"]) < n or
            not 0 <= (AS_OF-prev).days <= 100):
        raise ValueError("Need a current fiscal anchor and at least 12 explicit quarters")
    cash = t["cash"]
    rows = []
    for i, src in enumerate(leg["rows"]):
        end = day(src["end"])
        days = (end-prev).days
        if ((i < n and not 80 <= days <= 100) or (i >= n and not 355 <= days <= 375)
                or (i == 0 and end <= AS_OF)):
            raise ValueError("Inconsistent fiscal calendar")
        r = {k: number(src[k]) for k in FIELDS}
        if r["revenue"] <= 0 or min(r["capex"], r["da"]) < 0:
            raise ValueError("Invalid sales, depreciation or gross capex")
        invested = r["capex"]-r["da"]+r["wc"]+r["other"]
        cash_ops = r["ebit"]-r["tax"]+r["da"]-r["wc"]
        flow = cash_ops-r["capex"]-r["other"]
        if abs(flow-(r["ebit"]-r["tax"]-invested)) > D(".000001"):
            raise ArithmeticError("Operating cash does not reconcile")
        service = (t["annual_service"]+max(-cash, ZERO)*t["borrowing_rate"])*days/D("365.25")
        closing = cash+flow-service
        extra = {k: v for k, v in src.items() if k not in (*FIELDS, "end", "metrics")}
        rows.append(dict(r, diagnostics=extra, start=str(prev), end=str(end), fcff=flow, net_investment=invested,
                         opening=cash, service=service, closing=closing,
                         gap=max(ZERO, -closing-t["facility"]),
                         metrics={k: number(x) for k, x in src.get("metrics", {}).items()}))
        cash, prev = closing, end
    return rows


def _annual(rows):
    metrics = {}
    for k in rows[-1]["metrics"]:
        obs = [r["metrics"][k] for r in rows if k in r["metrics"]]
        metrics[k] = (sum(obs) if k.endswith("$m") else
                      sum(obs)/len(obs) if k.endswith("%") else obs[-1])
    return dict(end=rows[-1]["end"], metrics=metrics,
                **{k: sum(r[k] for r in rows) for k in (*FIELDS, "fcff", "net_investment")})


def operating(leg):
    t = _terms(leg)
    rows = _ledger(leg, t)
    n = leg.get("quarter_count", 12)
    series = [_annual(rows[i-4:i]) for i in range(4, n+1)]
    annual = series[(n % 4)::4]+[_annual([r]) for r in rows[n:]]
    # Nearest full fiscal year, never silently label a November window December.
    ref = min(series, key=lambda r: abs((day(r["end"])-date(2029, 12, 31)).days))
    next_sales = annual[-1]["revenue"]*(1+t["growth"])
    terminal_profit = next_sales*t["margin"]*(1-t["tax"])
    tv = enterprise_terminal(terminal_profit, t["rate"], t["growth"], t["roic"])
    return dict(name=leg["name"], terms=t, anchor=leg["anchor"], rows=rows, annual=annual,
                reference=ref, quarter_count=n, next_sales=next_sales, terminal=tv,
                next_fcff=tv*(t["rate"]-t["growth"]), peak_draw=max(ZERO, -min(r["closing"] for r in rows)),
                funding_gap=max(r["gap"] for r in rows),
                first_gap=next((r["end"] for r in rows if r["gap"]), None))


def value_at(business, when, rate_shift=ZERO, margin_shift=ZERO):
    """Sum remaining cash and retain elapsed cash once. Debt face rolls at par."""
    t, rows = business["terms"], business["rows"]
    when = day(when)
    if not day(business["anchor"]) <= when < day(rows[-1]["end"]):
        raise ValueError("Outside the explicit path")
    cash, explicit = t["cash"], ZERO
    rate = t["rate"]+rate_shift
    for r in rows:
        start, end = day(r["start"]), day(r["end"])
        if end <= when:
            cash = r["closing"]
            continue
        prior = max(ZERO, D((when-start).days)/(end-start).days)
        cash += (r["fcff"]-r["service"])*prior
        explicit += r["fcff"]*(1-prior)*_discount(when, end, rate)
    next_profit = business["next_sales"]*(t["margin"]+margin_shift)*(1-t["tax"])
    tv = enterprise_terminal(next_profit, rate, t["growth"], t["roic"])
    terminal = tv*_discount(when, day(rows[-1]["end"]), rate)
    claims = cash-t["debt"]+t["other"]
    equity = explicit+terminal+claims
    return dict(explicit=explicit, terminal=terminal, operating=explicit+terminal, claims=claims,
                cash=cash, equity=equity, shares=t["shares"], price=equity/t["shares"])


def price(case, when, **shifts):
    parts = [value_at(leg, when, **shifts) for leg in case["legs"]]
    out = dict(date=str(when), parts=parts, price=parts[0]["price"])
    if len(parts) == 2:
        # A retained child share belongs inside ex-FLEX. Only the distributed
        # leg goes to the holder separately. No claim about actual completion.
        pct, ratio, cost = (case[k] for k in ("retained", "ratio", "retained_haircut"))
        if not (0 <= pct < 1 and ratio > 0 and 0 <= cost <= 1):
            raise ValueError("Invalid separation terms")
        issued = parts[1]["shares"]*(1-pct)/parts[0]["shares"]
        if abs(issued-ratio) > D(".001"):
            raise ValueError("Distribution ratio does not reconcile to share bases")
        child = parts[1]["price"]*ratio
        stake = child*pct/(1-pct)*(1-cost)
        parent = parts[0]["price"]+stake
        out.update(ex_parent=parent, retained_value=stake, distributed=child, price=parent+child)
    return out


def evaluate(raw, ticker):
    if len(raw["legs"]) != (2 if ticker == "FLEX" else 1):
        raise ValueError("Unexpected business perimeter")
    result = dict(legs=[operating(l) for l in raw["legs"]], assumptions=raw["assumptions"],
                  details=raw.get("details", {}))
    if ticker == "FLEX":
        result.update(retained=number(raw["retained"]), ratio=number(raw["ratio"]),
                      retained_haircut=number(raw.get("retained_haircut", 0)))
    result["values"] = {name: price(result, when) for name, when in DATES.items()}
    result["funded"] = not any(x["funding_gap"] for x in result["legs"])
    return result


def calculate(ticker):
    if ticker not in TICKERS:
        raise ValueError("Unknown pilot issuer")
    module = import_module(f".issuers.{ticker.lower()}_independent", __package__)
    with localcontext(Context(prec=36)):
        inputs = module.build()
        if inputs["ticker"] != ticker or not inputs["sources"] or set(inputs["cases"]) != {"bear","base","bull"}:
            raise ValueError("Check issuer, source evidence and scenario coverage")
        cases = {k: evaluate(raw, ticker) for k, raw in inputs["cases"].items()}
        stresses = {}
        for name, raw in inputs["stresses"].items():
            alt = evaluate(raw, ticker)
            stresses[name] = dict(today=alt["values"]["today"]["price"],
                                  month_36=alt["values"]["month_36"]["price"], funded=alt["funded"],
                                  assumptions=alt["assumptions"], details=alt["details"],
                                  funding_gaps=[leg["funding_gap"] for leg in alt["legs"]])
        grid = [dict(rate_shift=r, margin_shift=m,
                     price=price(cases["base"], AS_OF, rate_shift=r, margin_shift=m)["price"])
                for r in map(D, ("-.01", "0", ".01")) for m in map(D, ("-.02", "0", ".02"))]
        root = Path(__file__).parent
        files = [Path(__file__), Path(module.__file__), root/"value.py", root/"extension.py",
                 root/"../../forecast/model.py"]
        if ticker == "FLEX":
            files.append(root/"claims.py")
        if ticker == "AMZN":
            files.append(root.parent/"amazon_filings.csv")
        code = sha256(b"".join(p.name.encode()+b"\0"+p.read_bytes() for p in files)).hexdigest()
        return dict(ticker=ticker, as_of=str(AS_OF), status="research_only", engine=code,
                    version="independent-1", sources=inputs["sources"], notes=inputs["notes"],
                    cases=cases, stresses=stresses, grid=grid)
