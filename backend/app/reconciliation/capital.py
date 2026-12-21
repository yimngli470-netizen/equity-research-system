"""Rebuild the cash, principal and share balances from the saved dated ledger."""
from math import isclose

from app.forecast.model import _add_months
from app.house_review.capital import conversion, payment_schedule, require
from app.valuation_model.cash_budget import allocate
from .audit import CASES, iso


def earnings_check(audit, method):
    ref = method.get("earnings_reference")
    if not ref:
        return
    try:
        if ref != method["scenario_packet"]["earnings_reference"] or ref["due"] != method["target_date"]:
            raise ValueError("reference or date changed")
        audit.compare("pe_basis", "Trailing multiple", ref["pe"], method["comparable_anchor"]["multiple"], 1e-8)
        for name in CASES:
            case = ref["cases"][name]
            require(min(case["shares"], case["income"], ref["pe"]) > 0, "Invalid earnings reference.")
            eps = case["income"]/case["shares"]
            audit.compare("pe_basis", name+" diluted EPS", case["eps"], eps, .00001)
            audit.compare("pe_basis", name+" P/E comparison", case["price"], round(eps*ref["pe"], 2), .005)
    except (ArithmeticError, KeyError, TypeError, ValueError) as exc:
        audit.add("block", "pe_basis", f"Cannot verify standalone P/E ({exc}).")


