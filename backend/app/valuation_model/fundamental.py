"""A forward enterprise multiple from operating economics, with no equity quote input.

All dollar amounts and share counts are in millions except the final per-share value.
This is a separate base-case estimate. It never sets scenario weights or actions.
"""
import csv
from dataclasses import dataclass
from datetime import date
from math import isfinite
from pathlib import Path
from statistics import median

from app.forecast.model import _add_months
from .economics import number, window_total


VERSION = "fundamental-1"
STABLE = .03


@dataclass(frozen=True)
class Policy:
    file: str
    cik: str
    model: str
    tax: float
    hurdle: float
    years: int
    reason: str


# Nominal USD enterprise hurdles and fade lengths are declared assumptions.
# No regression beta, market-cap weights, quote-implied rate or analyst odds.
POLICIES = {
    "MSFT": Policy("microsoft", "789019", "msft-operating-1", .20, .09, 9,
                   "Recurring enterprise contracts support a longer runway. Data center utilization is uncertain."),
    "NOW": Policy("servicenow", "1373715", "now-cash-1", .20, .10, 9,
                  "Renewals support growth. Integrating acquisitions and sustaining margins add risk."),
    "NVDA": Policy("nvidia", "1045810", "nvda-operating-2", .17, .11, 6,
                   "Customer concentration and hardware cycles shorten the assumed growth runway."),
    "AMZN": Policy("amazon", "1018724", "amzn-segments-1", .21, .10, 8,
                   "Retail margins and the return on new cloud capacity are sensitive to demand."),
    "GOOGL": Policy("alphabet", "1652044", "googl-operating-1", .21, .095, 8,
                    "Search economics and returns on new computing capacity remain uncertain."),
}


@dataclass(frozen=True)
class Filing:
    period: date
    filed: date
    url: str
    sales: float
    operating: float
    shares: float
    debt: float
    equity: float

    @property
    def capital(self):
        return self.equity + self.debt


class Unsupported(ValueError):
    """A reason safe to show on the company page."""


def _filings(policy, statements, cutoff):
    """Join split-normalized filing rows to matching EDGAR book equity, never to quotes."""
    if not statements:
        raise Unsupported("Missing filed balance sheets.")
    book = {s.period_end_date: s for s in statements}
    with Path(__file__).with_name(policy.file + "_filings.csv").open() as stream:
        rows = [r for r in csv.DictReader(stream) if date.fromisoformat(r["filed"]) <= cutoff][-21:]
    out = []
    for r in rows:
        period, filed = date.fromisoformat(r["period"]), date.fromisoformat(r["filed"])
        s = book.get(period)
        if (s is None or s.source != "edgar" or s.filed_date != filed or not period < filed
                or not r["url"].startswith(f"https://www.sec.gov/Archives/edgar/data/{policy.cik}/")
                or (out and (not 75 <= (period - out[-1].period).days <= 105 or filed <= out[-1].filed))):
            raise Unsupported("Match the last 21 quarters to their original filing dates.")
        amounts = [float(r[k]) for k in ("sales", "oi", "shares", "netdebt")] + [s.total_equity / 1e6]
        if (not all(isfinite(n) for n in amounts) or min(amounts[0], amounts[2], amounts[4]) <= 0
                or amounts[1] > amounts[0]):
            raise Unsupported("Check the filed sales, profit and capital units.")
        out.append(Filing(period, filed, r["url"], *amounts))
    if len(out) != 21 or out[-1].period != max(book) or (cutoff - out[-1].filed).days > 120:
        raise Unsupported("Refresh the dated filing series before using this estimate.")
    return out


def _history(rows, growth, margin, tax):
    """Use four previously filed operating environments closest to the year-two plan."""
    periods = []
    for i in range(12, 21):
        end, start = rows[i], rows[i-12]
        capital = end.capital - start.capital
        change = end.sales - start.sales
        if min(start.capital, end.capital, capital, change) <= 0:
            if i == 20:
                raise Unsupported("Latest three-year incremental capital efficiency is undefined.")
            continue
        g, m = end.sales / rows[i-4].sales - 1, end.operating / end.sales
        periods.append(dict(period=str(end.period), growth=g, margin=m,
                            sales_to_capital=change / capital,
                            marginal_return=(end.operating - start.operating) * (1-tax) / capital,
                            distance=(g-growth)**2 + (m-margin)**2))
    if len(periods) < 5:
        raise Unsupported("Fewer than four comparable windows have positive incremental capital and sales.")
    latest = periods.pop()
    closest = sorted(periods, key=lambda p: p["distance"])[:4]
    return dict(history_periods=[r["period"] for r in closest],
                history_margin=median(r["margin"] for r in closest),
                history_growth=median(r["growth"] for r in closest),
                sales_to_capital=median(r["sales_to_capital"] for r in [latest, *closest]),
                latest_return=latest["marginal_return"], observations=[latest, *closest])


