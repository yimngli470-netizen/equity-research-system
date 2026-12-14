"""Descriptive, read-only scenarios. Never feed estimated exposures to position sizing."""
from datetime import datetime
from itertools import combinations
import math
from statistics import correlation, StatisticsError
from zoneinfo import ZoneInfo

from sqlalchemy import select
from app.models.price import DailyPrice

WINDOW = 63


def _positive(x):
    return type(x) in (float, int) and math.isfinite(x) and x > 0


def exposures(positions, cash, closes):
    """Use one consistent basis. Estimates describe equity only, with no implied dollar balance."""
    if not positions or len({p["ticker"] for p in positions}) != len(positions):
        return None, {}
    if all(_positive(p.get("shares")) for p in positions):
        if (type(cash) not in (int, float) or cash < 0 or not math.isfinite(cash)
                or not all(_positive(closes.get(p["ticker"])) for p in positions)):
            return None, {}
        values = {p["ticker"]: p["shares"] * closes[p["ticker"]] for p in positions}
        capital = sum(values.values()) + cash
        return "shares", {t: value / capital for t, value in values.items()}
    estimates = {p["ticker"]: p.get("estimated_weight") for p in positions}
    if all(_positive(n) for n in estimates.values()) and abs(sum(estimates.values()) - 1) < 1e-6:
        return "estimated", estimates
    return None, {}


def summarize(positions, cash, dates, closes, adjusted):
    """Hold starting allocations for the whole window. Use identical daily intervals for correlations."""
    basis, weights = exposures(positions, cash, closes)
    if not weights:
        return {"issue": "A complete set of share values or estimated weights totaling 100% is needed."}
    ranked = sorted(weights, key=lambda t: (-weights[t], t))
    top = ranked[:3]
    combined = sum(weights[t] for t in top)
    sectors = {}
    for p in positions:
        key = p.get("sector") or "Unclassified"
        sectors[key] = sectors.get(key, 0) + weights[p["ticker"]]
    result = dict(basis=basis, top=top, top_weight=combined, largest_weight=weights[top[0]],
                  shock=-.20 * combined, single_shock=-.20 * weights[top[0]],
                  sector_weights=dict(sorted(sectors.items(), key=lambda x: -x[1])))
    if len(dates) != WINDOW + 1 or any(b <= a for a, b in zip(dates, dates[1:])):
        return dict(result, issue="Waiting for 64 recent, completed SPY observations.")
    result.update(start=str(dates[0]), end=str(dates[-1]))
    missing = sorted(t for t in set(ranked) | {"SPY"}
                     if not all(_positive(adjusted.get(t, {}).get(d)) for d in dates))
    if missing:
        return dict(result, issue="Incomplete matching price history for " + ", ".join(missing) + ".")
    paths = {t: [adjusted[t][d] / adjusted[t][dates[0]] for d in dates] for t in set(ranked) | {"SPY"}}
    daily = {t: [b / a - 1 for a, b in zip(paths[t], paths[t][1:])] for t in ranked}
    pairs = []
    for a, b in combinations(ranked, 2):
        try:
            rho = correlation(daily[a], daily[b])
        except StatisticsError:
            continue
        if math.isfinite(rho):
            pairs.append(dict(a=a, b=b, corr=rho, weight=weights[a] + weights[b]))
    result["pairs"] = sorted((p for p in pairs if p["corr"] > 0), key=lambda p: -p["corr"])[:5]
    mix = sum(w * (paths[t][-1] - 1) for t, w in weights.items())
    benchmark = paths["SPY"][-1] - 1
    return dict(result, mix=mix, benchmark=benchmark, gap=mix - benchmark)


async def portfolio_risk(db, book):
    """Only prior New York dates. Reject volume-less bars and stale benchmark windows."""
    today = datetime.now(ZoneInfo("America/New_York")).date()
    days = list(await db.scalars(select(DailyPrice.date).where(
        DailyPrice.ticker == "SPY", DailyPrice.date < today, DailyPrice.volume > 0,
        DailyPrice.close > 0, DailyPrice.adj_close > 0).order_by(DailyPrice.date.desc()).limit(WINDOW + 1)))
    if not days or (today - days[0]).days > 7:
        return summarize(book.positions, book.cash, [], {}, {})
    names = {p["ticker"] for p in book.positions} | {"SPY"}
    data = await db.execute(select(DailyPrice.ticker, DailyPrice.date, DailyPrice.close, DailyPrice.adj_close)
                            .where(DailyPrice.ticker.in_(names), DailyPrice.date.in_(days), DailyPrice.volume > 0))
    closes, adjusted = {}, {}
    for name, day, px, adj in data:
        if day == days[0]:
            closes[name] = px
        adjusted.setdefault(name, {})[day] = adj
    return summarize(book.positions, book.cash, days[::-1], closes, adjusted)