def reconciled_rows(audit, case, at, *, name=None):
    budget, terms = case.get("cash_budget"), case["valuation_inputs"]
    rows = case["funded_quarters"]
    if not budget:
        return [dict(operating_cash_margin=terms["operating_cash_margin"][i//4],
                     capex_margin=terms["capex_margin"][i//4]) for i in range(len(rows))]
    for key, guide in budget["guidance"].items():
        n = guide["quarters"]
        filed = budget["history"][:4-n]
        require(0 < n < 4 and len(filed) == 4-n and iso(guide["date"]) <= at
                and all(x["year"] == guide["year"] and iso(x["filed"]) <= at for x in filed),
                "Missing or future YTD cash inputs.")
        actual = sum(x[key] for x in filed)
        audit.compare("cash_bridge", key+" YTD", guide["ytd"], actual, .01)
        annual = actual + sum(q[key]*q["revenue"] for q in rows[:n])
        audit.compare("cash_bridge", key+" annual", annual, max(actual,(guide["low"]+guide["high"])/2), .01)
    if name == "base" and "now_base" in budget:
        for key, pct in (("operating_cash_margin", .37), ("capex_margin", .03)):
            ytd = budget["history"][:3]
            audit.compare("cash_bridge", key+" annual", sum(q[key] for q in ytd)+rows[0]["revenue"]*rows[0][key],
                          pct*(sum(q["revenue"] for q in ytd)+rows[0]["revenue"]), .01)
            audit.compare("cash_bridge", key+" budget", sum(q["revenue"]*q[key] for q in rows[:4]),
                          terms[key][0]*sum(q["revenue"] for q in rows[:4]), .01)
    return allocate(rows, terms, budget, name=name)


def financing_check(audit, case, at):
    dcf = case["dcf"]
    fin = dcf["financing"]
    plan = fin["inputs"]
    terms, policy = plan["terms"], plan["policy"]
    from app.valuation_model.financing import POLICY
    require(policy == POLICY and iso(plan["period"]) < iso(terms["issued"]) <= iso(terms["observed"])
            <= at <= iso(terms["review_by"]), "Invalid financing policy or dates.")
    rate, maturity = policy["interest"], iso(terms["matures"])
    coupons = dict(payment_schedule(terms))
    starting = .1*terms["opening_cash"] + policy["securities"]*plan["securities"]
    audit.compare("liquidity", "Opening pool", fin["opening_pool"], starting, .01)
    prior = iso(plan["period"])
    balance = starting
    drawn = service = principal_paid = 0.
    loans = {}
    explicit = fin["explicit"]
    flows = dcf["cash_flows"]
    require(len(explicit["quarters"]) == len(case["funded_quarters"]) == 12, "Incomplete financing.")
    for q, entry, flow in zip(case["funded_quarters"], explicit["quarters"], flows):
        day = iso(entry["day"])
        require(q["end_approx"] == entry["day"] == flow["end"] and prior < day < maturity,
                "Wrong cash flow date.")
        operating = q["operating_cash_margin"] * q["revenue"]
        capex = q["capex_margin"] * q["revenue"]
        audit.compare("cash_plan", "Operating cash", entry["operating"], operating, .01)
        audit.compare("cash_plan", "Equipment", entry["capex"], capex, .01)
        net = plan["net_proceeds"]-plan["proceeds_cost"] if prior < iso(terms["issued"]) <= day else 0.
        cost = drawn * rate*(day-prior).days/365
        coupon = sum(amt for d,amt in coupons.items() if prior < d <= day)
        audit.compare("liquidity", "Net issuance", entry["note_cash"], net, .01)
        audit.compare("liquidity", "Loan interest", entry["interest"], cost, .01)
        audit.compare("liquidity", "Note coupon", entry["note_coupon"], coupon, .01)
        draw = entry["draw"]
        if draw:
            due = _add_months(day, 60)
            require(0 < draw <= capex and terms["first_draw"] <= str(day) <= terms["last_draw"]
                    and entry["draw_due"] == str(due), "Ineligible equipment financing.")
            loans[due] = draw
        drawn += draw
        service += cost+coupon
        balance += operating-capex+net+draw-cost-coupon
        require(balance >= -.01 and drawn <= terms["facility"]*policy["access"]+.01
                and flow["repurchase_cash"] == 0, "Unfunded payment or buyback.")
        audit.compare("liquidity", "Cash remaining", entry["remaining"], balance, .01)
        prior = day
    audit.compare("liquidity", "Borrowings", explicit["drawn"], drawn, .01)
    audit.compare("liquidity", "Closing cash", explicit["ending"], balance, .01)
    shares = flows[11]["shares"]
    delta = conversion(terms, dcf["repurchase_reference_price"])["hedged_shares"]
    events = {d for d in coupons if d > prior} | set(loans)
    payments = iter(fin["payments"])
    liability = drawn + terms["face"]
    for i, row in enumerate(flows[12:]):
        begin, end = iso(row["start"]), iso(row["end"])
        cash = dcf["ni_years"][3+i]*row["cash_conversion"]
        audit.compare("debt", "Pre-service cash", row["before_service"], cash, .01)
        for day in sorted({d for d in events if begin < d <= end} | {end}):
            part = cash*(day-prior).days/(end-begin).days
            interest = sum(amt for d,amt in loans.items() if day <= d)*rate*(day-prior).days/365
            principal = loans.get(day, 0.) + (terms["face"] if day == maturity else 0.)
            coupon = coupons.get(day, 0.)
            balance += part-coupon-interest-principal
            liability -= principal
            principal_paid += principal
            service += coupon+interest
            if day == maturity:
                shares += delta
            entry = next(payments, None)
            require(entry and entry["day"] == str(day) and balance >= -.01, "Missing or unfunded debt service.")
            for key, expected in (("principal", principal), ("coupon", coupon), ("interest", interest),
                                  ("remaining", balance), ("operating", part)):
                audit.compare("debt", key, entry[key], expected, .01)
            prior = day
        available = max(0., balance-starting-max(0., liability))
        balance -= available
        audit.compare("debt", "Distribution", row["value"], available, .01)
        audit.compare("debt", "Conversion shares", row["shares"], shares, .01)
    require(next(payments, None) is None and abs(liability) <= .01 and abs(balance-starting) <= .01
            and isclose(flows[-1]["value"], flows[-1]["before_service"], abs_tol=.01),
            "Debt, reserves or final run-rate do not reconcile.")
    audit.compare("debt", "Principal paid", fin["principal_paid"], principal_paid, .01)
    audit.compare("debt", "Interest and coupons", fin["interest_and_coupons"], service, .01)
    audit.compare("debt", "Restored pool", fin["ending_pool"], balance, .01)
    audit.compare("debt", "Outstanding debt", fin["debt_remaining"], 0., .01)
