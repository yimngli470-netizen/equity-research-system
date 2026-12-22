"""Forecast-only NOW model. This module has no baseline or report parameter."""
from datetime import date
from decimal import Decimal as D, localcontext
from hashlib import sha256
from pathlib import Path

from app.forecast.model import _add_months
from .horizon import roll_flows
from .issuers.now_facts import ANCHOR, payments
from .issuers.now_independent import (
    ARR_MULTIPLE, ALLOCATION, AS_OF, CASES, DEBT_RATE, DEPRECIATION, LIFE, RESERVE,
    TAX, evidence, policy, project, summarize,
)
from .value import enterprise_terminal

VERSION = "now-fundamental-1"
HORIZONS = {"today": 0, "month_12": 12, "month_36": 36}
# Nominal operating rate from rounded Treasury + unlevered beta × implied ERP.
# Steady state assumptions are scenarios. No fitted pricing multiple.
RATE_INPUTS = dict(treasury=D(".0502"), beta=D("1.30"), premium=D(".0462"))
RATE = (RATE_INPUTS["treasury"] + RATE_INPUTS["beta"]*RATE_INPUTS["premium"]).quantize(D(".001"))
TAIL = {
    # Mature GAAP EBIT margin, return on new capital and full growth years after FY29.
    "bear": (D(".16"), D(".16"), 0),
    "base": (D(".23"), D(".24"), 1),
    "bull": (D(".29"), D(".32"), 2),
}


def _version():
    # Scope the independent digest to forecast and cash engine code and facts.
    # Changes to private texts or comparison logic cannot change this receipt.
    root = Path(__file__).parent
    files = ("now_fundamental.py", "issuers/now_independent.py", "issuers/now_facts.py",
             "../servicenow_filings.csv", "../software_cash.py", "ledger.py", "funding.py",
             "horizon.py", "extension.py", "value.py", "../../forecast/model.py")
    return sha256(b"".join(k.encode()+b"\0"+(root/k).read_bytes() for k in files)).hexdigest()


def _tail(last, rate, growth, ebit, roi, hold):
    """Fade the fully invested cash margin. No perpetual amortization add-back."""
    if not (0 <= growth < min(roi, rate) and 0 < ebit < 1 and 0 <= hold < 7):
        raise ValueError("Check maturity, return, discount rate and growth")
    mature = ebit*(1-TAX)*(1-growth/roi)
    revenue = last["revenue"]
    annual = []
    for step in range(1, 8):
        fade = D(max(0, step-hold))/(7-hold)
        g = last["growth"]+(growth-last["growth"])*fade
        margin = last["cash_margin"]+(mature-last["cash_margin"])*step/7
        revenue *= 1+g
        annual.append(dict(year=last["year"]+step, revenue=revenue, growth=g,
                           margin=margin, fcff=margin*revenue))
    nopat = revenue*(1+growth)*ebit*(1-TAX)
    terminal = enterprise_terminal(nopat, rate, growth, roi)
    return annual, dict(next_nopat=nopat, investment=nopat*growth/roi, cash=nopat*(1-growth/roi),
                        cash_margin=mature, value=terminal, rate=rate, growth=growth, ebit=ebit,
                        incremental_return=roi, hold=hold)


