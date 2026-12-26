"""AMAT price expectations across a five-year equipment cycle, separate from ownership DCF."""
from datetime import date
from math import isclose
from statistics import quantiles

from app.forecast.model import _add_months
from .economics import number, window_total
from .model_replay import Quotes, ordinary_panel, positive

MODEL = "amat-equipment-1"
PRIMARY = "Equipment price / sales"
CHECK = "Equipment EV / operating income"
WINDOW = 20


def calibration(inputs):
    """Descriptive range of post-filing valuations, not independent samples."""
    if len(inputs) != WINDOW or not all(map(positive, inputs)):
        raise ValueError("AMAT requires 20 consecutive post-filing multiples.")
    low, middle, high = quantiles(inputs, n=4, method="inclusive")
    return dict(bear=low, base=middle, bull=high)


def calculate(rows, prices, f, scenarios, spot, day, at, period):
    if (not positive(spot) or f.ticker != "AMAT" or not f.content_sha256
            or not 0 <= (at-day).days <= 7 or not 0 <= (at-f.as_of).days <= 35):
        raise ValueError("AMAT needs a dated forecast and a recent price.")
    quotes = Quotes((d, p) for d, p in prices if d <= day)
    panel = ordinary_panel("AMAT", list(reversed(rows[:WINDOW+3])), quotes)
    if (quotes.close.get(day) != spot or len(panel) != WINDOW or panel[-1]["period"] != period
            or not 0 <= (f.as_of-panel[-1]["date"]).days <= 120
            or any(r.ticker != "AMAT" or r.source != "edgar" for r in rows[:WINDOW+3])
            or any(not .8 <= a["shares"]/b["shares"] <= 1.2 for a, b in zip(panel, panel[1:])
                   if positive(a["shares"]) and positive(b["shares"]))):
        raise ValueError("Check AMAT's consecutive filings, post-filing closes and share units.")
    history = []
    for row in panel:
        if (not all(positive(row[k]) for k in ("shares", "sales", "oi", "price"))
                or number(row["netdebt"]) is None or row["oi"] > row["sales"]):
            raise ValueError("Invalid AMAT operating history.")
        history.append(dict(period=str(row["period"]), filed=str(row["filed"]), date=str(row["date"]),
                            **{k: row[k] for k in ("price", "shares", "sales", "oi", "netdebt")}))
    sales = calibration([r["price"]*r["shares"]/r["sales"] for r in history])
    earnings = calibration([(r["price"]*r["shares"]+r["netdebt"])/r["oi"] for r in history])
    due = _add_months(at, 12)
    start = _add_months(due, -12)
    net = history[-1]["netdebt"]
    cases = {}
    for k in ("base", "bear", "bull"):
        case = scenarios[k]
        qs = case["funded_quarters"]
        raw = f.projections[k]["quarters"]
        if (len(qs) != 12 or len(raw) != 12 or case["dcf"].get("financing") or case.get("operating_reserve")
                or any(q[key] != source[key] for q, source in zip(qs, raw)
                       for key in ("end_approx", "revenue", "operating_income", "net_income"))):
            raise ValueError("AMAT pricing needs the original dated operating forecast and flat net debt.")
        if (_add_months(date.fromisoformat(qs[0]["end_approx"]), -3) != period
                or not all(positive(q["shares"]) for q in qs)):
            raise ValueError("AMAT forecast dates or funded shares differ from the latest filing.")
        for previous, current in zip(qs, qs[1:]):
            begin, end = (date.fromisoformat(q["end_approx"]) for q in (previous, current))
            if begin < due <= end:
                elapsed = (due-begin).days / (end-begin).days
                expected = previous["shares"] + elapsed * (current["shares"]-previous["shares"])
                if not isclose(expected, case["dcf"]["target_shares"], abs_tol=.0001):
                    raise ValueError("AMAT target share count differs from the funded path.")
                break
        else:
            raise ValueError("AMAT target date outside the share forecast.")
        revenue = window_total(qs, start, due, "revenue")
        income = window_total(qs, start, due, "operating_income")
        shares = case["dcf"]["target_shares"]/1e6
        if not all(map(positive, (revenue, income, shares))) or income > revenue:
            raise ValueError("Invalid AMAT target-year operating assumptions.")
        revenue, income = revenue/1e6, income/1e6
        primary = round(sales[k]*revenue/shares, 2)
        check = round((earnings[k]*income-net)/shares, 2)
        if min(primary, check) <= 0:
            raise ValueError("AMAT has no positive estimate for both market approaches.")
        cases[k] = dict(primary=primary, check=check, sales=revenue, operating_income=income, shares=shares)
    return dict(version=MODEL, period=str(period), forecast=f.content_sha256, quote_date=str(day),
                spot=spot, opening_debt=net, sales=sales, earnings=earnings, history=history, cases=cases,
                units="USD millions and millions of shares, except per-share prices",
                basis="Target-year sales × post-filing P/S. Check operating income × EV/operating income "
                      "less constant net debt (borrowings minus cash and equivalents). Both use funded "
                      "target-date shares. The base uses five years of quarterly filing medians. "
                      "Downside and upside use quartiles. These overlapping observations describe pricing "
                      "risk and are not probabilities. Ownership and entry depend on the funded DCF.")


async def load_market(db, f, scenarios, spot, day, at, period):
    from sqlalchemy import select
    from app.models.financial import Financial
    from app.models.price import DailyPrice
    rows = list((await db.scalars(select(Financial).where(Financial.ticker == "AMAT",
                Financial.period_end_date <= at).order_by(Financial.period_end_date.desc()).limit(24))).all())
    prices = (await db.execute(select(DailyPrice.date, DailyPrice.close).where(
        DailyPrice.ticker == "AMAT", DailyPrice.date <= day, DailyPrice.volume > 0))).all()
    try:
        return calculate(rows, prices, f, scenarios, spot, day, at, period)
    except (IndexError, ArithmeticError, KeyError, TypeError) as exc:
        raise ValueError("Cannot match AMAT pricing to the funded forecast and filing history.") from exc


def apply_prices(method, scenarios, market):
    method.update(market_model=market, multiple_basis=PRIMARY, multiple_window="Twelve months to target",
                  target_basis=PRIMARY, earnings_basis="Operating income and sales",
                  fair_value_basis="Present equity DCF for the ownership and entry checks")
    for name, case in scenarios.items():
        estimate = market["cases"][name]
        case.update(multiple_value=estimate["primary"], multiple_type="P/S", multiple_pe=None,
                    multiple_eps=None, normalized_pe=None, multiple_ps=market["sales"][name],
                    sales_per_share=estimate["sales"]/estimate["shares"],
                    multiple_adjustment=None, check_price=estimate["check"])
