"""ServiceNow and Microsoft. Forward prices from a dated, cash-funded forecast."""
from datetime import date
from statistics import quantiles

from app.forecast.model import _add_months
from .economics import window_total
from .model_replay import Quotes, positive, software_panel

MODELS = {
    "MSFT": ("msft-operating-1", "Forward operating P/E", "Forward EV / gross profit"),
    "NOW": ("now-cash-1", "Forward EV / gross profit", "Forward P / operating cash flow"),
}
PROFILES = {"MSFT": "reinvestment", "NOW": "subscription"}
TAX = .20
CASES = ("bear", "base", "bull")


def applies(ticker, route):
    return ticker in MODELS and (route or {}).get("profile") == PROFILES[ticker] and not route.get("reporting_currency")


def _bounds(panel, field):
    """Stress forward multiples by annual changes in positive trailing multiples."""
    multiples = {}
    for r in panel:
        key = r["period"].year * 4 + (r["period"].month - 1) // 3
        numerator = r["price"] * r["shares"] + (r["netdebt"] if field == "gross" else 0)
        if key in multiples or not all(map(positive, (numerator, r[field]))):
            raise ValueError("Invalid software valuation history.")
        multiples[key] = numerator / r[field]
    moves = [v / multiples[k-4] for k, v in multiples.items() if k-4 in multiples]
    if len(moves) < 24:
        raise ValueError("Pricing needs at least 24 observed annual changes per multiple.")
    low, _, high = quantiles(moves, n=4, method="inclusive")
    if not 0 < low < 1 < high:
        raise ValueError("The filing history does not support two-sided multiple stresses.")
    return dict(low=low, high=high, pairs=len(moves))


def _project(ticker, case, at):
    funded = case["funded_quarters"]
    if (len(funded) != 12 or not positive(case["dcf"]["target_shares"])
            or any(n.startswith("gross_margin_path") for n in case.get("forecast_adjustments", ()))):
        raise ValueError("Check the twelve explicit gross margins and funded share path.")
    path = []
    for q in funded:
        gm, sales, count = q.get("gross_margin"), q["revenue"], q["shares"]
        if (not all(map(positive, (gm, sales, count))) or gm > 1 or q["operating_income"] > sales*gm
                or not 0 <= q["operating_cash_margin"] <= 1 or not 0 <= q["capex_margin"] <= 1):
            raise ValueError("Reconcile forecast margins, operating profit, cash and diluted shares.")
        path.append(dict(end_approx=q["end_approx"], gross_profit=sales*gm/1e6,
                         eps=q["operating_income"]*(1-TAX)/count, ocf=sales*q["operating_cash_margin"]/1e6))
    due, end = _add_months(at, 12), _add_months(at, 24)
    out = {"shares": case["dcf"]["target_shares"]/1e6}
    for field in ("gross_profit", "eps" if ticker == "MSFT" else "ocf"):
        out["first_"+field] = window_total(path, at, due, field)
        out[field] = window_total(path, due, end, field)
    if not all(map(positive, out.values())):
        raise ValueError("Both forward windows need positive funded amounts.")
    return out


def calculate(prices, forecast, scenarios, spot, day, at, period):
    ticker = forecast.ticker
    if (ticker not in MODELS or not forecast.content_sha256 or not positive(spot)
            or not 0 <= (at-day).days <= 7 or not 0 <= (at-forecast.as_of).days <= 35):
        raise ValueError("A current close and dated software forecast are required.")
    quotes = Quotes((d, p) for d, p in prices if d <= day)
    panel = software_panel(ticker, quotes)
    if (not panel or quotes.close.get(day) != spot or panel[-1]["period"] != period
            or panel[-1]["filed"] > forecast.as_of or (day-panel[-1]["filed"]).days > 120):
        raise ValueError(f"Match the latest {ticker} filing, price history and forecast before publication.")
    row = panel[-1]
    gross = _bounds(panel, "gross")
    msft = ticker == "MSFT"
    other = _bounds(panel, "operating" if msft else "cfo")
    cases = {k: _project(ticker, scenarios[k], at) for k in CASES}
    base = cases["base"]
    cap = spot*row["shares"]
    gp = (cap+row["netdebt"])/base["first_gross_profit"]
    secondary = spot/base["first_eps"] if msft else cap/base["first_ocf"]
    for k, case in cases.items():
        if msft:
            case["reserve_peak"] = max(q.get("reserve_drawn", 0.) for q in scenarios[k]["funded_quarters"])
        def stressed(initial, bounds):
            return initial * {"bear": bounds["low"], "base": 1., "bull": bounds["high"]}[k]
        case["gross_multiple"] = stressed(gp, gross)
        enterprise_price = (case["gross_multiple"]*case["gross_profit"]-row["netdebt"])/case["shares"]
        ratio = stressed(secondary, other)
        if msft:
            case.update(pe=ratio, primary=round(ratio*case["eps"], 2), check=round(enterprise_price, 2))
        else:
            case.update(cash_multiple=ratio, primary=round(enterprise_price, 2),
                        check=round(ratio*case["ocf"]/case["shares"], 2))
        if not positive(case["primary"]) or not positive(case["check"]):
            raise ValueError("A software scenario has no supportable equity price.")
    version, primary, check = MODELS[ticker]
    return dict(version=version, ticker=ticker, primary_label=primary, check_label=check,
                period=str(period), source=row["url"], filed=str(row["filed"]), history_end=str(row["date"]),
                forecast=forecast.content_sha256, spot=spot, quote_date=str(day), opening_shares=row["shares"],
                opening_debt=row["netdebt"], filed_sales=row["sales"], filed_gross=row["gross"],
                filed_cfo=row["cfo"], filed_operating=row["oi"], cases=cases,
                gross_bounds=gross, secondary_bounds=other, normalized_tax=TAX if msft else None,
                basis="USD millions and diluted shares in millions. Calibrate both forward multiples on "
                      "base months 1–12 and price months 13–24. Fixed net debt for EV only. Bear/bull "
                      "use quartiles of annual trailing multiple ratios, base unchanged. Overlapping "
                      "observations are stress assumptions. Only the primary method sets the price.")


async def load_market(db, f, scenarios, spot, day, at, period):
    from sqlalchemy import select
    from app.models.price import DailyPrice
    prices = (await db.execute(select(DailyPrice.date, DailyPrice.close).where(
        DailyPrice.ticker == f.ticker, DailyPrice.date <= day))).all()
    try:
        return calculate(prices, f, scenarios, spot, day, at, period)
    except (ArithmeticError, IndexError, KeyError, OSError, TypeError) as exc:
        raise ValueError(f"Check {f.ticker} filing history and funded forecast inputs.") from exc


def apply_prices(method, scenarios, market):
    primary = market["primary_label"]
    method.update(market_model=market, multiple_basis=primary, multiple_window="Months 13–24",
                  target_basis=primary, fair_value_basis="Present reinvestment DCF for ownership and entry")
    for k, case in scenarios.items():
        x = market["cases"][k]
        case.update(multiple_value=x["primary"], multiple_type=primary, multiple_pe=x.get("pe"),
                    multiple_eps=x.get("eps"), multiple_adjustment=None, check_price=x["check"])
