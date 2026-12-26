"""Micron 12-month pricing. The calibration is retrospective, never a backtest.

At a fiscal year-one target the projected twelve quarters span one trailing
and two subsequent years. Compare against the same window around old prices.
Only outcomes already filed at calibration time qualify. Individual losses
stay in the denominator. A rolling window is a proxy for a memory cycle.
"""
from bisect import bisect_right
from datetime import timedelta
from statistics import median

from sqlalchemy import select

from app.fiscal_periods import consecutive
from app.models.financial import Financial
from app.models.price import DailyPrice
from .economics import number

LEGACY_MODEL = "memory-cycle-earnings-v1"  # Archive replay only
MODEL = "memory-cycle-earnings-v2"


def matched_history(rows, closes, cutoff):
    """Each price follows the four trailing filings and predates the eight future ones."""
    days = sorted(d for d in closes if cutoff - timedelta(days=3652) <= d < cutoff)
    rows = sorted(rows, key=lambda r: r.period_end_date)
    samples, excluded = [], []
    for i in range(3, len(rows) - 8):
        window = rows[i-3:i+9]
        if not consecutive(window[::-1]) or any(
            not row.filed_date or not row.period_end_date <= row.filed_date <= cutoff
            or (number(getattr(row, "revenue", None)) or 0) <= 0
            or (number(row.shares_outstanding) or 0) <= 0 or number(row.net_income) is None
            for row in window
        ):
            continue
        # The price and all twelve quarters must use a compatible share basis.
        if any(abs(a.shares_outstanding / b.shares_outstanding - 1) > .2
               for a, b in zip(window, window[1:])):
            continue
        end = rows[i].period_end_date
        known = max(r.filed_date for r in window[:4])
        j = bisect_right(days, known)
        if (j == len(days) or (days[j] - known).days > 7 or (known - end).days > 120
                or days[j] >= min(r.filed_date for r in window[4:])
                or (samples and samples[-1]["date"] >= str(days[j]))):
            continue
        close = number(closes[days[j]])
        if not close or close <= 0:
            continue
        annual_eps = sum(r.net_income / r.shares_outstanding for r in window) / 3
        margin = sum(r.net_income for r in window) / sum(r.revenue for r in window)
        if annual_eps <= 0:
            excluded.append(dict(date=str(days[j]), realized_margin=margin, annual_eps=annual_eps,
                                 last_filing=str(max(r.filed_date for r in window))))
            continue  # P/E undefined over the whole window
        shares = rows[i].shares_outstanding
        samples.append(dict(realized_margin=margin, end=str(end), filed=str(known), date=str(days[j]), close=close,
                            realized_through=str(window[-1].period_end_date),
                            last_filing=str(max(r.filed_date for r in window)), shares=shares,
                            denominator=annual_eps * shares, annual_eps=annual_eps, ratio=close / annual_eps))
    # Demand multi-year coverage and a recently completed outcome window.
    qualified = (len(samples) >= 16 and
                 (days_between(samples[0]["date"], samples[-1]["date"]) >= 365*4)
                 and days_between(samples[-1]["last_filing"], str(cutoff)) <= 180)
    return dict(source="Own post-filing closes / average annual GAAP EPS over one trailing and two "
                       "subsequent realized years. Retrospective calibration, not a backtest.",
                model=MODEL, cutoff=str(cutoff), samples=samples, nonpositive_windows=len(excluded),
                excluded=excluded,
                multiple=median(s["ratio"] for s in samples) if qualified else None,
                reason=None if qualified else "Insufficient mature, comparable memory-cycle windows. DCF only.")


def days_between(start, end):
    from datetime import date
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


