"""Dated present and forward values on the identical cash path, without a quote."""
from __future__ import annotations

from datetime import date
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from functools import lru_cache

from app.forecast.model import _add_months
from .extension import annual_path, day, number, quarter_ends


def enterprise_terminal(nopat, rate, growth, incremental_return):
    """Continuing value at the end of the last explicit year, using next NOPAT."""
    nopat, r, g, roi = map(number, (nopat, rate, growth, incremental_return))
    if nopat <= 0 or not 0 <= g < min(r, roi):
        raise ValueError("Maturity requires positive profit, a funded growth rate and rate > growth")
    return nopat * (1 - g / roi) / (r - g)


@lru_cache(maxsize=2048)
def _discount(start: date, end: date, rate: Decimal) -> Decimal:
    """Calendar anniversaries + actual fraction of the remaining anniversary year."""
    n = end.year - start.year
    if _add_months(start, 12*n) > end:
        n -= 1
    last = _add_months(start, 12*n)
    following = _add_months(start, 12*(n+1))
    # The cached factor enters full-precision receipts. Never inherit the
    # precision or rounding of whichever model happened to request it first.
    with localcontext(Context(prec=36, rounding=ROUND_HALF_EVEN)):
        fraction = Decimal((end-last).days) / (following-last).days
        return (1+rate) ** -(n+fraction)


def _schedule(quarters, ends, anchor, basis, annual):
    """Flow periods are (start, end]. Specific payments never accrue ratably."""
    flows = []
    start = anchor
    for row, end in zip(quarters, ends):
        if row.get("status", "ready") != "ready":
            raise ValueError("Unreconciled or unfunded quarterly cash")
        amount = number(row["owner_cash" if basis == "owner" else "fcff"])
        for item in row.get("dated_cash", ()):
            when, cash = day(item.get("date")), number(item.get("amount"))
            if not start < when <= end:
                raise ValueError("Dated cash outside its quarter")
            amount -= cash
            flows.append((None, when, cash, item.get("rate")))
        flows.append((start, end, amount, None))
        start = end
    for year in annual[3:]:
        end = day(year["end"])
        flows.append((start, end, year["cash"], None))
        start = end
    return flows


def _value(flows, terminal, terminal_date, *, as_of, shares, surplus, debt, rate):
    shares, surplus, debt = map(number, (shares, surplus, debt))
    if shares <= 0 or min(surplus, debt) < 0:
        raise ValueError("Need positive shares and nonnegative surplus and debt")
    remaining = []
    for start, end, cash, contractual_rate in flows:
        if end <= as_of:
            continue
        if start is not None and start < as_of:
            cash = cash * (end-as_of).days / (end-start).days
        applied = rate if contractual_rate is None else number(contractual_rate)
        if applied < 0:
            raise ValueError("Negative contractual discount rate")
        discount = _discount(as_of, end, applied)
        remaining.append(dict(start=str(start) if start else None, date=str(end),
                              cash=cash, rate=applied, discount=discount, pv=cash*discount))
    pv_explicit = sum(f["pv"] for f in remaining)
    pv_terminal = terminal * _discount(as_of, terminal_date, rate)
    gross = pv_explicit + pv_terminal
    equity = gross + surplus - debt
    dated = sum((row["pv"] for row in remaining if row["start"] is None), Decimal(0))
    return dict(as_of=str(as_of), flows=remaining, pv_explicit=pv_explicit, pv_dated=dated,
                pv_terminal=pv_terminal, terminal_share=pv_terminal/gross if gross > 0 else None,
                equity=equity, shares=shares, surplus=surplus, debt=debt, per_share=equity/shares)


def valuate(quarters, *, as_of, anchor, shares, shares_12, surplus, surplus_12,
            rate, growth, years, hold, mature_margin, basis="owner",
            debt=0, debt_12=0, initial_return=None, mature_return=None,
            mature_nopat_margin=None, post_year3_cash=(), post_year3_rate=None,
            extension_growth=None):
    """Revalue remaining operations with the claims actually present on each date.

    Pass one selected cash definition per call. An optional quarter's dated_cash
    list identifies exact-date components *already included* in its cash amount.
    Inputs for surplus and shares are supplied by the funding/ownership schedule.
    Prior cash is excluded at month 12. It belongs in rolled surplus only if kept.
    Optional Q9–12 extension_cash normalizes the year-3 margin for nonrecurring
    items. post_year3_cash adds signed, dated equity flows omitted from the
    normalized owner path, e.g. finite contractual service after quarter 12.
    Dated items may specify their own rate. For post-year-3 obligations only,
    post_year3_rate overrides the default equity hurdle when no rate is given.
    """
    as_of, anchor = day(as_of), day(anchor)
    later = _add_months(as_of, 12)
    ends = quarter_ends(quarters, anchor=anchor)
    if not anchor <= as_of < ends[0]:
        raise ValueError("Valuation must fall in the first forecast quarter")
    rate, growth = number(rate), number(growth)
    if not 0 <= growth < rate:
        raise ValueError("Need discount rate > terminal growth >= 0")
    if basis == "owner" and (number(debt) or number(debt_12)):
        raise ValueError("Owner cash already reflects financing. Do not deduct debt again")
    annual, mature = annual_path(
        quarters, ends, basis=basis, growth=growth, years=years, hold=hold,
        mature_margin=mature_margin, mature_nopat_margin=mature_nopat_margin,
        initial_return=initial_return, mature_return=mature_return, extension_growth=extension_growth,
    )
    if basis == "enterprise":
        terminal = enterprise_terminal(mature["nopat"], rate, growth, mature_return)
        equal_return = enterprise_terminal(mature["nopat"], rate, growth, rate)
    else:
        terminal = mature["cash"] / (rate-growth)
        equal_return = None
    flows = _schedule(quarters, ends, anchor, basis, annual)
    terminal_date = flows[-1][1]
    for item in post_year3_cash:
        when, cash = day(item.get("date")), number(item.get("amount"))
        if basis != "owner" or when <= ends[-1]:
            raise ValueError("Additional cash must be an owner claim after quarter 12")
        flows.append((None, when, cash, item.get("rate", post_year3_rate)))
    flows.sort(key=lambda flow: flow[1])
    today = _value(flows, terminal, terminal_date, as_of=as_of, shares=shares, surplus=surplus, debt=debt, rate=rate)
    month_12 = _value(flows, terminal, terminal_date, as_of=later, shares=shares_12,
                      surplus=surplus_12, debt=debt_12, rate=rate)
    prior = sum(f["cash"] for f in today["flows"]) - sum(f["cash"] for f in month_12["flows"])
    return dict(
        basis=basis, rate=rate, growth=growth, hold=hold, years=annual, mature=mature,
        terminal=terminal, terminal_date=str(terminal_date), equal_return_terminal=equal_return,
        today=today, month_12=month_12, extension_growth=(
            annual[2]["growth"] if extension_growth is None else number(extension_growth)),
        pre_horizon_cash=prior, accrual="Uniform operating cash within partial quarters. "
        "Discount remaining cash at period end, specific payments on their dates.",
    )
