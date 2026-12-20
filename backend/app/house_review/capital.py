"""Capital needs and share-count sensitivities, using only identified disclosures.

Dollar quantities except the two disclosed commitment schedules, in millions.
A funding sensitivity never supplies missing compensation or opens an order.
"""

from datetime import date
from math import isclose, isfinite

from app.forecast.model import _add_months

CASES = ("bear", "base", "bull")


def require(test, reason):
    if not test:
        raise ValueError(reason)


def positive(value):
    return type(value) in (float, int) and isfinite(value) and value > 0


def quarters(case, first):
    rows = case["quarters"]
    require(len(rows) == 12 and rows[0]["end_approx"] == first, "Forecast quarter mismatch.")
    last = None
    for row in rows:
        day = date.fromisoformat(row["end_approx"])
        require(
            positive(row["revenue"])
            and positive(row["shares"])
            and (not last or 75 <= (day - last).days <= 100),
            "Invalid quarterly path.",
        )
        last = day
    return rows


def payment_schedule(terms):
    start, due, end = (date.fromisoformat(terms[k]) for k in ("issued", "first_coupon", "matures"))
    require(
        start < due <= end
        and end.year - start.year <= 30
        and 0 <= terms["coupon"] < 1
        and positive(terms["face"]),
        "Invalid convertible dates or amounts.",
    )
    payments = []
    while due <= end:
        days = (
            (due.year - start.year) * 360
            + (due.month - start.month) * 30
            + min(due.day, 30)
            - min(start.day, 30)
        )
        payments.append((due, terms["coupon"] * terms["face"] * days / 360))
        start, due = due, _add_months(due, 6)
    require(start == end, "Maturity must match a scheduled payment.")
    return payments


def conversion(terms, price):
    # Cash up to face. Model net shares above the strike, with and without a
    # perfectly performing capped call. Neither assumption predicts settlement.
    units = terms["face"] / 1000 * terms["conversion"]
    require(positive(price) and units > 0 and terms["cap"] > terms["face"] / units, "Conversion terms.")
    excess = max(0.0, units * price - terms["face"])
    covered = max(0.0, units * min(price, terms["cap"]) - terms["face"])
    return {
        "price": price,
        "unhedged_shares": excess / price,
        "hedged_shares": (excess - covered) / price,
    }


