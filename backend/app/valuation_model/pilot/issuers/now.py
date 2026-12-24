"""NOW owner earnings pilot. Only the filtered operating packet enters pricing."""
from datetime import date
from decimal import Decimal as D

from app.forecast.model import _add_months
from ... import cash_budget
from ..extension import validate_forecast
from ..funding import roll_forward
from ..ledger import reconcile_cash, amount
from ..value import valuate
from .now_facts import ANCHOR, AMORTIZATION, BALANCES, M, budget, filings, historical, payments

VERSION = "now-owner-1"
CASES = ("bear", "base", "bull")
# Reviewed as hypotheses, never fit to the stock or to other valuations.
TAX, RATE, GROWTH, DEBT_RATE = map(D, (".24", ".10", ".03", ".05"))
RESERVE = 1500*M
# mature EBIT, growth investment net of depreciation and customer advances,
# hold beyond year three, future M&A spending per sales dollar, annual renewal, expansion.
POLICY = {
    "bear": (".15", ".014", 0, ".025", ".95", ".07"),
    "base": (".22", ".0072", 1, ".015", ".98", ".10"),
    "bull": (".28", ".0028", 2, ".010", ".99", ".12"),
}


def operating_packet(forecast):
    """Whitelist only versioned forecast fields. No analyst opinions or market fields."""
    if not forecast or forecast.get("ticker") != "NOW" or forecast.get("horizon_quarters") != 12:
        raise ValueError("Need the original twelve-quarter NOW forecast")
    if not forecast.get("content_sha256") or not forecast.get("evidence_id"):
        raise ValueError("Unversioned NOW forecast")
    assumptions, projections = {}, {}
    for case in CASES:
        src = forecast["assumptions"]["scenarios"][case]
        terms = src["valuation_inputs"]
        assumptions[case] = {k: src[k] for k in
                             ("revenue_yoy_path", "gross_margin_path", "operating_margin_path")}
        assumptions[case]["valuation_inputs"] = {k: terms[k] for k in
                                                ("capex_margin", "operating_cash_margin", "maturity_year")}
        compiled = forecast["projections"][case]
        projections[case] = dict(
            adjustments=compiled.get("adjustments", []),
            quarters=[{k: q[k] for k in ("q", "end_approx", "revenue", "operating_income",
                                          "gross_margin", "operating_margin", "revenue_yoy")}
                      for q in compiled["quarters"]])
    return dict(id=forecast["id"], as_of=forecast["as_of"], evidence_id=forecast["evidence_id"],
                content_sha256=forecast["content_sha256"], projections=projections,
                assumptions={"scenarios": assumptions})


def prepare(forecast, at):
    packet = operating_packet(forecast)
    if not 0 <= (at-date.fromisoformat(packet["as_of"])).days <= 35:
        raise ValueError("Stale or future NOW forecast")
    rows = filings(at)
    anchors = [D(r["q_sales"])*M for r in rows[-4:]]
    audit = validate_forecast(packet["projections"], packet["assumptions"], actual_revenue=anchors)
    return dict(packet=packet, as_of=at, anchors=anchors, audit=audit, history=historical(rows),
                budget=budget(rows, at))


def _money(x):
    return D(str(x)).quantize(D(".01"))


def _case_inputs(inputs, case):
    raw = inputs["packet"]["assumptions"]["scenarios"][case]
    rows = inputs["packet"]["projections"][case]["quarters"]
    terms = raw["valuation_inputs"]
    for key in ("capex_margin", "operating_cash_margin"):
        if len(terms[key]) != 3 or any(not 0 < amount(key, m) < 1 for m in terms[key]):
            raise ValueError("Three explicit cash budgets required")
    for i, row in enumerate(rows):
        if (row["end_approx"][:7] != str(_add_months(date(2026, 12, 31), i*3))[:7]
                or abs(D(str(row["gross_margin"]))-D(str(raw["gross_margin_path"][i]))) > D(".00005")
                or not 0 < row["operating_margin"] < row["gross_margin"] < 1):
            raise ValueError("Review forecast calendar or gross margin")
    path = cash_budget.allocate(rows, terms, inputs["budget"], name=case)
    return path, terms["maturity_year"]


