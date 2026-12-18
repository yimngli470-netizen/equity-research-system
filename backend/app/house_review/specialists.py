"""Conditional common equity values at 1 and 3 years. No probabilities or trade authority."""

from math import isclose

from .capital import CASES, positive, require


def residual(payments, terminal, rate, year):
    """End of year, ex-distribution. Negative owner cash denotes required equity."""
    require(
        0 < rate < 1 and 0 <= year < len(payments) and positive(terminal), "Invalid terminal economics."
    )
    return sum(
        cash / (1 + rate) ** (i - year) for i, cash in enumerate(payments, 1) if i > year
    ) + terminal / (1 + rate) ** (len(payments) - year)


def values(payments, terminal, rate):
    result = [residual(payments, terminal, rate, h) for h in (0, 1, 3)]
    require(all(positive(x) for x in result), "No supported positive common value.")
    return {
        "today": round(result[0], 2),
        "year1": round(result[1], 2),
        "year3": round(result[2], 2),
        "discount": rate,
        "cash": payments,
        "terminal": terminal,
    }


def bank(item, t):
    """Unit growth in assets also grows capital requirements. No free capital release."""
    book = item.common_equity
    cap = t["capital"]
    floor = t["minima"]
    require(
        len(cap) == len(floor) == 4
        and len(t["rwa"]) == 2
        and all(positive(x) for x in [*cap, *t["rwa"]])
        and positive(t["slr_exposure"])
        and all(0 < x < 1 for x in floor)
        and 0 < t["slr"] < 1,
        "Capital instruments or floors missing.",
    )
    tests = ["CET1", "Tier 1", "standardized total", "advanced total", "leverage"]

    def buffers(factor):
        rwa = [max(t["rwa"])] * 2 + t["rwa"]
        return [a - b * r * factor for a, b, r in zip(cap, floor, rwa)] + [
            cap[1] - t["slr"] * t["slr_exposure"] * factor
        ]

    space = buffers(1.0)
    require(
        min(space) > 0
        and 0 < t["provision"] < t["quarter_loans"]
        and abs(4 * t["common_earnings"] / book - item.quarterly_roe_annualized) < 0.015,
        "Capital or earnings did not reconcile.",
    )
    # Extra credit losses are incremental to the reported quarterly provision.
    # Stress growth in required capital independently from common earnings.
    output = {}
    for name, (charge, expansion, growth, roe, k) in zip(
        CASES,
        [
            (0.012, 0.065, -0.04, 0.12, 0.115),
            (0.003, 0.045, 0.025, 0.16, 0.10),
            (0.0, 0.035, 0.055, 0.19, 0.09),
        ],
    ):
        retained = 0.0
        payments = []
        path = []
        for year in range(1, 6):
            requirements = buffers((1 + expansion) ** year)
            # Maintain the opening minimum dollar cushion across every test.
            needed = max(0.0, min(space) - min(requirements) - retained)
            income = 4 * t["common_earnings"] * (1 + growth) ** (year - 1) - t[
                "quarter_loans"
            ] * charge * (0.79 if year <= 2 else 0.0)
            retained += needed
            payments.append((income - needed) / item.common_shares)
            path.append(
                {
                    "retained": needed,
                    "profit": income,
                    "binding": tests[requirements.index(min(requirements))],
                    "cushion": min(requirements) + retained,
                }
            )
        equity = (book + retained) / item.common_shares
        require(0 <= item.growth < min(roe, k), "Unfunded perpetual bank growth.")
        terminal = equity * (roe - item.growth) / (k - item.growth)
        output[name] = dict(
            **values(payments, terminal, k),
            path=path,
            extra_loss=charge,
            capital_growth=expansion,
            earnings_growth=growth,
            sustainable_roe=roe,
            driver=f"{charge:.1%} additional loan losses for two years, {expansion:.1%} exposure growth, {roe:.0%} mature ROE",
        )
    return {
        "model": "Bank capital and distributions",
        "scenarios": output,
        "title": f"{tests[space.index(min(space))].capitalize()} is the tightest capital test",
        "detail": f"Opening headroom is ${min(space) / 1e9:.1f}B. The base case keeps this cushion as assets grow. "
        "Common earnings already include reported provisions. Only additional losses reduce modeled income.",
        "limit": "Quarterly earnings are annualized. Loan losses use a rounded average loan balance and 21% tax assumption. "
        "Capital mix, buybacks and regulatory changes could move the payout.",
    }