async def load_history(db, cutoff):
    rows = (await db.execute(select(Financial).where(
        Financial.ticker == "MU", Financial.period_end_date <= cutoff,
        Financial.period_end_date >= cutoff - timedelta(days=365*12)))).scalars().all()
    prices = (await db.execute(select(DailyPrice.date, DailyPrice.close).where(
        DailyPrice.ticker == "MU", DailyPrice.date < cutoff,
        DailyPrice.date >= cutoff - timedelta(days=3652), DailyPrice.volume > 0))).all()
    return matched_history(rows, dict(prices), cutoff)


def earning_power(funded):
    """Exactly the same GAAP NI / quarter shares as in the calibration.

    A forecast of changing price, sales and cost belongs to one quarter.
    A long-run margin belongs solely to the separate mature cash forecast.
    """
    if (len(funded) != 12 or any(number(q.get("net_income")) is None
            or min(number(q.get(k)) or 0 for k in ("shares", "revenue")) <= 0 for q in funded)):
        raise ValueError("Memory-cycle earnings need 12 funded quarters with sales, income and shares.")
    years = [funded[i:i+4] for i in (0, 4, 8)]
    sales = [sum(q["revenue"] for q in year) for year in years]
    income = [sum(q["net_income"] for q in year) for year in years]
    annual_eps = [sum(q["net_income"] / q["shares"] for q in year) for year in years]
    return dict(model=MODEL, annual_sales=sales, annual_net_income=income,
                annual_net_margins=[p / s for p, s in zip(income, sales)], annual_eps=annual_eps,
                aggregate_net_margin=sum(income) / sum(sales), eps=sum(annual_eps) / 3)


def comparison(anchor, scenarios):
    """Select the method for all cases before comparing with either DCF or spot."""
    samples = anchor["samples"]
    ratios = [row["ratio"] for row in samples]
    observations = samples + anchor["excluded"]
    margins = [row["realized_margin"] for row in observations]
    low, high = min(margins), max(margins)
    multiples = dict(full=median(ratios), recent_four=median(ratios[-4:]),
                     excluding_recent_four=median(ratios[:-4]))
    cases = {}
    for name in ("bear", "base", "bull"):
        power = scenarios[name]["cycle_earnings"]
        eps, margin = power["eps"], power["aggregate_net_margin"]
        cases[name] = dict(aggregate_net_margin=margin, in_range=low <= margin <= high, eps=eps,
                           sensitivities={k: round(eps*v, 2) if eps > 0 else None for k,v in multiples.items()})
    eligible = all(c["in_range"] and c["eps"] > 0 for c in cases.values())
    return dict(model=MODEL, eligible=eligible, role="primary" if eligible else "diagnostic_only",
                first_price=samples[0]["date"], last_price=samples[-1]["date"],
                last_filing=max(r["last_filing"] for r in observations), observations=len(samples),
                realized_margin_range=[low, high], multiples=multiples, cases=cases,
                basis="Annualized GAAP EPS sums each quarter’s net income divided by its funded share count "
                      "over 12 quarters, then divides by three. The mature margin applies only in DCF. "
                      "Trailing and subsequently realized years overlap. The latest four completed windows "
                      "are a sensitivity, not four independent cycles or current forward quotes. "
                      "If any projected 12-quarter net margin falls outside the historical range or EPS "
                      "is nonpositive, none of these P/E estimates can set, validate or veto a target.")


def assign_role(method, scenarios, anchor):
    comparison_data = comparison(anchor, scenarios)
    method["cycle_diagnostic"] = comparison_data
    if comparison_data["eligible"]:
        return
    low, high = comparison_data["realized_margin_range"]
    margins = ", ".join(f"{k} {v['aggregate_net_margin']:.1%}" for k,v in comparison_data["cases"].items())
    method["warnings"].append(
        f"Matched P/E is diagnostic only. Historical three-year net margins {low:.1%} to {high:.1%} "
        f"versus {margins}. At least one case is outside this range or has nonpositive earnings. "
        "Do not extrapolate the median multiple. Review the funded cash flows independently.")
    for case in scenarios.values():
        case.update(multiple_pe=None, multiple_value=None, multiple_adjustment=None)