def _enterprise(second, margin, growth, efficiency, mature_margin, policy, rate):
    """Value at month 12. First discounted flow covers months 13–24.

    Charge for the capital needed to generate next year's incremental sales.
    Risk stresses hold the operating and reinvestment path constant.
    """
    sales, pv = second, 0.
    for year in range(1, policy.years + 1):
        fraction = (year - 1) / (policy.years - 1)
        next_growth = growth + fraction * (STABLE - growth)
        after_tax = (margin + fraction * (mature_margin - margin)) * (1 - policy.tax)
        # Fade invested dollars per incremental sales dollar to the steady ratio.
        capital_cost = (1-fraction) / efficiency + fraction * after_tax / policy.hurdle
        cash = sales * (after_tax - next_growth * capital_cost)
        pv += cash / (1 + rate)**year
        sales *= 1 + next_growth
    terminal_cash = sales * after_tax * (1 - STABLE / policy.hurdle)
    terminal = terminal_cash / (rate - STABLE) / (1 + rate)**policy.years
    return pv + terminal, terminal


def calculate(ticker, at, quarters, rows):
    """Price-free kernel. Only the first two calendar years of operations are needed."""
    policy = POLICIES[ticker]
    due, end = _add_months(at, 12), _add_months(at, 24)
    last = rows[-1]
    if (len(quarters) != 12 or not 75 <= (date.fromisoformat(quarters[0]["end_approx"])-last.period).days <= 105
            or any(not 0 < q["operating_income"] <= q["revenue"] for q in quarters)):
        raise Unsupported("A matched positive operating forecast is required.")
    first = window_total(quarters, at, due, "revenue")
    second = window_total(quarters, due, end, "revenue")
    first_profit = window_total(quarters, at, due, "operating_income")
    profit = window_total(quarters, due, end, "operating_income")
    if not all(number(v) and v > 0 for v in (first, second, first_profit, profit)) or second <= first:
        raise Unsupported("This model requires two complete years and growing sales.")
    first, second, profit = first/1e6, second/1e6, profit/1e6
    growth, margin = second / first - 1, profit / second
    history = _history(rows, growth, margin, policy.tax)
    start = min(growth, history["history_growth"], .25)
    if start <= 0 or history["history_margin"] <= 0:
        raise Unsupported("Historical growth and operating margins do not support this model.")
    efficiency = history["sales_to_capital"]
    nopat = profit * (1 - policy.tax)

    # Bridge the period between the filing and the target. Distribute positive
    # year-one free cash at year-end. A shortfall increases net debt dollar for dollar.
    first_cash = first_profit / 1e6 * (1 - policy.tax) - (second - first) / efficiency
    debt = last.debt + max(0, -first_cash)

    def estimate(rate):
        return _enterprise(second, margin, start, efficiency, history["history_margin"], policy, rate)

    def price(ev):
        return round((ev - debt) / last.shares, 2)

    enterprise, terminal = estimate(policy.hurdle)
    value = price(enterprise)
    low, high = (price(estimate(policy.hurdle + shift)[0]) for shift in (.01, -.01))
    if not (0 < low <= value <= high and isfinite(high)):
        raise Unsupported("The sensitivity does not support a positive ordered equity range.")
    # Compare like with like against the observed change in NOPAT per dollar
    # invested. The first transition includes the change in operating margin.
    next_margin = margin + (history["history_margin"] - margin) / (policy.years - 1)
    new_capital = second * start / efficiency
    next_nopat = second * (1 + start) * next_margin * (1 - policy.tax)
    result = dict(version=VERSION, status="ready", ticker=ticker, as_of=str(at), target_date=str(due),
                period=str(last.period), source=last.url, filed=str(last.filed), value=value, low=low, high=high,
                multiple=enterprise / nopat, nopat=nopat, net_debt=debt, shares=last.shares,
                opening_debt=last.debt, first_cash=first_cash,
                revenue_growth=growth, operating_margin=margin, tax_rate=policy.tax, discount_rate=policy.hurdle,
                terminal_growth=STABLE, fade_years=policy.years, risk_reason=policy.reason,
                incremental_return=(next_nopat - nopat) / new_capital, terminal_share=terminal/enterprise,
                first_sales=first, second_sales=second, starting_growth=start, **history)
    if any(not isfinite(v) for record in [result, *history["observations"]]
           for v in record.values() if isinstance(v, float)):
        raise Unsupported("Recheck the forecast and units before comparing values.")
    return result