def _contract_bridge(*, sales, service, previous, renewal, expansion, acquired, coverage):
    # Subscription-revenue equivalent waterfall. New wins are a requirement,
    # not a claim about actual contracted ACV or disclosed organic growth.
    opening = previous
    retained = _money(opening*renewal)
    upsell = _money(retained*expansion)
    subscription = sales-service
    required = subscription-retained-upsell-acquired
    if coverage > subscription or min(service, subscription, retained) < 0:
        raise ValueError("Contract coverage exceeds eligible sales")
    return dict(subscription=subscription, services=service, opening=opening,
                lost=opening-retained, retained=retained, expansion=upsell,
                acquired_contribution=acquired, required_net_new=required,
                illustrative_existing_coverage=coverage, uncovered=subscription-coverage)


def _cash_at(quarters, at, opening):
    """Retain cash through the observation date. Never accrue maturities."""
    start = ANCHOR
    cash = opening
    for q in quarters:
        end = date.fromisoformat(q["end"])
        if at <= start:
            break
        cash += q["fcff"] * (min(end, at)-start).days / (end-start).days
        cash += sum(item["amount"] for item in q["dated_cash"] if item["date"] <= str(at))
        start = end
    return cash


def _debt_payment(when, principal, interest):
    return dict(date=str(when), amount=-principal-interest*(1-TAX), rate=DEBT_RATE)


def funded_value(quarters, options, cash, reserve):
    """Test extension liquidity from Q12 closing cash without changing the DCF."""
    result = valuate(quarters, **options)
    start = date.fromisoformat(quarters[-1]["end"])
    # Reuse signed, undiscounted payments already included once in the DCF.
    payments = {}
    for flow in result["today"]["flows"]:
        if flow["start"] is None and flow["date"] > quarters[-1]["end"]:
            due = date.fromisoformat(flow["date"])
            payments[due] = payments.get(due, D(0)) + flow["cash"]

    checkpoints = []

    def check(when, available):
        if available < reserve:
            raise ValueError(f"Unfunded NOW reserve on {when}: cash ${available:,.2f} "
                             f"below ${reserve:,.2f} by ${reserve-available:,.2f}")
        checkpoints.append(dict(date=str(when), cash=available))

    check(start, cash)
    for year in result["years"][3:]:
        end = date.fromisoformat(year["end"])
        # As in the horizon roll, operations accrue uniformly. Check each
        # payment before crediting the rest of the year's operating cash.
        for due, payment in payments.items():
            if start < due <= end:
                cash += payment
                accrued = year["cash"] * (due-start).days / (end-start).days
                check(due, cash+accrued)
        cash += year["cash"]
        check(end, cash)
        start = end
    # The terminal value cannot pay a bill. Reserve the remaining contractual
    # service from retained cash without relying on further operations.
    for due, payment in payments.items():
        if due > start:
            cash += payment
            check(due, cash)
    result["extension_funding"] = checkpoints
    return result