def run_case(history, case, *, path=None, rate=RATE, growth=D(".03"), ebit=None, roi=None,
             hold=None, accelerate=D(0)):
    drivers = policy(case) if path is None else path
    quarters = project(history, drivers, accelerate=accelerate)
    guidance, years = summarize(quarters, history)
    m, r, h = TAIL[case]
    annual, terminal = _tail(years[-1], rate, growth, m if ebit is None else ebit,
                             r if roi is None else roi, h if hold is None else hold)
    flows, start = [], ANCHOR
    for q in quarters:
        end = date.fromisoformat(q["end"])
        flows.append((start, end, q["fcff"], None))
        start = end
    for y in annual:
        end = date(y["year"], 12, 31)
        flows.append((start, end, y["fcff"], None))
        start = end
    # Quarterly FCFF excludes financing. Deduct contractual service once, on
    # actual payment dates, including remaining obligations beyond the terminal.
    debt = [(None, d, -principal-coupon*(1-TAX), DEBT_RATE) for d, principal, coupon in payments()]
    flows.extend(debt)
    t = history["trailing"]
    # Verify the ledger independently of the valuation-date stub convention.
    cash = t["liquid"]
    for q in quarters:
        cash += q["owner_cash"]
        if cash != q["funding"]["closing_cash"]:
            raise ArithmeticError("Quarterly funding roll failed")
    if abs(cash-t["liquid"]-sum(x for _, d, x, _ in flows if d <= date(2029, 12, 31))) > D(".01"):
        raise ArithmeticError("Debt schedule and operating ledger differ")
    # Pay a year's obligations before crediting that year's operations.
    # Reserve all remaining debt service when the explicit forecast ends.
    for row in annual:
        cash += sum(x for _, d, x, _ in debt if d.year == row["year"])
        if min(cash, cash+row["fcff"]) < RESERVE:
            raise ValueError("Unfunded annual debt or operating path")
        cash += row["fcff"]
    if cash+sum(x for _, d, x, _ in debt if d > end) < RESERVE:
        raise ValueError("Unfunded post-terminal debt")
    values = {}
    for k, months in HORIZONS.items():
        result = roll_flows(t["liquid"], RESERVE, ANCHOR, flows, terminal["value"], end,
                            t["shares"], rate, _add_months(AS_OF, months))
        check = result["operating_pv"]+result["net_claims"]-result["per_share"]*t["shares"]
        if abs(check) > D(".01"):
            raise ArithmeticError("Operating value and claims do not reconcile")
        values[k] = result
    return dict(drivers=drivers, quarters=quarters, guidance=guidance, years=years, annual=annual,
                terminal=terminal, values=values)


def _stresses(history, base):
    def price(**kwargs):
        c = run_case(history, "base", **kwargs)
        return {k: row["per_share"] for k, row in c["values"].items()}

    tests = {}
    for name, field, adjustment in (
        ("No incremental AI expansion", "ai_expansion", None),
        ("Subscription delivery costs +1 point", "subscription_margin", "-.01"),
        ("Stock pay +1 point", "stock_pay", ".01"),
        ("No new deals or their revenue", "purchases", None),
        ("Advances grow with sales", "advance_elasticity", ".15"),
        ("Advances at 65% of sales growth", "advance_elasticity", "-.20"),
        ("Capex +1 point", "capex", ".01"),
    ):
        p = policy("base")
        p[field] = [v+D(adjustment) if adjustment else D(0) for v in p[field]]
        tests[name] = price(path=p)
    tests["Move collections to Q4 to reach CFO guide"] = price(accelerate=base["guidance"]["cfo_gap"])
    tests["Prior 13.4% mature cash margin"] = price(ebit=D(".20"), roi=D(".03")*D(".152")/D(".018"))
    tests["Immediate growth fade"] = price(hold=0)
    tests["Hold FY29 growth three years"] = price(hold=3)
    tests["Terminal growth 2.5%"] = price(growth=D(".025"))
    tests["Terminal growth 3.5%"] = price(growth=D(".035"))
    grid = [dict(rate=rate, ebit=m, **price(rate=rate, ebit=m))
            for rate in (D(".10"), RATE, D(".1196")) for m in (D(".20"), D(".23"), D(".26"))]
    return tests, grid


def calculate():
    """Deterministic, stand-alone forecast. Only issuer facts and explicit policies."""
    with localcontext() as ctx:
        ctx.prec = 36
        history = evidence()
        cases = {name: run_case(history, name) for name in CASES}
        stresses, grid = _stresses(history, cases["base"])
        return dict(version=VERSION, engine=_version(), as_of=str(AS_OF), ticker="NOW",
                    status="research_only", history=history, cases=cases, stresses=stresses, grid=grid,
                    common=dict(rate_inputs=RATE_INPUTS.copy(), tax=TAX, debt_rate=DEBT_RATE, reserve=RESERVE,
                                arr_multiple=ARR_MULTIPLE, allocation=ALLOCATION, life=LIFE,
                                depreciation=DEPRECIATION))
