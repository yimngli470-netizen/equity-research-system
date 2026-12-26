"""Applied Materials' dated equipment-cycle cash budget. No share price or target inputs."""
from datetime import date
from math import isclose

from app.fiscal_periods import consecutive
from .economics import number

POLICY = "amat-equipment-cash-fy26-v1"
PERIOD = "2026-10-25"
FILED = "2026-12-11"
SOURCE = "https://www.sec.gov/Archives/edgar/data/6951/000162828026078645/amat-20261025.htm"
# 10-K consolidated financial statements, newest first. All amounts in USD millions.
COLUMNS = ("revenue", "net_income", "operating_cash_flow", "free_cash_flow", "stock_based_comp")
ANNUAL = ((34446, 10088, 8868, 8868-2672, 719),
          (28368, 6998, 7958, 7958-2260, 668),
          (27176, 7177, 8677, 8677-1190, 577))
DEPRECIATION = (571, 435, 392)
# The balance-sheet level and cash-flow movement are different concepts. Changes on
# the cash-flow statement exclude acquisitions. Both exclude tax and other balances.
OPERATING_BALANCES = dict(receivables=8998, inventories=6889, payables_accruals=-6696,
                          contract_liabilities=-3585)
CASH_EFFECT = dict(receivables=-3793, inventories=-933, payables_accruals=1174,
                   contract_liabilities=997)


def applies(ticker, profile, period):
    return ticker == "AMAT" and profile == "equipment" and str(period) == PERIOD


def guidance():
    return (f" Applied Materials FY2026 10-K filed {FILED} ({SOURCE}). "
            "Receivables and inventories used $3,793M and $933M. Payables/accruals and contract "
            "liabilities supplied $1,174M and $997M. Capex was $2,672M. Avoid repeating the $272M "
            "net investment gain or temporary tax effects. Keep SBC and depreciation in costs. "
            "Explain the margin at a normal point in the cycle. Python charges incremental working "
            "capital on growth and explicit capex. Do not supply cash margins.")


def _history(rows, price_day, at):
    block = rows[:24]
    if (len(block) != 24 or str(block[0].period_end_date) != PERIOD
            or str(block[0].filed_date) != FILED or not consecutive(block)
            or not price_day <= at or (at - date.fromisoformat(PERIOD)).days > 150):
        raise ValueError("AMAT requires a current FY2026 filing and six consecutive years of cash flows.")
    for i, row in enumerate(block):
        if (row.source != "edgar" or row.ticker != "AMAT" or not row.filed_date
                or not row.period_end_date <= row.filed_date <= price_day
                or row.period != f"Q{4-i%4} FY{2026-i//4}"
                or any(number(getattr(row, key, None)) is None for key in COLUMNS)
                or row.revenue <= 0 or row.operating_cash_flow < row.free_cash_flow):
            raise ValueError("AMAT cash history requires sequential filed quarters and nonnegative capex.")
    for i, annual in enumerate(ANNUAL):
        year = block[4*i:4*(i+1)]
        for key, value in zip(COLUMNS, annual):
            if sum(getattr(row, key) for row in year) != value * 1e6:
                raise ValueError(f"AMAT FY{2026-i} {key} differs from the FY2026 10-K.")

    def total(key, count=24):
        return sum(getattr(row, key) for row in block[:count])

    def capex_share(count):
        return (total("operating_cash_flow", count) - total("free_cash_flow", count)) / total("revenue", count)

    if min(total("net_income"), total("free_cash_flow")) <= 0:
        raise ValueError("AMAT requires positive aggregate cycle earnings and free cash flow.")
    recent, cycle = capex_share(8), capex_share(24)
    return dict(policy=POLICY, source=SOURCE, filed=FILED, period=PERIOD, history="FY2021–26",
                cycle_fcf_conversion=total("free_cash_flow") / total("net_income"),
                fy26_cash_effect_usd_m=CASH_EFFECT, fy26_net_cash_use_usd_m=-sum(CASH_EFFECT.values()),
                fy26_operating_balances_usd_m=OPERATING_BALANCES,
                working_capital_per_dollar_growth=sum(OPERATING_BALANCES.values()) * 1e6 / total("revenue", 4),
                depreciation_margin=sum(DEPRECIATION) * 1e6 / total("revenue", 12),
                sbc_margin=total("stock_based_comp", 8) / total("revenue", 8),
                capex_margin=[recent, (recent+cycle)/2, cycle],
                basis="House assumptions. Add back three-year D&A/sales and eight-quarter SBC/sales "
                      "to forecast net income. SBC is charged through shares. Assume no investment or "
                      "tax timing windfalls. Charge FY26 operating capital intensity on new sales above "
                      "the previous peak. No automatic release. Fade capex/sales from two-year to "
                      "six-year aggregate in three years. Allocate each annual cash budget by sales.")


def budget(rows, price_day, at, projections, inputs, sbc):
    """Set annual operating cash and spending once for both share funding and DCF."""
    proof = _history(rows, price_day, at)
    if not isclose(proof["sbc_margin"], sbc, abs_tol=1e-10):
        raise ValueError("AMAT share funding and cash budget use different SBC rates.")
    updated = {}
    proof["working_capital_use_usd"] = {}
    for name in ("base", "bear", "bull"):
        quarters = projections[name]["quarters"]
        if len(quarters) != 12 or not inputs[name].get("maturity_year"):
            raise ValueError(f"AMAT requires 12 operating quarters and a supported {name} duration.")
        peak = ANNUAL[0][0] * 1e6
        margins, uses = [], []
        for i in (0, 4, 8):
            year = quarters[i:i+4]
            revenue = sum(q["revenue"] for q in year)
            income = sum(q["net_income"] for q in year)
            if (number(revenue) or 0) <= 0 or number(income) is None:
                raise ValueError("Invalid AMAT annual revenue or earnings.")
            investment = max(0., revenue-peak) * proof["working_capital_per_dollar_growth"]
            peak = max(peak, revenue)
            uses.append(investment)
            margin = (income-investment)/revenue + sbc + proof["depreciation_margin"]
            if not 0 <= margin <= 1:
                raise ValueError(f"Unsupported {name} AMAT operating cash margin.")
            margins.append(margin)
        updated[name] = dict(inputs[name], operating_cash_margin=margins, capex_margin=proof["capex_margin"][:])
        proof["working_capital_use_usd"][name] = uses
    return updated, proof


def sensitivities(proof, quarters, recent, rate, policy, at, due, shares, price, sbc, scale):
    """Replay the same operating case and repurchases. These tests never set a target."""
    from .equity import equity_dcf
    from .funding import funded_share_path

    results = []
    for basis, conversion, discount in (("eight quarters", recent, rate),
                                        ("six fiscal years", proof["cycle_fcf_conversion"], rate),
                                        ("illustrative", .80, .105), ("illustrative", .80, .11)):
        test = dict(basis=basis, flat_explicit_conversion=conversion, cost_of_equity=discount)
        try:
            funded, _ = funded_share_path(quarters, shares, conversion=conversion,
                                          reference_price=price, stock_comp_ratio=sbc)
            dcf = equity_dcf(funded, conversion, discount, policy, at, due, shares,
                             sales_path=scale, reference_price=price, stock_comp_ratio=sbc)
            test["base_price_at_horizon"] = dcf["price_at_horizon"]
        except (ValueError, ArithmeticError) as exc:
            test["blocked"] = str(exc)[:200]
        results.append(test)
    return results