def liquidity_path(check, terms, rows, flows, *, securities, access, interest, service, planned_draw=None):
    """Reflect quarterly funding availability. A modeled deficit remains a visible gap.

    Existing interest/operating leases belong in CFO. The high burden test adds
    a specified fraction of combined disclosed payments as an incremental stress.
    It is not an estimate of principal or a second interest forecast.
    """
    coupons = payment_schedule(terms)
    issued, due = (date.fromisoformat(terms[k]) for k in ("issued", "matures"))
    start, end = (date.fromisoformat(terms[k]) for k in ("first_draw", "last_draw"))
    require(
        check.period < issued <= terms_day(terms)
        and start <= end
        and positive(terms["facility"])
        and positive(terms["opening_cash"])
        and check.securities >= 0
        and isclose(check.cash_budget, terms["opening_cash"] * 0.1)
        and check.net_proceeds <= terms["face"]
        and check.net_proceeds > check.proceeds_cost
        and all(0 <= x <= 1 for x in (securities, access, interest, service))
        and len(rows) == len(flows) == 12,
        "Funding terms do not match the dated cash budget.",
    )
    cash = check.cash_budget + check.securities * securities
    note = check.net_proceeds - check.proceeds_cost
    principal = drawn = peak = cost = 0.0
    calendar = []
    last = check.period
    for i, (row, (operating, capex)) in enumerate(zip(rows, flows)):
        day = date.fromisoformat(row["end_approx"])
        require(
            75 <= (day - last).days <= 100
            and day.year == last.year + (day.month < last.month)
            and 0 <= operating <= row["revenue"]
            and 0 <= capex <= row["revenue"],
            "Invalid cash path.",
        )
        year = day.year - check.period.year
        require(
            0 <= year < len(terms["debt"])
            and len(terms["debt"]) == len(terms["leases"])
            and min(terms["debt"][year], terms["leases"][year]) >= 0,
            "Commitment schedule missing.",
        )
        additional = service * 1e6 * (terms["debt"][year] + terms["leases"][year]) / (4 if year else 1)
        proceeds = note if last < issued <= day else 0.0
        principal += terms["face"] if proceeds else 0.0
        redeem = principal if last < due <= day else 0.0
        principal -= redeem
        coupon = sum(amount for pay, amount in coupons if last < pay <= day)
        # Facility draws occur at quarter end and accruing interest starts next period.
        charge = drawn * interest * (day - last).days / 365
        available = cash + proceeds + operating - capex - additional - coupon - charge - redeem
        # An optional dated capex draw can preserve internal liquidity for future
        # obligations. The original diagnostic still draws only against current deficits.
        requested = (planned_draw or {}).get(str(day), 0.)
        draw = (
            min(max(requested, -available, 0.0), terms["facility"] * access - drawn, capex)
            if start <= day <= end
            else 0.0
        )
        require(draw >= 0 and day < _add_months(start, 60), "Facility repayment outside modeled window.")
        drawn += draw
        cash = available + draw
        peak = max(peak, -cash)
        cost += coupon + charge
        calendar.append(
            {
                "day": str(day),
                "operating": operating,
                "capex": capex,
                "other_service": additional,
                "note_cash": proceeds,
                "note_coupon": coupon,
                "redeem": redeem,
                "draw": draw,
                "interest": charge,
                "draw_due": str(_add_months(day, 60)) if draw else None,
                "remaining": cash,
            }
        )
        last = day
    return {
        "gap": peak,
        "shortfall_day": next((q["day"] for q in calendar if q["remaining"] < -0.01), None),
        "ending": cash,
        "outstanding": drawn + principal,
        "drawn": drawn,
        "servicing": cost,
        "quarters": calendar,
    }


def terms_day(terms):
    return date.fromisoformat(terms["observed"])


