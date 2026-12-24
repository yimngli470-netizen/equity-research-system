"""Historical NOW sensitivities for comparison after independent underwriting.

These paths share the saved House operating forecast. Neither is an input to
the independent valuation. Money is in USD, shares in units, rates in decimals.
"""
from datetime import date
from decimal import Decimal as D

from app.forecast.model import _add_months
from .extension import day, quarter_ends
from .funding import roll_forward
from .horizon import roll_flows
from .issuers.now import RESERVE, TAX, _cash_at, _money, funded_value, prepare, run_case
from .issuers.now_facts import ANCHOR, BALANCES, M
from .ledger import reconcile_cash
from .value import _schedule


def roll(cash, reserve, anchor, quarters, options, value, as_of):
    """Extend the original 12-quarter pilot's fixed-share convention."""
    if value["basis"] != "owner" or options["shares"] != options["shares_12"]:
        raise ValueError("NOW replay requires fixed shares and signed financing cash")
    anchor = day(anchor)
    ends = quarter_ends(quarters, anchor=anchor)
    flows = _schedule(quarters, ends, anchor, "owner", value["years"])
    for item in options["post_year3_cash"]:
        if day(item["date"]) <= ends[-1]:
            raise ValueError("Additional payments must follow the quarterly forecast")
        flows.append((None, item["date"], item["amount"], item.get("rate", options["post_year3_rate"])))
    return roll_flows(cash, reserve, anchor, flows, value["terminal"], value["terminal_date"],
                      options["shares"], value["rate"], as_of)


def _revised(inputs, original):
    """Retain sales, EBIT, Q4 collections and the original debt service schedule."""
    at = inputs["as_of"]
    opening = cash = inputs["history"]["trailing"]["liquid"]
    debt = inputs["history"]["debt_face"]
    options = original["options"].copy()
    assumptions = dict(original["assumptions"], advance_factor=D(".8"), deal_rate=D(".03"),
                       mature_ebit=D(".20"), net_reinvestment=D(".018"))
    previous = M*BALANCES[-1][1]
    quarters = []
    for i, row in enumerate(original["quarters"]):
        # December's guided quarter stays intact. Each later balance grows
        # with 80% of the same-quarter sales growth, on its own revised base.
        deferred = row["deferred_revenue"]
        if i:
            prior_sales = inputs["anchors"][i] if i < 4 else quarters[i-4]["revenue"]
            prior_balance = M*BALANCES[i][1] if i < 4 else quarters[i-4]["deferred_revenue"]
            growth = row["revenue"]/prior_sales - 1
            deferred = _money(prior_balance * (1 + assumptions["advance_factor"]*growth))
        change = deferred - previous - row["advance_change"]
        previous = deferred
        src = row["ledger"]["inputs"].copy()
        src["delta_wc"] -= change
        src["cfo"] += change
        src["acquisitions"] = _money(assumptions["deal_rate"]*row["revenue"])
        ledger = reconcile_cash(**src)
        due = -src["net_borrowing"]
        funding = roll_forward(ledger=ledger, opening_cash=cash, reserve=RESERVE,
                               opening_debt=debt, opening_shares=options["shares"],
                               repayment=due, due=due)
        if (ledger["residual"] or funding["status"] != "ready"
                or cash + sum(p["amount"] for p in row["dated_cash"]) < RESERVE):
            raise ValueError("Unreconciled or unfunded revised NOW cash at " + row["end"])
        cash, debt = funding["closing_cash"], funding["closing_debt"]
        quarters.append(dict(q=i+1, end=row["end"], revenue=row["revenue"], ledger=ledger,
                             deferred_revenue=deferred, dated_cash=row["dated_cash"],
                             nopat=ledger["nopat"], owner_cash=ledger["owner_cash"],
                             fcff=ledger["fcff"], extension_cash=ledger["fcff"]))

    mature_nopat = assumptions["mature_ebit"]*(1-TAX)
    options.update(surplus=_cash_at(quarters, at, opening)-RESERVE,
                   surplus_12=_cash_at(quarters, _add_months(at, 12), opening)-RESERVE,
                   rate=D(".11"), mature_nopat_margin=mature_nopat,
                   mature_margin=mature_nopat-assumptions["net_reinvestment"])
    return dict(quarters=quarters, options=options, assumptions=assumptions,
                value=funded_value(quarters, options, cash, RESERVE))


def _summary(inputs, case):
    quarters, options, value = case["quarters"], case["options"], case["value"]
    opening = inputs["history"]["trailing"]["liquid"]
    summary = {}
    for name, months in (("today", 0), ("month_12", 12), ("month_36", 36)):
        at = _add_months(inputs["as_of"], months)
        result = roll(opening, RESERVE, ANCHOR, quarters, options, value, at)
        if months <= 12 and abs(result["equity"] - value[name]["equity"]) > D(".01"):
            raise ArithmeticError("Historical NOW roll differs from the original cash path")
        summary[name] = result

    last = quarters[-4:]
    flows = [q["ledger"]["inputs"] for q in last]
    cash = sum(q["fcff"] for q in last)
    summary["year_3"] = dict(
        period_end=last[-1]["end"], sales=sum(q["revenue"] for q in last), cash=cash,
        pre_deal=cash+sum(f["acquisitions"] for f in flows),
        proxy=sum(f["cfo"]-f["capex"]-f["sbc"] for f in flows))
    summary["assumptions"] = dict(case["assumptions"], rate=value["rate"], growth=value["growth"],
                                  mature_margin=options["mature_margin"], hold=options["hold"])
    return summary


def benchmark(forecast, as_of):
    """Replay the December 21 pilot and revised sensitivity on a sealed forecast."""
    at = day(as_of)
    if at != date(2026, 12, 21):
        raise ValueError("Historical NOW assumptions apply only to December 21, 2026")
    inputs = prepare(forecast, at)
    original = run_case(inputs, "base")
    return dict(as_of=str(at), forecast_id=inputs["packet"]["id"],
                forecast_hash=inputs["packet"]["content_sha256"],
                original=_summary(inputs, original), revised=_summary(inputs, _revised(inputs, original)))
