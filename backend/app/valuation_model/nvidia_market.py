"""Independent roles for NVDA market prices and cash economics."""
from datetime import date
from statistics import median, quantiles

from app.forecast.model import _add_months
from .economics import window_total
from .model_replay import Quotes, nvidia_panel, positive
from .nvidia import TAX

MODEL = "nvda-operating-2"
PRIMARY = "Forward operating P/E"
CHECK = "Forward EV / gross profit"
NAMES = ("bear", "base", "bull")


def _history(panel, gross):
    # Relative shocks only. Never use a historical trailing multiple on forward profit.
    ratios = {}
    for row in panel:
        month = row["period"]
        i = month.year * 4 + (month.month - 1) // 3
        numerator = row["price"] * row["shares"] + (row["netdebt"] if gross else 0.)
        denominator = row["gross" if gross else "operating"]
        if not positive(numerator) or not positive(denominator) or i in ratios:
            raise ValueError("Invalid NVIDIA multiple history.")
        ratios[i] = numerator/denominator
    moves = [v/ratios[i-4] for i, v in ratios.items() if i-4 in ratios]
    if len(moves) < 24 or not all(i in ratios for i in range(max(ratios)-8, max(ratios))):
        raise ValueError("NVIDIA needs eight prior filings and 24 completed annual multiple changes.")
    low, _, high = quantiles(moves, n=4, method="inclusive")
    if not 0 < low < 1 < high:
        raise ValueError("NVIDIA multiple history does not support two-sided stress tests.")
    return dict(low=low, high=high, pairs=len(moves)), median(list(ratios.values())[-9:-1])


def _project(case, at):
    qs = case["funded_quarters"]
    # The generic compiler permits short paths and clamps invalid margins for
    # optional context. Here every gross margin is a required pricing input.
    if any(note.startswith("gross_margin_path") for note in case.get("forecast_adjustments", ())):
        raise ValueError("NVIDIA needs 12 explicit gross margins per case without padding or clamping.")
    due, end = _add_months(at, 12), _add_months(at, 24)
    if len(qs) != 12 or not positive(case["dcf"]["target_shares"]):
        raise ValueError("NVIDIA needs 12 quarters of funded forecasts.")
    path = []
    for q in qs:
        gm = q.get("gross_margin")
        if (not positive(gm) or gm > 1 or not positive(q.get("shares")) or not positive(q.get("revenue"))
                or not positive(q.get("operating_income")) or q["operating_income"] > q["revenue"]*gm):
            raise ValueError("Check NVIDIA forecast gross margins, operating income and diluted shares.")
        path.append(dict(end_approx=q["end_approx"], eps=q["operating_income"]*(1-TAX)/q["shares"],
                         gross=q["revenue"]*gm/1e6))
    last = date.fromisoformat(path[-1]["end_approx"])
    if (last-end).days < 180:
        raise ValueError("Insufficient growth observations beyond the second NVIDIA forecast year.")
    def total(start, stop, field="eps"):
        x = window_total(path, start, stop, field)
        if not positive(x):
            raise ValueError("Incomplete NVIDIA forward earnings or gross profit window.")
        return x
    # Compare the available post-month-24 stub to exactly the same months one year earlier.
    growth = total(end, last)/total(due, _add_months(last, -12))
    return dict(first_eps=total(at, due), eps=total(due, end),
                first_gross_profit=total(at, due, "gross"), gross_profit=total(due, end, "gross"),
                shares=case["dcf"]["target_shares"]/1e6,
                continuation_factor=growth, through=str(last))