def run_case(inputs, case, *, no_deals=False, pay_shift=D(0), collection_delay=D(0),
             guided=True, reserve=RESERVE, extra_compute=D(0),
             flat_advances=False):
    """Three rolling fiscal years. Preserve the House original even under stress."""
    rows, years = _case_inputs(inputs, case)
    ebit_margin, reinvest, hold, deal_rate, renewal, expansion = POLICY[case]
    margin = (D(ebit_margin)-extra_compute)*(1-TAX)-D(reinvest)
    at = inputs["as_of"]
    history = inputs["history"]
    shares = history["trailing"]["shares"]
    opening = history["trailing"]["liquid"]
    cash, debt = opening, history["debt_face"]
    if debt-history["unamortized_discounts"] != history["trailing"]["debt"]:
        raise ValueError("Debt book to face mismatch")
    maturities = payments()
    start = ANCHOR
    ar, deferred, commissions = (v*M for v in BALANCES[-1])
    quarters = []
    # Q4 FY25, Q1–Q3 FY26 subscription sales, USD millions per releases.
    prior_sub = [v*M for v in (3466, 3671, 3877, 3988)]
    annual_sales = [sum(_money(q["revenue"]) for q in rows[j:j+4]) for j in (0, 4, 8)]
    new_arr = D(0)
    for i, row in enumerate(rows):
        end = _add_months(date(2026, 12, 31), i*3)
        original = _money(row["revenue"])
        # Acquired revenues enter from the next quarter, at an assumed 6x ARR.
        # The no-deal case strips these cohorts from the saved consolidated path.
        deal = _money(original*D(deal_rate))
        cohort = _money(new_arr/4)
        excluded = cohort if no_deals else D(0)
        sales = original-excluded
        new_arr += deal/6
        spend = D(0) if no_deals else deal
        stock = _money(sales*(D(".155")-D(".002")*i+pay_shift))
        before_pay_stress = (D(str(row["operating_income"])) - excluded*D(str(row["operating_margin"]))
                             - sales*extra_compute)
        ebit = _money(before_pay_stress - sales*pay_shift)
        # The incremental stock pay ends at Q12. Restore only its after-tax
        # cost in the transition anchor, retaining any permanent compute cost.
        temporary_cost = (_money(before_pay_stress)-ebit)*(1-TAX)
        # Allocate the filed cost mix as a diagnostic. Total expenses remain the House path.
        gross = _money(sales*(D(str(row["gross_margin"]))-extra_compute))
        opex = gross-ebit
        sm, rd = _money(opex*1271/2510), _money(opex*956/2510)
        services = _money(sales*118/4106)
        subscription = sales-services
        coverage = _money((13650 if i < 4 else 16050*D(".45"))*M*original/annual_sales[i//4])
        prior = prior_sub[i]
        acquired = D(0) if no_deals else cohort-(quarters[i-4]["cohort"] if i >= 4 else D(0))
        contract = _contract_bridge(sales=sales, service=services, previous=prior,
                                    renewal=D(renewal), expansion=D(expansion),
                                    acquired=acquired, coverage=coverage)
        prior_sub.append(subscription)
        if i == 0 and case == "base" and not (4245*M <= subscription <= 4255*M):
            raise ValueError("Base subscription revenue outside dated Q4 guide")
        # Seasonal receivables, deferred revenue and commissions retain their
        # same-quarter relationship to sales. Other net working capital held flat.
        scale = sales/inputs["anchors"][i % 4]
        next_ar, next_deferred, next_comm = (_money(x*M*scale) for x in BALANCES[i % 4])
        if flat_advances and i >= 4:
            next_deferred = quarters[i-4]["deferred_revenue"]
        delta_deferred, delta_comm = next_deferred-deferred, next_comm-commissions
        billed = sales+delta_deferred
        da_pp = _money(sales*D(".04"))
        amort = M*AMORTIZATION[end.year-2026]/(1 if i == 0 else 4)
        capex = _money(sales*D(str(row["capex_margin"])))
        house_cfo = _money(original*D(str(row["operating_cash_margin"])))
        scheduled = [(d, p, c) for d, p, c in maturities if start < d <= end]
        dated = [_debt_payment(*v) for v in scheduled]
        principal = sum((p for d, p, c in scheduled), D(0))
        coupon = sum((c for d, p, c in scheduled), D(0))
        # Interest income on excess assets is removed before those assets are added.
        # Guided CFO includes it. 69M is Q3 actual, assumed to decay after CP redemption.
        income = (69 if i == 0 else 45)*M*(1-TAX)
        before_wc = (ebit-coupon)*(1-TAX)+stock+da_pp+amort+income
        mechanical_cfo = before_wc-(next_ar-ar)+delta_deferred-delta_comm
        timing = D(0)
        if case == "base" and i == 0 and guided:
            # Conditional collections required by guidance. Never classify this
            # as a filed receivable or carry it past the next seasonal reset.
            timing = _money(house_cfo-mechanical_cfo+sales*(pay_shift*TAX-extra_compute*(1-TAX)))
            next_ar -= timing
        if i == 0:
            next_ar += collection_delay
        if next_ar < 0 or next_ar > sales:
            raise ValueError("Implied collections outside supported bounds")
        collections = billed-(next_ar-ar)
        working = next_ar-ar-delta_deferred+delta_comm
        cfo = before_wc + collections-sales-delta_comm
        ledger = reconcile_cash(
            ebit=ebit, tax_rate=TAX, depreciation=da_pp+amort, capex=capex,
            delta_wc=working, sbc=stock, interest=coupon, cfo=cfo,
            acquisitions=spend, net_borrowing=-principal, nonoperating_cfo=income,
            cfo_source="derived")
        funding = roll_forward(ledger=ledger, opening_cash=cash, reserve=reserve,
                               opening_debt=debt, opening_shares=shares,
                               repayment=principal, due=principal)
        # Conservative intraperiod test. Reserve debt service before new cash arrives.
        if cash+sum(x["amount"] for x in dated) < reserve or funding["status"] != "ready":
            raise ValueError("Unfunded reserve or debt payment in "+str(end))
        if ledger["status"] != "ready":
            raise ValueError("Cash routes disagree in "+str(end))
        cash, debt = funding["closing_cash"], funding["closing_debt"]
        quarters.append(dict(
            q=i+1, end=str(end), revenue=sales, operating_income=ebit, gross_profit=gross,
            sales_marketing=sm, research=rd, administration=opex-sm-rd,
            house_sales=original, house_ebit=_money(row["operating_income"]),
            house_cfo=house_cfo, cfo_delta=cfo-house_cfo, contract=contract,
            cohort=cohort, advance_change=delta_deferred, commission_change=delta_comm,
            receivable_change=next_ar-ar, billings=billed, collections=collections, receivables=next_ar,
            deferred_revenue=next_deferred, commissions=next_comm,
            mechanical_cfo=mechanical_cfo, implied_collection_shift=timing,
            depreciation=da_pp, intangible_amortization=amort, ledger=ledger, funding=funding,
            owner_cash_proxy=cfo-capex-stock, owner_cash=ledger["owner_cash"],
            extension_cash=ledger["fcff"]+temporary_cost, fcff=ledger["fcff"], nopat=ledger["nopat"],
            dated_cash=dated))
        start, ar, deferred, commissions = end, next_ar, next_deferred, next_comm
    options = dict(
        as_of=str(at), anchor=str(ANCHOR), shares=shares, shares_12=shares,
        surplus=_cash_at(quarters, at, opening)-reserve,
        surplus_12=_cash_at(quarters, _add_months(at, 12), opening)-reserve,
        rate=RATE, growth=GROWTH, years=years, hold=hold, mature_margin=margin,
        mature_nopat_margin=(D(ebit_margin)-extra_compute)*(1-TAX),
        post_year3_cash=[_debt_payment(*p) for p in maturities if p[0] > start],
        post_year3_rate=DEBT_RATE)
    result = funded_value(quarters, options, cash, reserve)
    if abs(result["pre_horizon_cash"]+options["surplus"]-options["surplus_12"]) > D(".01"):
        raise ValueError("Roll-forward differs from prior flows")
    return dict(quarters=quarters, options=options, value=result,
                assumptions=dict(mature_ebit=D(ebit_margin)-extra_compute, net_reinvestment=D(reinvest),
                                 renewal=D(renewal), expansion=D(expansion), reserve=reserve,
                                 deal_rate=D(deal_rate), tax=TAX))


def reprice(case, **changes):
    cash = case["quarters"][-1]["funding"]["closing_cash"]
    return funded_value(case["quarters"], case["options"] | changes, cash, case["assumptions"]["reserve"])
