"""Independent December 2026 NOW underwriting. No quotes, forecasts or analyst inputs."""
from datetime import date
from decimal import Decimal as D

from app.forecast.model import _add_months
from ..funding import roll_forward
from ..ledger import reconcile_cash
from .now_facts import ANCHOR, AMORTIZATION, M, RELEASE, filings, historical, payments

AS_OF = date(2026, 12, 21)
TAX, DEBT_RATE, RESERVE = D(".24"), D(".05"), 1500*M
# Q1-Q3 reported, Q4 guidance. Total sales, GAAP operating margin and
# operating cash are independent consequences or checks, never cash plugs.
GUIDE = dict(subscription_low=4245*M, subscription_high=4255*M, crpo_growth=D(".185"),
             fy_subscription_low=15780*M, fy_subscription_high=15790*M,
             operating=D(".12"), stock=D(".14"), fy_cfo=D(".37"), fy_capex=D(".03"))
# Q3 GAAP gross profit to normalized delivery contribution. USD millions.
Q3 = dict(subscription=3988, services=118, subscription_gp=2934, service_gp=-39,
          stock=633, cost_stock=109, amortization=198, cost_amortization=152,
          severance=87, cost_severance=19, deal_expense=35, opex=2510,
          crpo=13650, prior_december_crpo=12850, rpo=29700, renewal=D(".98"), equipment_depreciation=162)
# All paths use the same Q4 guide. Each subsequent column is a fiscal year.
# Renewal is an ACV proxy. The other four demand rates are incremental
# recognized revenue equivalents, not management-reported retention or bookings.
PATHS = {
    #                            2027-29 downside       central            upside
    "renewal":             ("96 95 94",          "98 98 98",         "99 99 99"),
    "core_expansion":      ("7 6 5",             "10 9 8",           "11 10 9"),
    "ai_expansion":        ("1 1 1",             "2 2.5 3",          "3 4 5"),
    "new_business":        ("5 4 3.5",           "7 6 5",            "8 7 6"),
    "services_growth":     ("5 4 3",             "10 9 8",           "13 12 11"),
    "subscription_margin": ("79 78 77",          "80 80.5 81",       "81 82 83"),
    "services_margin":     ("-22 -20 -18",      "-16 -12 -8",       "-12 -8 -4"),
    "operating_expenses":  ("46 46 45",          "44.5 44 43.5",     "44 43 42"),
    "stock_pay":           ("15.5 15.5 15",      "14.5 13.5 12.5",   "13 11 9.5"),
    "integration":         ("1.5 1 1",           "1 0.75 0.5",       "0.75 0.5 0.25"),
    "capex":               ("5 5 5",             "4 4 4",            "3.5 3.5 3.5"),
    "advance_elasticity":  ("65 65 65",          "85 85 85",         "100 100 100"),
    "purchases":           ("2.5 2.5 2.5",       "1.5 1.5 1.5",      "1 1 1"),
}
CASES = ("bear", "base", "bull")
# Sales paid per dollar of new ARR, finite-lived allocation and useful life.
ARR_MULTIPLE, ALLOCATION, LIFE = D(7), D(".60"), 6
# Q3 equipment depreciation was 3.95% of sales. Finite acquired assets are separate.
DEPRECIATION = D(".04")


def policy(case):
    i = CASES.index(case)
    return {k: [D(v)/100 for v in paths[i].split()] for k, paths in PATHS.items()}


def evidence():
    rows = filings(AS_OF)
    h = historical(rows)
    q = Q3
    gp = q["subscription_gp"] + q["service_gp"]
    adjusted_gp = gp + q["cost_stock"] + q["cost_amortization"] + q["cost_severance"]
    adjusted_oi = gp - q["opex"] + q["stock"] + q["amortization"] + q["severance"] + q["deal_expense"]
    if (gp != D(rows[-1]["q_gross"]) or gp-q["opex"] != D(rows[-1]["q_oi"])
            or adjusted_oi != 1338 or adjusted_gp != 3175):
        raise ValueError("Recheck Q3 GAAP to adjusted earnings")
    h.update(guide=GUIDE.copy(), guide_source=RELEASE, q3_millions=q.copy(),
             normalized_opex_ratio=D(adjusted_gp-adjusted_oi)/D(rows[-1]["q_sales"]),
             prior_subscriptions=[v*M for v in (3466, 3671, 3877, 3988)],
             prior_sales=[D(r["q_sales"])*M for r in rows[-4:]],
             ytd={k: sum(D(r["q_"+k])*M for r in rows[-3:]) for k in ("sales", "oi", "cfo", "capex")})
    if h["debt_face"]-h["unamortized_discounts"] != h["trailing"]["debt"]:
        raise ValueError("Debt face and book balances differ")
    return h