def property_cases(item, t):
    start = item.calculate()["metrics"]
    cash = (
        item.affo - item.dispositions_net_of_tax - item.compensation_addback
    ) / item.common_shares_and_units
    leverage = t["net_debt"] / t["annual_ebitda"]
    require(
        0 < leverage < 20 and positive(t["quarter_cash_noi"]) and positive(t["prior_noi"]),
        "Invalid operating base.",
    )
    output = {}
    for name, (rent, retention, roll, spread, cap, k) in zip(
        CASES,
        [
            (0.01, 0.22, 0.25, 0.025, 0.065, 0.105),
            (0.04, 0.15, 0.18, 0.0125, 0.0525, 0.09),
            (0.065, 0.10, 0.12, 0.0, 0.045, 0.08),
        ],
    ):
        # AFFO is already net of base interest and maintenance. Charge only
        # refinancing spread on the portion rolled and retain development funding.
        funds = [
            cash * (1 + rent) ** y
            - t["net_debt"] * min(1, y * roll) * spread / item.common_shares_and_units
            for y in range(1, 6)
        ]
        g = 0.025
        payments = [x * (1 - retention) for x in funds]
        require(min(payments) > 0, "Refinancing exhausts recurring AFFO.")
        terminal = funds[-1] * (1 + g) * (1 - g / 0.10) / (k - g)
        # Only same-store NOI is captured. Solve for other assets, never
        # present a partial portfolio as total NAV.
        equity = item.close * item.common_shares_and_units
        property_value = 4 * t["quarter_cash_noi"] * (1 + rent) / cap
        output[name] = dict(
            **values(payments, terminal, k),
            retention=retention,
            growth=rent,
            refinancing_spread=spread,
            roll=roll,
            cap_rate=cap,
            residual_assets=equity + t["net_debt"] - property_value,
            driver=f"{rent:.1%} recurring growth, {retention:.0%} retained, +{spread * 10000:.0f} bp on {roll:.0%} refinanced annually",
        )
    return {
        "model": "Recurring AFFO and development funding",
        "scenarios": output,
        "anchor": start,
        "title": f"Adjusted debt is {leverage:.1f}× annualized EBITDA",
        "detail": f"At a 5.25% cap rate, the reference price requires ${output['base']['residual_assets'] / 1e9:.1f}B "
        "from assets outside the annualized same-store NOI calculation, net of other claims. "
        f"Last same-store cash NOI grew {t['quarter_cash_noi'] / t['prior_noi'] - 1:.1%}.",
        "limit": "This is a partial property check. Validate non-stabilized projects, fees and remaining claims. "
        "Terminal growth of 2.5% requires reinvesting 25% at a 10% incremental return.",
    }


def utility(item, t):
    equity = t["regulated_equity"] / t["shares"]
    earned = item.regulated_eps / equity
    require(
        0.01 < earned < 0.25
        and positive(t["corporate_debt"])
        and isclose(item.regulated_eps + item.other_eps, item.adjusted_eps, abs_tol=0.005),
        "Regulated equity mismatch.",
    )
    output = {}
    for name, (roe, rg, pg, retained, refi, k) in zip(
        CASES,
        [
            (earned - 0.012, 0.055, 0.01, 0.45, 0.02, 0.105),
            (earned, item.regulatory_growth, 0.06, 0.35, 0.01, 0.09),
            (item.allowed_roe, 0.08, 0.10, 0.25, 0.0, 0.08),
        ],
    ):
        book = equity
        payments = []
        g = 0.025
        for y in range(1, 6):
            # Corporate costs are in other EPS. Charge incremental interest
            # only. Fund each dollar of regulated equity growth once.
            regulated = book * (roe - rg)
            book *= 1 + rg
            other = (
                item.other_eps * (1 + pg) ** y - t["corporate_debt"] * y / 5 * refi * 0.79 / t["shares"]
            )
            payments.append(regulated + other * (1 - retained))
        require(min(roe, k) > g and other > 0, "Terminal regulated or project earnings unsupported.")
        terminal = (book * (roe - g) + other * (1 + g) * (1 - g / 0.10)) / (k - g)
        output[name] = dict(
            **values(payments, terminal, k),
            achieved_roe=roe,
            equity_growth=rg,
            project_growth=pg,
            retention=retained,
            refinancing_spread=refi,
            driver=f"{roe:.2%} regulated ROE, {rg:.1%} equity growth, {pg:.0%} other EPS growth, +{refi * 10000:.0f} bp refinancing",
        )
    gap = t["investments"] - t["other_cfo"]
    return {
        "model": "Regulated equity and other operations",
        "scenarios": output,
        "title": f"Implied regulated return {earned:.2%} vs {item.allowed_roe:.2%} allowed",
        "detail": f"Regulated book uses ${equity:.2f} per group share. Nine-month project investment exceeded segment operating "
        f"cash by ${gap / 1e9:.2f}B before asset sales or new financing. The base case reinvests 35% of other earnings.",
        "limit": "Segment common equity proxies rate base equity. Uses nine-month diluted shares, stand-alone operations, "
        "21% tax on refinancing and 2.5% stable growth. The pending combination and future equity issuance remain unresolved.",
    }


MODELS = {"bank": bank, "property": property_cases, "utility": utility}