def calculate(prices, forecast, scenarios, spot, day, at, period):
    if (not positive(spot) or forecast.ticker != "NVDA" or not forecast.content_sha256
            or not 0 <= (at-day).days <= 7 or not 0 <= (at-forecast.as_of).days <= 35):
        raise ValueError("NVIDIA needs a recent completed close and a dated forecast.")
    quotes = Quotes((d, p) for d, p in prices if d <= day)
    panel = nvidia_panel(quotes)
    if (quotes.close.get(day) != spot or not panel or panel[-1]["period"] != period
            or not panel[-1]["filed"] <= forecast.as_of or (day-panel[-1]["filed"]).days > 120):
        raise ValueError("Match the latest NVIDIA filing, post-filing close and forecast before pricing.")
    row = panel[-1]
    limits, _ = _history(panel, False)
    shocks, historical = _history(panel, True)
    cases = {name: _project(scenarios[name], at) for name in NAMES}
    base = cases["base"]
    pe = spot/base["first_eps"]
    ev = spot*row["shares"] + row["netdebt"]
    if not positive(ev):
        raise ValueError("Invalid NVIDIA enterprise value.")
    gross = ev/base["first_gross_profit"]
    trailing = ev/row["gross"]
    # Only partial recovery, constrained by the issuer's own annual multiple changes.
    gross_factors = dict(bear=shocks["low"], base=1.,
                         bull=min(shocks["high"], 1 + .5*max(0., historical/trailing - 1)))
    for name, case in cases.items():
        if case["through"] != base["through"]:
            raise ValueError("Inconsistent NVIDIA forecast windows.")
        relative = case["continuation_factor"]/base["continuation_factor"]
        case_pe = pe*min(limits["high"], max(limits["low"], relative))
        case_gp = gross*gross_factors[name]
        def gp_price(ratio):
            return (ratio*case["gross_profit"] - row["netdebt"])/case["shares"]
        case.update(pe=case_pe, gross_multiple=case_gp, net_debt=row["netdebt"],
                    primary=round(case_pe*case["eps"], 2), check=round(gp_price(case_gp), 2),
                    unchanged_pe_price=round(pe*case["eps"], 2), unchanged_gross_price=round(gp_price(gross), 2))
        if not positive(case["primary"]) or not positive(case["check"]):
            raise ValueError("Invalid NVIDIA scenario price.")
    return dict(version=MODEL, spot=spot, quote_date=str(day), period=str(period), source=row["url"],
                forecast=forecast.content_sha256, normalized_tax=TAX, opening_debt=row["netdebt"],
                opening_shares=row["shares"], filed_gross=row["gross"], pe=pe, gross_multiple=gross,
                first_eps=base["first_eps"], first_gross_profit=base["first_gross_profit"],
                trailing_gross_multiple=trailing, median_gross_multiple=historical, cases=cases,
                pe_bounds=limits, gross_bounds=shocks, history_end=str(row["date"]),
                basis="USD millions and diluted shares in millions. Both multiples use today's price on "
                      "base months 1–12, then each case's months 13–24. After-tax operating EPS includes SBC. "
                      "P/E scales with relative operating EPS growth after month 24 versus base, bounded by "
                      "quartiles of annual trailing P/E changes. EV/gross profit holds net debt fixed. Bear "
                      "uses lower-quartile compression, bull recovers half any relative trailing discount "
                      "to the prior eight filing median, capped at upper-quartile expansion. Overlapping "
                      "observations are stress assumptions. Only operating P/E sets the market target.")


async def load_market(db, f, scenarios, spot, day, at, period):
    from sqlalchemy import select
    from app.models.price import DailyPrice

    prices = (await db.execute(select(DailyPrice.date, DailyPrice.close).where(
        DailyPrice.ticker == "NVDA", DailyPrice.date <= day))).all()
    try:
        return calculate(prices, f, scenarios, spot, day, at, period)
    except (IndexError, ArithmeticError, OSError, KeyError, TypeError, StopIteration) as exc:
        raise ValueError("Cannot reconcile NVIDIA's market inputs with its forecast and filing.") from exc


def apply_prices(method, scenarios, market):
    method.update(market_model=market, multiple_basis=PRIMARY, multiple_window="Months 13–24",
                  target_basis=PRIMARY, fair_value_basis="Present equity DCF for ownership and entry")
    for name, case in scenarios.items():
        v = market["cases"][name]
        case.update(multiple_value=v["primary"], multiple_type=PRIMARY, multiple_pe=v["pe"],
                    multiple_eps=v["eps"], multiple_adjustment=None, check_price=v["check"])