def money(value):
    return value.quantize(D(".01"))


def _demand(prior, p, purchased):
    # Compare like quarters. A cohort bought after the filing contributes from
    # the next quarter. Once in the YoY base it renews with the rest of the book.
    opening = prior["subscription"]
    retained = money(opening*p["renewal"])
    core = money(retained*p["core_expansion"])
    ai = money(retained*p["ai_expansion"])
    wins = money(opening*p["new_business"])
    acquired = money(purchased/ARR_MULTIPLE/4)
    return dict(subscription=retained+core+ai+wins+acquired,
                services=money(prior["services"]*(1+p["services_growth"])),
                opening=opening, lost=opening-retained, retained=retained,
                core=core, ai=ai, new=wins, acquired=acquired)


def _operating(contract, p, amort, ytd):
    sales = contract["subscription"]+contract["services"]
    if not p:
        # Q4 FY26 operating guide includes awards and acquired amortization.
        capex = money((ytd["sales"]+sales)*GUIDE["fy_capex"])-ytd["capex"]
        return dict(revenue=sales, operating_income=money(sales*GUIDE["operating"]),
                    stock=money(sales*GUIDE["stock"]), capex=capex, purchases=D(0))
    gp = money(contract["subscription"]*p["subscription_margin"]
               + contract["services"]*p["services_margin"])
    expenses = money(sales*p["operating_expenses"])
    stock = money(sales*p["stock_pay"])
    integration = money(sales*p["integration"])
    return dict(revenue=sales, normalized_gross=gp, normalized_opex=expenses,
                integration=integration, stock=stock, capex=money(sales*p["capex"]),
                purchases=money(sales*p["purchases"]),
                operating_income=gp-expenses-stock-integration-amort)


def project(history, path, *, accelerate=D(0)):
    """Cash and funded shares from Q4 2026 through Q4 2029 inclusive."""
    if set(path) != set(PATHS) or any(len(v) != 3 for v in path.values()):
        raise ValueError("Need three fiscal years for every driver")
    for key, values in path.items():
        if any(not x.is_finite() or x > 1 or x < (-1 if key == "services_margin" else 0)
               for x in values):
            raise ValueError("Out-of-range driver "+key)
    opening = history["trailing"]
    cash, debt = opening["liquid"], history["debt_face"]
    prior = [dict(subscription=s, services=r-s)
             for s, r in zip(history["prior_subscriptions"], history["prior_sales"], strict=True)]
    ar, advances, commissions = history["seasonal_balances"][-1]
    payments_due = payments()
    quarters, start = [], ANCHOR
    for i in range(13):
        end = _add_months(date(2026, 12, 31), 3*i)
        y = end.year-2026
        p = {k: v[y-1] for k, v in path.items()} if i else {}
        if not i:
            contract = dict(subscription=(GUIDE["subscription_low"]+GUIDE["subscription_high"])/2,
                            services=Q3["services"]*M)
        else:
            purchased = sum(q["purchases"] for q in quarters[-4:])
            contract = _demand(prior[i], p, purchased)
        prior.append(contract)
        acquired_amort = money(sum((q["purchases"] for q in quarters), D(0))*ALLOCATION/(4*LIFE))
        amort = AMORTIZATION[y]*M/(4 if i else 1)+acquired_amort
        result = _operating(contract, p, amort, history["ytd"])
        sales, stock = result["revenue"], result["stock"]
        if i >= 4:
            yoy = quarters[i-4]
            last_sales = yoy["revenue"]
            ar0, def0, comm0 = (yoy[k] for k in ("receivables", "deferred", "commissions"))
        else:
            last_sales = history["prior_sales"][i]
            ar0, def0, comm0 = history["seasonal_balances"][i]
        scale = sales/last_sales
        # Hold same-quarter receivable and commission intensity. Customer
        # advances follow the seasonal balance, with separately testable growth.
        ar1, comm1 = money(ar0*scale), money(comm0*scale)
        def1 = money(def0*(1+(scale-1)*p.get("advance_elasticity", D(1))))
        # Optional collection timing stress reverses in Q1. Do not perpetuate
        # the one-off December balance into subsequent December sales ratios.
        if i == 0:
            ar1 -= accelerate
        elif i == 4:
            ar1 = money((ar0+accelerate)*scale)
        billings = sales+def1-advances
        collections = billings-ar1+ar
        wc = ar1-ar-(def1-advances)+comm1-commissions
        depreciation = money(sales*DEPRECIATION)
        service = [(d, a, c) for d, a, c in payments_due if start < d <= end]
        principal = sum((a for _, a, c in service), D(0))
        coupon = sum((c for _, a, c in service), D(0))
        # No yield credited to surplus. The CFO proxy contains after-tax coupons.
        cfo = ((result["operating_income"]-coupon)*(1-TAX) + stock + depreciation
               + amort + collections-sales-(comm1-commissions))
        ledger = reconcile_cash(
            ebit=result["operating_income"], tax_rate=TAX, depreciation=depreciation+amort,
            capex=result["capex"], delta_wc=wc, sbc=stock, cfo=cfo, interest=coupon,
            net_borrowing=-principal, acquisitions=result["purchases"], cfo_source="derived")
        funded = roll_forward(ledger=ledger, opening_cash=cash, opening_debt=debt,
                              opening_shares=opening["shares"], reserve=RESERVE,
                              repayment=principal, due=principal)
        if (cash-principal-coupon*(1-TAX) < RESERVE or funded["status"] != "ready"
                or ledger["residual"] or min(ar1, def1, comm1, collections, billings) < 0):
            raise ValueError(f"Check funding, cash reconciliation or collections at {end}")
        quarters.append(dict(q=i+1, end=str(end), drivers=p, contract=contract, **result,
                             depreciation=depreciation, amortization=amort, new_amortization=acquired_amort,
                             receivables=ar1, deferred=def1, commissions=comm1, billings=billings,
                             collections=collections, wc=wc, cfo=cfo, proxy=cfo-result["capex"]-stock,
                             pre_deal=ledger["fcff"]+result["purchases"], fcff=ledger["fcff"],
                             owner_cash=ledger["owner_cash"], ledger=ledger, funding=funded))
        cash, debt = funded["closing_cash"], funded["closing_debt"]
        ar, advances, commissions, start = ar1, def1, comm1, end
    return quarters


