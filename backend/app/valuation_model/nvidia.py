"""NVDA. Value cash independently of any peer rerating, then test price persistence."""
from datetime import date

from app.fiscal_periods import consecutive
from app.forecast.model import _add_months
from .economics import number, window_total

VERSION = "nvda-forward-operating-v1"
CHECK = "Constant forward operating P/E"
# Normalization convention, not a perpetual prediction of the effective tax rate.
# Using the same tax on both sides makes it cancel from the price ratio.
TAX = .17
RELEASE = "https://investor.nvidia.com/news/press-release-details/2026/NVIDIA-Announces-Financial-Results-for-Third-Quarter-Fiscal-2027/"
CALL = "https://s201.q4cdn.com/141608511/files/content_files/NVDA-3Q27-Earnings-Transcript.pdf#page=7"
FILING = "https://www.sec.gov/Archives/edgar/data/1045810/000104581026000101/nvda-20261025.htm"


def applies(ticker, route):
    return ticker == "NVDA" and (route or {}).get("profile") == "structural"


def guidance(period, at):
    if str(period) != "2026-10-25" or not date(2026, 12, 9) <= at <= date(2027, 2, 15):
        return ""
    return (
        f" NVIDIA Nov 17 Q3 FY27 results ({RELEASE}) guided Q4 (14 weeks) to $130B revenue "
        "plus or minus 3%, 71–72% gross margin and about $11B GAAP opex, excluding China data "
        "center compute sales in the outlook. FY27 tax guide 16–18% excluding discrete effects. "
        f"On the same call ({CALL}) management expected FY28 sales growth around 75% and "
        "72–73% gross margin. Compare forecast quarters 2–5 with this conditional FY28 outlook. "
        "Build FY27 from $293.681B first nine months and your Q4. Explain deviations and avoid "
        "compounding the extra week. "
        f"Dec 9 Form 10-Q ({FILING}) reports $25.474B in nine-month equity gains, $390B of "
        "multi-period supply commitments and material control weaknesses. Assess customer funding, "
        "collections, commitments, export restrictions and control risk. Do not deduct all future "
        "contracts as today's debt or infer a restatement. These are dated facts, not EPS guide IDs.")


def conversion(rows, at):
    """Match historical cash to recurring income rather than capitalizing mark-to-market gains."""
    block = rows[:8]
    if (len(block) != 8 or not consecutive(block) or any(
            r.source != "edgar" or not r.filed_date or not r.period_end_date < r.filed_date <= at
            or number(r.free_cash_flow) is None or number(r.operating_income) is None for r in block)):
        raise ValueError("NVIDIA needs eight consecutive filed quarters of operating income and cash flow.")
    income = sum(r.operating_income for r in block) * (1 - TAX)
    cash = sum(r.free_cash_flow for r in block)
    if income <= 0 or not 0 < cash / income <= 3:
        raise ValueError("NVIDIA operating cash conversion is unsupported.")
    return cash / income, dict(
        basis="FCF / operating profit after 17% normalized tax, applied to modeled recurring net income",
        source="Eight filed quarters of operating cash less capex. Equity investment gains excluded from the denominator.",
        quarters=8, start=str(block[-1].period_end_date), end=str(block[0].period_end_date),
        income=income, free_cash_flow=cash, observed_conversion=cash/income)


def apply_check(method, scenarios, spot, at, due):
    """One multiple identified from the base, never re-fit on the bull or bear case."""
    if due != _add_months(at, 12) or (number(spot) or 0) <= 0:
        raise ValueError("NVIDIA requires a positive price and a one-year valuation horizon.")
    end = _add_months(due, 12)
    def earnings(name, start, stop):
        rows = scenarios[name]["funded_quarters"]
        if len(rows) != 12 or any((number(q.get("shares")) or 0) <= 0 or
                                  number(q.get("operating_income")) is None for q in rows):
            raise ValueError("Missing NVIDIA funded shares or operating earnings.")
        series = [dict(end_approx=q["end_approx"], eps=q["operating_income"]*(1-TAX)/q["shares"])
                  for q in rows]
        eps = window_total(series, start, stop, "eps")
        if (number(eps) or 0) <= 0:
            raise ValueError("NVIDIA needs two contiguous, positive forward operating earnings windows.")
        return eps

    first = earnings("base", at, due)
    pe = spot / first
    second = {k: earnings(k, due, end) for k in ("bear", "base", "bull")}
    for name, case in scenarios.items():
        case.update(multiple_type=CHECK, multiple_pe=pe, multiple_eps=second[name],
                    multiple_value=round(pe * second[name], 2), multiple_adjustment=None)
    method.update(multiple_basis=CHECK, multiple_window=f"{due} to {end}",
                  operating_check=dict(version=VERSION, normalized_tax=TAX, first_eps=first,
                                       price=spot, pe=pe, second_eps=second,
                                       basis="Hold the price divided by base next-12-month after-tax operating EPS "
                                       "constant across all cases. Use funded diluted shares. A price sensitivity "
                                       "only. Implied GAAP P/E uses different earnings."))