def liquidity(check, terms, forecast):
    require(terms["project"] == str(check.forecast_day), "Forecast and funding vintages differ.")
    policies = {
        "no_draw": {"securities": 0.8, "access": 0.0, "interest": 0.06, "service": 0.0},
        "partial": {"securities": 0.8, "access": 0.5, "interest": 0.06, "service": 0.0},
        "full": {"securities": 0.8, "access": 1.0, "interest": 0.06, "service": 0.0},
        "stress": {"securities": 0.8, "access": 0.5, "interest": 0.08, "service": 0.5},
    }
    cases = {}
    for name in CASES:
        rows = quarters(forecast["projections"][name], terms["fiscal_first"])
        values = forecast["scenarios"][name]["valuation_inputs"]
        flows = [
            (
                q["revenue"] * values["operating_cash_margin"][i // 4],
                q["revenue"] * values["capex_margin"][i // 4],
            )
            for i, q in enumerate(rows)
        ]
        if name == "base":
            require(
                all(
                    isclose(a - b, expected, rel_tol=1e-10, abs_tol=0.01)
                    for (a, b), expected in zip(flows, check.cashflows)
                ),
                "Forecast cash flow changed.",
            )
        cases[name] = {k: liquidity_path(check, terms, rows, flows, **v) for k, v in policies.items()}
    base = cases["base"]
    funding = base["partial"]
    return {
        "model": "Financing and conversion",
        "policies": policies,
        "funding": cases,
        "title": f"Base funding gap ranges from ${base['full']['gap'] / 1e9:.2f}B to ${base['no_draw']['gap'] / 1e9:.2f}B",
        "detail": f"At 50% facility access and 6% interest, draws reach ${funding['drawn'] / 1e9:.2f}B. "
        f"New debt still outstanding after three years totals ${funding['outstanding'] / 1e9:.2f}B. "
        "All paths use 80% of securities. Existing debt rolls over in the first three paths. "
        "The stress adds half of disclosed combined debt and financing payments and raises new interest to 8%.",
        "limit": "Actual eligible purchases, prior interest in operating cash, refinancing and competing commitments remain uncertain. "
        "The convertible requires cash principal at maturity. The capped call can offset only part of conversion exposure above its cap.",
        "maturity": terms["matures"],
        "principal": terms["face"],
        "cap": terms["cap"],
        "conversion": [
            conversion(terms, price) for price in (check.close, terms["cap"], 1.25 * terms["cap"])
        ],
    }


def dilution(check, terms, forecast, financials):
    """Reconcile gross activity. Offset net employee releases before buying down shares."""
    require(
        len(terms["shares"]) == len(terms["gross"]) == len(terms["buybacks"]) == 4
        and terms["shares"][-2:] == [check.treasury_start, check.treasury_end]
        and terms["gross"][-1] == check.purchases,
        "Treasury control totals differ.",
    )
    prev = terms["start"]
    bridge = []
    for qty, bought, programme in zip(terms["shares"], terms["gross"], terms["buybacks"]):
        releases = prev + bought - qty
        require(
            0 < qty < check.issued_end and 0 <= programme <= bought and releases >= bought - programme,
            "Share bridge needs an issuance or additional reconciliation.",
        )
        bridge.append(
            {
                "opening": prev,
                "ending": qty,
                "gross": bought,
                "withheld": bought - programme,
                "releases": releases,
                "net_employee": releases - (bought - programme),
            }
        )
        prev = qty
    require(
        len(financials) == 4
        and all(positive(q["net_income"]) and isfinite(q["free_cash_flow"]) for q in financials),
        "Need four filed cash-flow and profit observations.",
    )
    ratio = sum(q["free_cash_flow"] for q in financials) / sum(q["net_income"] for q in financials)
    require(0 < ratio < 3 and positive(terms["dividend"]), "Invalid conversion or dividend.")
    annual = sum(r["net_employee"] for r in bridge)
    start = check.issued_end - check.treasury_end
    diluted = financials[0]["shares_outstanding"]
    require(positive(diluted), "Missing starting diluted shares.")
    plans = {}
    for name in CASES:
        rows = quarters(forecast["projections"][name], terms["fiscal_first"])
        outstanding = start
        path = []
        for i, row in enumerate(rows):
            issued = bridge[i % 4]["net_employee"]
            net = row["net_income"]
            cash = net * ratio
            dividend = outstanding * terms["dividend"]
            equivalent = start * row["shares"] / diluted
            requested = max(0.0, outstanding + issued - equivalent)
            funded = min(requested, max(cash - dividend, 0.0) / check.close)
            # Apply growth in diluted shares to the opening outstanding count.
            # Keep new issuance beyond historical releases if the path requires it.
            outstanding = max(equivalent, outstanding + issued - funded)
            path.append(
                {
                    "day": row["end_approx"],
                    "shares": outstanding,
                    "buyback_spend": funded * check.close,
                    "net_releases": issued,
                    "dividend_gap": max(0.0, dividend - cash),
                    "dividends": dividend,
                    "retained": cash - dividend - funded * check.close,
                    "requested": requested,
                }
            )
        plans[name] = path
    base = plans["base"]
    return {
        "model": "Treasury shares and cash coverage",
        "bridge": bridge,
        "dilution": plans,
        "annual_releases": annual,
        "net_offset_cost": annual * check.close,
        "conversion_ratio": ratio,
        "title": f"Offsetting {annual / 1e6:.2f}M net releases would cost ${annual * check.close / 1e9:.2f}B at the reference price",
        "detail": f"At {ratio:.0%} trailing cash conversion and a ${terms['dividend']:.2f} quarterly dividend, "
        f"{sum(q['dividend_gap'] > 0 for q in base)} of 12 base quarters need a dividend funding bridge. "
        "The simulation repeats the last four quarters of net releases and funds repurchases only after dividends.",
        "limit": "Outstanding shares differ from weighted diluted shares. Historical releases are a proxy for future dilution. "
        "They cannot establish stock compensation expense or the cost of cash awards.",
    }
