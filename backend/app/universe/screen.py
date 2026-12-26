"""Admission checks for the discovery screen. Never ingest, score or enroll on read."""
from datetime import date
from math import isfinite

from sqlalchemy import func, select

from app.assessments.recommendations import completed
from app.fiscal_periods import consecutive
from app.models.financial import Financial
from app.models.price import DailyPrice
from app.timing.calendar import NY
from .constituents import load_snapshot


def _reason(stock, score, quotes, reports, members, today, expected):
    if stock.ticker not in members:
        return "Outside the current index list"
    if stock.coverage_tier == "watchlist" and not stock.active:
        return "Inactive coverage"
    if not stock.archetype:
        return "Business type missing"
    if not expected or not 0 <= (today - score.date).days <= 7 or score.date < expected:
        return "Score predates the latest close"
    if quotes.get(stock.ticker) != expected:
        return "Latest close missing"
    rows = reports.get(stock.ticker) or []
    if not rows or not 0 <= (today - rows[0].period_end_date).days <= 150:
        return "Recent filing missing"
    count = 8 if stock.archetype == "cyclical-commodity" else 4
    window = rows[:count]
    if len(window) != count or not consecutive(window):
        return f"Need {count} consecutive quarters"
    if any(r.source != "edgar" or not r.filed_date or not r.period_end_date <= r.filed_date <= score.date
           or not r.revenue or not isfinite(r.revenue) or r.revenue <= 0
           or r.net_income is None or not isfinite(r.net_income) for r in window):
        return "Comparable filed results missing"
    if not rows[0].as_of or not rows[0].filed_date <= rows[0].as_of <= score.date:
        return "Score and filing dates differ"
    if (today - rows[0].as_of).days > 7:
        return "Filing check over seven days old"
    return None


async def checks(db, pairs, now):
    """Return the reason to exclude each name. Missing membership fails closed."""
    today = now.astimezone(NY).date()
    expected = completed(now)
    try:
        data = load_snapshot()
        members = set(data["tickers"])
        updated = date.fromisoformat(data["as_of"])
    except (OSError, TypeError, ValueError, KeyError):
        members, updated = set(), date.min
    if not members or not 0 <= (today - updated).days <= 31:
        return {s.ticker: dict(screen_note="Index membership needs refresh", close_day=None,
                               checked_on=today, active=s.active) for s, _ in pairs}
    names = [s.ticker for s, _ in pairs]
    quotes = dict((await db.execute(select(DailyPrice.ticker, func.max(DailyPrice.date))
        .where(DailyPrice.ticker.in_(names), DailyPrice.date <= expected,
               DailyPrice.close > 0, DailyPrice.volume > 0)
        .group_by(DailyPrice.ticker))).all()) if expected else {}
    reports = {}
    for r in await db.execute(select(Financial.ticker, Financial.period, Financial.period_end_date,
            Financial.filed_date, Financial.source, Financial.as_of, Financial.revenue, Financial.net_income)
            .where(Financial.ticker.in_(names)).order_by(Financial.period_end_date.desc())):
        if len(reports.setdefault(r.ticker, [])) < 8:
            reports[r.ticker].append(r)
    return {s.ticker: dict(screen_note=_reason(s, sc, quotes, reports, members, today, expected),
                           close_day=quotes.get(s.ticker), checked_on=today, active=s.active) for s, sc in pairs}
