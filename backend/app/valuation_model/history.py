"""Own-history valuation challenge. Uses reconstructed, filed earnings windows, never analyst targets."""
from bisect import bisect_right
from datetime import timedelta
import statistics

from sqlalchemy import select
from app.fiscal_periods import consecutive
from app.models.price import DailyPrice
from .economics import number


def own_history(rows, closes, at, *, sales=False, cycle=False, margin=None):
    """One observation per fiscal period on the next trading day after all four filings.

    Never carry a current multiple back in time. Use contiguous, dated statements on a
    consistent share basis. Refuse the older side of a suspected split. Accounting
    restatements can affect reconstructed history, so this is a valuation sensitivity.
    """
    days = sorted(closes)
    ordered = sorted(rows, key=lambda r: r.period_end_date, reverse=True)
    samples = []
    for i in range(len(ordered) - 3):
        window = ordered[i:i+4]
        latest = window[0]
        if any(not number(r.shares_outstanding) or r.shares_outstanding <= 0 for r in window):
            break
        if not consecutive(window) or any(abs(a.shares_outstanding / b.shares_outstanding - 1) > .2
                                          for a, b in zip(window, window[1:])):
            break
        if any(not r.filed_date or r.filed_date < r.period_end_date or r.filed_date > at
               or not number(r.revenue) or r.revenue <= 0 or number(r.net_income) is None for r in window):
            continue
        known = max(r.filed_date for r in window)
        j = bisect_right(days, known)
        if j >= len(days) or days[j] > at or (days[j] - known).days > 7 or (known - latest.period_end_date).days > 120:
            continue
        close = number(closes[days[j]])
        if close is None or close <= 0 or any(s["date"] == str(days[j]) for s in samples):
            continue
        revenue = sum(r.revenue for r in window)
        income = sum(r.net_income for r in window)
        if sales:
            if (number(margin) is None or any(number(r.operating_income) is None for r in window) or
                    abs(sum(r.operating_income for r in window) / revenue - margin) > .08):
                continue
            denominator = revenue
        elif cycle:
            # Apply a common full-cycle margin to each period's own scale, including loss years.
            if number(margin) is None or margin <= 0:
                continue
            denominator = revenue * margin
        else:
            denominator = income
        if denominator <= 0:
            continue
        samples.append(dict(date=str(days[j]), end=str(latest.period_end_date), filed=str(known),
                            close=close, shares=latest.shares_outstanding, denominator=denominator,
                            ratio=close * latest.shares_outstanding / denominator))
    samples.sort(key=lambda s: s["date"])
    qualified = (len(samples) >= 8 and
                 (date_from(samples[-1]) - date_from(samples[0])).days >= 700 and
                 (at - date_from(samples[-1])).days <= 180)
    return {"samples": samples, "multiple": statistics.median(s["ratio"] for s in samples) if qualified else None,
            "source": "Own post-filing closes × reported shares / trailing " +
                      ("sales at similar operating margins" if sales else
                       "sales at the historical mid-cycle margin" if cycle else "GAAP net income"),
            "reason": None if qualified else "Insufficient comparable post-filing history on a consistent share basis."}


def date_from(sample):
    from datetime import date
    return date.fromisoformat(sample["date"])


def history_for_scope(ticker, fins, closes, at, **options):
    """An acquired business must enter all four denominators used with the enlarged equity."""
    from datetime import date
    original = own_history(fins, closes, at, **options)
    if ticker != "CEG" or at < date(2026, 1, 7) or options.get("sales") or options.get("cycle"):
        return original
    # Calpine closed Jan 7. Q1 is partial. First whole trailing year ends March 2027.
    full = [r for r in fins if r.period_end_date >= date(2026, 6, 30)]
    same_scope = own_history(full, closes, at, **options)
    if same_scope["multiple"] is None:
        same_scope["transition"] = dict(
            transaction="Calpine", closed="2026-01-07", first_full_quarter="2026-06-30",
            source="https://www.sec.gov/Archives/edgar/data/1868275/000186827526000119/ceg-20260930.htm",
            matched=len(same_scope["samples"]), combined_history=len(original["samples"]),
            prior_multiple=original["multiple"], role="sensitivity_only",
            reason="The old trailing P/E series includes pre-acquisition earnings and a different debt and share base. "
                   "Require eight post-filing observations spanning 700 days, each covering a full year after closing.")
    return same_scope


async def historical_anchor(db, ticker, fins, at, *, supplement=None, **options):
    if supplement:
        # Only use the corrected share base once BOTH filings were public.
        from datetime import date
        from types import SimpleNamespace
        row = fins[0]
        proxy = SimpleNamespace(period_end_date=row.period_end_date, period=getattr(row, 'period', None),
                                revenue=row.revenue,
                                net_income=row.net_income, operating_income=row.operating_income,
                                filed_date=max(row.filed_date, date.fromisoformat(supplement["released"])),
                                shares_outstanding=supplement["shares"])
        fins = [proxy, *fins[1:]]
    prices = (await db.execute(select(DailyPrice.date, DailyPrice.close).where(
        DailyPrice.ticker == ticker, DailyPrice.date <= at, DailyPrice.date >= at - timedelta(days=365*6),
        DailyPrice.volume > 0))).all()
    return history_for_scope(ticker, fins, dict(prices), at, **options)