def summarize(quarters, h):
    """Calendar-year comparables and a guidance check independent of the valuation."""
    stub = quarters[0]
    sales = h["ytd"]["sales"]+stub["revenue"]
    cfo = h["ytd"]["cfo"]+stub["cfo"]
    sub = sum(h["prior_subscriptions"][1:])+stub["contract"]["subscription"]
    if not GUIDE["fy_subscription_low"] <= sub <= GUIDE["fy_subscription_high"]:
        raise ValueError("Q4 and annual subscription guidance disagree")
    check = dict(sales=sales, subscription=sub, cfo=cfo, cfo_margin=cfo/sales,
                 cfo_gap=sales*GUIDE["fy_cfo"]-cfo, operating_income=h["ytd"]["oi"]+stub["operating_income"],
                 crpo_coverage=Q3["crpo"]*M/sum(q["revenue"] for q in quarters[:4]),
                 prior_coverage=Q3["prior_december_crpo"]*M/sales,
                 guided_crpo=Q3["prior_december_crpo"]*M*(1+GUIDE["crpo_growth"]))
    years = []
    for i in (1, 5, 9):
        subset = quarters[i:i+4]
        row = {k: sum(q[k] for q in subset) for k in (
            "revenue", "operating_income", "normalized_gross", "normalized_opex", "stock", "integration",
            "depreciation", "amortization", "capex", "wc", "cfo", "purchases", "pre_deal", "proxy", "fcff")}
        contract = {k: sum(q["contract"][k] for q in subset) for k in subset[0]["contract"]}
        rev = row["revenue"]
        row.update(year=int(subset[-1]["end"][:4]), contract=contract,
                   growth=rev/sales-1, subscription_growth=contract["subscription"]/sub-1,
                   margin=row["operating_income"]/rev, pre_margin=row["pre_deal"]/rev,
                   cash_margin=row["fcff"]/rev, proxy_margin=row["proxy"]/rev)
        years.append(row)
        sales, sub = rev, contract["subscription"]
    check["forward_coverage"] = check["guided_crpo"]/years[0]["revenue"]
    return check, years