def build(ticker, at, forecast, statements):
    """Generate the independent result before the target engine reads a quote."""
    try:
        if (not forecast or forecast.ticker != ticker or not forecast.content_sha256
                or not 0 <= (at - forecast.as_of).days <= 35):
            raise Unsupported("A recent versioned operating forecast is required.")
        rows = _filings(POLICIES[ticker], statements, forecast.as_of)
        quarters = [{k: q[k] for k in ("end_approx", "revenue", "operating_income")}
                    for q in forecast.projections["base"]["quarters"]]
        result = calculate(ticker, at, quarters, rows)
        return dict(result, forecast_id=forecast.id, forecast_hash=forecast.content_sha256,
                    reconstructed=False)
    except Unsupported as exc:
        return dict(status="unavailable", reason=str(exc))
    except (ArithmeticError, AttributeError, KeyError, OSError, IndexError, TypeError, ValueError, csv.Error):
        # An incomplete research check must never change an otherwise valid decision.
        return dict(status="unavailable", reason="Check the operating forecast and five years of matched filing data.")


def comparison(result, quote):
    """First point where the estimate sees the quote. Keep the sealed result unchanged."""
    if result.get("status") != "ready":
        return result
    if not (number(quote) and quote > 0):
        return dict(status="unavailable", reason="Missing dated comparison price.")
    return dict(result, upside=result["value"] / quote - 1)


def matches(ticker, target, result):
    method = target.get("method") or {}
    model = method.get("market_model") or {}
    packet = method.get("scenario_packet") or {}
    if not isinstance(result, dict) or result.get("status") != "ready":
        return False
    fields = ("low", "value", "high", "shares", "nopat", "multiple", "net_debt", "opening_debt", "first_cash")
    if any(number(result.get(k)) is None for k in fields):
        return False
    if (not 0 < result["low"] <= result["value"] <= result["high"]
            or min(result["shares"], result["multiple"], result["nopat"]) <= 0
            or abs((result["multiple"] * result["nopat"] - result["net_debt"]) / result["shares"]
                   - result["value"]) > .00501):
        return False
    return (ticker in POLICIES and method.get("status") == "ready"
            and model.get("version") == POLICIES[ticker].model
            and not model.get("capital_conflict") and target.get("horizon_months") == 12
            and result.get("ticker") == ticker and result.get("version") == VERSION
            and result.get("as_of") == target.get("as_of") and result.get("target_date") == method.get("target_date")
            and result.get("period") == method.get("financial_end") == model.get("period")
            and result.get("source") == model.get("source")
            and result.get("forecast_id") == packet.get("forecast_id")
            and result.get("forecast_hash") == model.get("forecast")
            and result["opening_debt"] == model.get("opening_debt")
            and result["net_debt"] == result["opening_debt"] + max(0, -result["first_cash"])
            # Early Amazon and Alphabet receipts record only future funded shares.
            and (("opening_shares" not in model and ticker in {"AMZN", "GOOGL"})
                 or result["shares"] == model.get("opening_shares")))


async def display(db, ticker, target, decision_day):
    """Legacy live preview only. It cannot be scored as an issued estimate."""
    from sqlalchemy import select
    from app.models.forecast import Forecast
    from app.models.financial import Financial

    method = target.get("method") or {}
    market = method.get("market_model") or {}
    if ticker not in POLICIES or market.get("version") != POLICIES[ticker].model:
        return None
    if (method.get("status") != "ready" or str(decision_day) != target.get("as_of")
            or market.get("capital_conflict") or not target.get("price_target")):
        return dict(status="unavailable", reason="Resolve the underlying House review before comparing values.")
    result = method.get("fundamental_value")
    if result is None:
        forecast_id = (method.get("scenario_packet") or {}).get("forecast_id")
        if type(forecast_id) is not int:
            return dict(status="unavailable", reason="Missing dated operating forecast.")
        forecast = await db.get(Forecast, forecast_id)
        statements = (await db.scalars(select(Financial).where(Financial.ticker == ticker,
            Financial.period_end_date <= decision_day).order_by(Financial.period_end_date.desc()).limit(24))).all()
        result = dict(build(ticker, decision_day, forecast, statements), reconstructed=True)
    if isinstance(result, dict) and result.get("status") == "unavailable":
        return result
    if not matches(ticker, target, result):
        return dict(status="unavailable", reason="Filing or forecast does not match the House report.")
    return comparison(result, target.get("price_at"))
