"""Read-only filing replay. Nothing here is an issued price target or an order signal."""
from __future__ import annotations

import csv
from bisect import bisect_left
from datetime import date, datetime, timedelta
from math import isfinite
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from app.fiscal_periods import consecutive


# The stored share series mixes originally reported quarters with split-restated
# comparative periods. Reviewed share units in millions, valid for 2015+ only.
# Match the individual observation, never blindly multiply an entire pre-split era.
# Bounds distinguish share classes of units, not market-cap thresholds.
SHARE_UNITS = {
    "AAPL": [(2000, 6500, 4)], "KLAC": [(90, 200, 10)], "AMZN": [(400, 600, 20)], "GOOGL": [(450, 900, 20)], "GOOG": [(450, 900, 20)],
    "ANET": [(50, 100, 16), (200, 420, 4)], "APH": [(230, 390, 4), (460, 800, 2)],
    "AVGO": [(180, 600, 10)], "FISV": [(320, 500, 2)], "FTNT": [(120, 210, 5)],
    "ISRG": [(30, 50, 9), (90, 150, 3)], "LRCX": [(100, 230, 10)],
    "MCHP": [(165, 310, 2)], "NOW": [(130, 270, 5)],
    "NVDA": [(430, 800, 40), (2000, 3000, 10)],
    "TSLA": [(110, 230, 15), (800, 1400, 3)], "TTD": [(33, 62, 10)],
}
# Positive, economically comparable denominators only.
METHODS = {
    "operatingPE": ("Operating P/E proxy", "operating", False),
    "cloudMix": ("Cloud + other sales", "mix", True),
    "parts": ("Segment sales", "basket", True), "ebitda": ("EV / EBITDA proxy", "ebitda", True),
    "forward": ("EV / forward EBITDA proxy", "forward", True),
    "sales": ("Price / sales", "sales", False), "earnings": ("Price / earnings", "ni", False),
    "book": ("Price / book", "book", False), "ocf": ("Price / operating cash flow", "cfo", False),
    "fcf": ("Price / free cash flow", "fcf", False), "evSales": ("EV / sales", "sales", True),
    "gross": ("EV / gross profit", "gross", True), "ebit": ("EV / operating income", "oi", True),
}
MARGINS = {"dcf10": .10, "dcf15": .15, "dcf20": .20}
ALPHABET_MARGINS = {"dcf25": .25, "dcf30": .30, "dcf35": .35}
NVIDIA_MARGINS = {"nvDcf30": .30, "nvDcf40": .40, "nvDcf50": .50}
LABELS = {key: v[0] for key, v in METHODS.items()} | {
    key: f"DCF · {margin:.0%} mature margin" for key, margin in (MARGINS | ALPHABET_MARGINS).items()
} | {
    key: f"Run-rate DCF · {margin:.0%} mature margin" for key, margin in NVIDIA_MARGINS.items()
} | {"nvRunPE": "Unchanged operating P/E · run rate", "nvRunSales": "Unchanged P/S · run rate",
     "flat": "Price only"}

SOFTWARE = {"MSFT": ("microsoft", "789019"), "NOW": ("servicenow", "1373715")}
TREND = {"steadyPE": ("Operating P/E", "operating", False), "steadyOCF": ("P/operating cash flow", "cfo", False),
         "steadyFCF": ("P/free cash flow", "fcf", False), "steadySales": ("EV/sales", "sales", True),
         "steadyGross": ("EV/gross profit", "gross", True)}
LABELS.update({k: f"Unchanged {label} · trailing trend" for k, (label, _, _) in TREND.items()})


def valid(x):
    return isinstance(x, (float, int)) and isfinite(x)


def positive(x):
    return valid(x) and x > 0


def shares_in_millions(ticker, qty):
    if not positive(qty) or qty < 1e6:
        return None
    qty /= 1e6
    for low, high, split in SHARE_UNITS.get(ticker, []):
        if low <= qty <= high:
            return qty * split
    return qty


def anniversary(d, years):
    return d.replace(year=d.year + years, day=28 if (d.month, d.day) == (2, 29) else d.day)


class Quotes:
    def __init__(self, prices):
        self.close = {d: float(p) for d, p in prices if positive(p)}
        self.days = sorted(self.close)

    def at(self, start):
        i = bisect_left(self.days, start)
        if i < len(self.days) and (self.days[i] - start).days <= 6:
            return self.days[i]
        return None


def total(rows, key):
    vals = [getattr(q, key) for q in rows]
    if all(map(valid, vals)):
        return sum(vals) / 1e6
    return None


def usable_revenue(rows):
    # Spliced annual and YTD concepts can leave a negative Q4 or even revenue
    # below gross profit. Do not fit a sales multiple to the resulting tiny TTM.
    return all(positive(q.revenue) and (not valid(q.gross_profit) or q.gross_profit <= q.revenue)
               for q in rows)


def suspect_units(rows):
    # Issued shares can include treasury stock. Compare *raw*, same-quarter
    # units before normalizing splits. Ignore rounded near-zero EPS and an
    # isolated mismatch such as one restated quarter or preferred dividend.
    ratios = []
    for q in rows:
        eps = getattr(q, "eps", None)
        if (positive(q.shares_outstanding) and valid(q.net_income) and valid(eps)
                and abs(eps) >= .10 and q.net_income * eps > 0):
            ratios.append(q.net_income / eps / q.shares_outstanding)
    return sum(x < .80 for x in ratios) >= 2 or sum(x > 1.25 for x in ratios) >= 2


def ordinary_panel(ticker, rows, quotes):
    """Quarterly local statements are in dollars. Panel values are USD millions."""
    result = []
    for i, q in enumerate(rows):
        if i < 3 or q.period_end_date.year < 2015:
            continue
        recent = rows[i-3:i+1]
        if not consecutive(recent[::-1]) or any(
            not r.filed_date or not 0 < (r.filed_date - r.period_end_date).days <= 180
            for r in recent
        ):
            continue
        # A late prior filing cannot move an older period into the future sample.
        if any(r.filed_date >= q.filed_date for r in recent[:-1]):
            continue
        d = quotes.at(q.filed_date + timedelta(days=1))
        if not d or (result and d <= result[-1]["date"]):
            continue
        shares = shares_in_millions(ticker, q.shares_outstanding)
        # An early TTD pre-listing observation has no comparable share unit.
        if suspect_units(recent) or (shares and ticker == "TTD" and shares < 100):
            shares = None
        sales = total(recent, "revenue") if usable_revenue(recent) else None
        debt = cash = None
        if valid(q.total_debt) and valid(q.cash_and_equivalents):
            debt, cash = q.total_debt, q.cash_and_equivalents
        yoy = None
        if i >= 7 and positive(sales) and consecutive(rows[i-7:i+1][::-1]):
            past = rows[i-7:i-3]
            prev = total(past, "revenue")
            if (positive(prev) and usable_revenue(past) and all(
                    r.filed_date and r.period_end_date < r.filed_date < q.filed_date for r in past)):
                yoy = sales / prev - 1
        result.append(dict(period=q.period_end_date, filed=q.filed_date, date=d,
                           price=quotes.close[d], sales=sales, yoy=yoy, shares=shares,
                           ni=total(recent, "net_income"), oi=total(recent, "operating_income"),
                           gross=total(recent, "gross_profit") if sales else None, cfo=total(recent, "operating_cash_flow"),
                           fcf=total(recent, "free_cash_flow"),
                           netdebt=(debt-cash)/1e6 if debt is not None and min(debt, cash) >= 0 else None,
                           book=q.total_equity/1e6 if valid(q.total_equity) else None))
    return result


def software_panel(ticker, quotes):
    """Dollar flows and diluted shares in millions, each known at its own filing."""
    company, cik = SOFTWARE[ticker]
    result, past = [], {}
    with Path(__file__).with_name(company + "_filings.csv").open() as src:
        for record in csv.DictReader(src):
            filed = date.fromisoformat(record["filed"])
            if not quotes.days or filed >= quotes.days[-1]:
                break
            period = date.fromisoformat(record["period"])
            url = record["url"]
            r = {k: float(record[k]) for k in ("shares", "sales", "oi", "ni", "cfo", "capex", "gross", "netdebt")}
            if (not period < filed or period.month not in (3, 6, 9, 12)
                    or not url.startswith(f"https://www.sec.gov/Archives/edgar/data/{cik}/")
                    or not all(valid(x) for x in r.values()) or r["capex"] < 0
                    or not 0 < r["gross"] <= r["sales"] or r["oi"] > r["gross"]
                    or not (500 < r["shares"] < 1500 if ticker == "NOW" else 6000 < r["shares"] < 9500)
                    or (past and (period <= max(past) or filed <= past[max(past)]["filed"]))):
                raise ValueError(f"Inconsistent {ticker} filing history")
            r.update(period=period, filed=filed, url=url, fcf=r["cfo"]-r["capex"],
                     operating=r["oi"]*.8, software=ticker)
            prior = past.get(anniversary(period, -1))
            past[period] = r
            d = quotes.at(filed + timedelta(days=1))
            if not d:
                continue
            trend = {field: r[field]/prior[field] for _, field, _ in TREND.values()
                     if prior and positive(prior[field]) and positive(r[field])}
            result.append(dict(**r, date=d, price=quotes.close[d], trends=trend,
                               yoy=trend["sales"]-1 if "sales" in trend else None))
    return result


def nvidia_panel(quotes):
    """Original NVIDIA filings, in millions of USD and split-adjusted diluted shares."""
    from .nvidia import TAX

    result = []
    previous = date(2015, 10, 25)  # Quarter preceding the first 10-K in the series.
    with Path(__file__).with_name("nvidia_filings.csv").open() as src:
        for record in csv.DictReader(src):
            filed = date.fromisoformat(record.pop("filed"))
            if not quotes.days or filed >= quotes.days[-1]:
                break
            period = date.fromisoformat(record.pop("period"))
            url = record.pop("url")
            days = (period - previous).days
            # A missing close must never lengthen the following fiscal quarter.
            previous = period
            d = quotes.at(filed + timedelta(days=1))
            if not d:
                continue
            r = {k: float(v) if v else None for k, v in record.items()}
            if (days not in (91, 98) or not period < filed < d
                    or not url.startswith("https://www.sec.gov/Archives/edgar/data/1045810/")
                    or not all(valid(x) for x in r.values())
                    or not 21000 < r["shares"] < 28000
                    or not 0 < r["oi"] <= r["gross"] <= r["sales"]
                    or not 0 < r["q_oi"] <= r["q_sales"] <= r["sales"] or r["capex"] < 0
                    or (result and d <= result[-1]["date"])):
                raise ValueError("Inconsistent NVIDIA filing history")
            # Apply the identical normalized tax rate to both periods. It cancels
            # in the constant-multiple forecast and excludes equity portfolio gains.
            run_sales = r["q_sales"] * 364 / days
            result.append(dict(**r, date=d, period=period, filed=filed, url=url, price=quotes.close[d],
                               fcf=r["cfo"] - r["capex"], operating=r["oi"] * (1 - TAX),
                               quarter_days=days, run_operating=r["q_oi"] * (1 - TAX) * 364 / days,
                               run_sales=run_sales, run_growth=run_sales / r["sales"] - 1))
    return result


def alphabet_panel(quotes):
    """GOOGL post-filing closes with all classes in Class A equivalent split units."""
    result = []
    with Path(__file__).with_name("alphabet_filings.csv").open() as src:
        for record in csv.DictReader(src):
            period = date.fromisoformat(record.pop("period"))
            filed = date.fromisoformat(record.pop("filed"))
            url = record.pop("url")
            d = quotes.at(filed + timedelta(days=1))
            if not d:
                continue
            r = {k: float(v) if v else None for k, v in record.items()}
            if (not all(positive(r[k]) for k in ("shares", "sales", "oi", "cfo", "da"))
                    or not 9000 <= r["shares"] <= 16000 or not period < filed < d
                    or r["netdebt"] != r["long_debt"] + r["short_debt"] + r["preferred"] - r["liquid"]
                    or r["fcf"] != r["cfo"] - r["capex"]
                    or (result and (period <= result[-1]["period"] or d <= result[-1]["date"]))):
                raise ValueError("Inconsistent Alphabet filing history")
            r["operating"] = r["oi"] * .79
            r["ebitda"] = r["oi"] + r["da"]
            if positive(r["cloud"]):
                r["mix"] = r["sales"] + .25*r["cloud"]
            result.append(dict(**r, price=quotes.close[d], date=d, period=period, filed=filed, url=url))
    return result


def amazon_panel(quotes):
    """Original accession-specific figures include marketable securities and reported D&A."""
    result = []
    with Path(__file__).with_name("amazon_filings.csv").open() as src:
        for record in csv.DictReader(src):
            period = date.fromisoformat(record.pop("period"))
            filed = date.fromisoformat(record.pop("filed"))
            url = record.pop("url")
            r = {k: float(v) if v else None for k, v in record.items()}
            d = quotes.at(filed + timedelta(days=1))
            if r["anchor_cap"] and quotes.days and filed < quotes.days[-1]:
                # These four earlier observations only initialize calibration.
                d = filed + timedelta(days=3)  # Friday filings, Monday closes
                if d > quotes.days[-1]:
                    continue
                price = r["anchor_cap"] / r["shares"]
            elif d:
                price = quotes.close[d]
            else:
                continue
            r["forward"] = (r["oi"] + r["da"]) * (1+r["yoy"]) if valid(r["yoy"]) else None
            residual = r["sales"] - r["aws"] - r["other"]
            result.append(dict(**r, price=price, date=d, period=period, filed=filed, url=url,
                               basket=8*r["aws"] + 4*r["other"] + 1.8*residual, ebitda=r["oi"]+r["da"]))
    return result


def value_dcf(r, margin, rate=.09, growth=None, capital=2.):
    """10-year FCFF fade. Return values today and one year forward (ex year-one cash)."""
    sales = r["sales"]
    start = r["oi"] / sales
    trend = r["yoy"] if growth is None else growth
    value = 0.
    for t in range(1, 11):
        delta = sales * (trend + (.03 - trend) * (t - 1) / 9)
        sales += delta
        cash = sales * (start + (margin - start) * t / 10) * .75 - delta / capital
        if t == 1:
            first = cash
        value += cash / (1 + rate)**t
    value += sales * (1.03 * margin * .75 - .03/capital) / (rate - .03) / (1 + rate)**10
    return [(v - r["netdebt"]) / r["shares"] for v in (value, value * (1+rate) - first)]


def multiple(sample, key):
    _, metric, enterprise = METHODS[key]
    ratios = []
    for row in sample:
        net = row.get("netdebt") if enterprise else 0
        if positive(row.get(metric)) and valid(net) and positive(row["shares"]):
            ev = row["price"] * row["shares"] + net
            if ev > 0:
                ratios.append(ev / row[metric])
    return median(ratios) if len(ratios) >= 4 else None


def estimates(r, sample, financial=False):
    out = {}
    if not positive(r["shares"]):
        return out
    nvidia = "run_growth" in r
    trend = r.get("run_growth") if nvidia else r.get("yoy")
    # A constant multiple has no independent contemporaneous estimate. Project
    # each denominator by its own last filed annual change, without future data.
    for key, (_, field, enterprise) in TREND.items():
        factor = r.get("trends", {}).get(field)
        if positive(factor):
            debt = r["netdebt"] if enterprise else 0
            ev = r["price"] * r["shares"] + debt
            out[key] = [None, (ev * factor - debt) / r["shares"]]
    if nvidia and not financial and positive(r["price"]):
        # These two hypotheses use the starting close. A same-day estimate
        # would be circular. Hold shares and the observed multiple constant.
        for key, field in (("nvRunPE", "operating"), ("nvRunSales", "sales")):
            forward = r.get("run_" + field)
            if positive(forward) and positive(r.get(field)):
                out[key] = [None, r["price"] * forward / r[field]]
    for key, (_, metric, enterprise) in METHODS.items():
        if financial and key not in ("book", "earnings"):
            continue
        net = r.get("netdebt") if enterprise else 0
        if not positive(r.get(metric)) or not valid(net):
            continue
        mult = multiple(sample, key)
        if not mult:
            continue
        fit = mult * r[metric]
        growth = trend
        # Book is a balance, so hold constant. Do not project financial earnings from sales.
        if key == "book" or financial:
            growth = 0
        out[key] = [(fit - net) / r["shares"],
                    (fit * (1+growth) - net) / r["shares"] if valid(growth) and -1 < growth <= 1 else None]
    if (not financial and positive(r["sales"]) and valid(r["netdebt"]) and valid(r["oi"])
            and valid(trend) and -.5 <= trend <= 1 and abs(r["oi"]) <= r["sales"]):
        margins = (MARGINS | ALPHABET_MARGINS) if "operating" in r else MARGINS
        if nvidia:
            margins = NVIDIA_MARGINS
        for key, margin in margins.items():
            out[key] = value_dcf(r, margin, growth=trend)
    return {k: [v if positive(v) else None for v in pair] for k, pair in out.items() if any(map(positive, pair))}


def evaluate(panel, quotes, window, financial=False):
    """Training excludes the priced quarter. Outcomes enter only after estimates are fixed."""
    points = []
    start = 0
    # Do not carry a multiple through a share-unit break or major recapitalization.
    last_shares = None
    for i, r in enumerate(panel):
        if positive(r["shares"]):
            if last_shares and not .59 < r["shares"]/last_shares < 1.70:
                start = i
            last_shares = r["shares"]
        if i < 4 or r["date"].year < 2017:
            continue
        if window and "operating" in r and i < window:
            continue
        if window:
            prior = panel[max(start, i-window):i]
        else:
            if i < 7:
                continue
            prior = [] if start else panel[:7]
        # Never pass future observations into the reconstruction, even for sparse data.
        assert not prior or prior[-1]["date"] < r["date"]
        models = estimates(r, prior, financial)
        if "operating" in r:
            # Score the shorter Cloud history only after a full comparison window.
            if any(not positive(p.get("mix")) for p in prior):
                models.pop("cloudMix", None)
        models["flat"] = [panel[i-1]["price"], r["price"]]
        targets = [anniversary(r["date"], y) for y in (1, 2, 3)]
        dates = [quotes.at(target) for target in targets]
        points.append(dict(date=r["date"], filed=r["filed"], period=r["period"], url=r.get("url"),
                           price=r["price"], models=models, targetDate=targets[0], dates=dates,
                           outcomes=[quotes.close.get(d) for d in dates]))
    return points


def report(stock, rows, prices, window=8, forecast=None, target=None):
    from .amazon_lenses import amazon_cases

    if window not in (0, 4, 8, 12):
        raise ValueError("Choose an available calibration window.")
    quotes = Quotes(prices)
    ticker = stock.ticker
    latest = quotes.days[-1] if quotes.days else None
    # NVDA's quarter run rates and liquid assets require the dated issuer
    # supplement. Never extend them with an incompatible local denominator.
    panel = (software_panel(ticker, quotes) if ticker in SOFTWARE else
             nvidia_panel(quotes) if ticker == "NVDA" else
             ordinary_panel(ticker, sorted(rows, key=lambda r: r.period_end_date), quotes))
    special = None
    amazon_through = None
    if ticker == "GOOGL" and latest:
        exact = alphabet_panel(quotes)
        if exact:
            panel = exact + [dict(r, netdebt=None) for r in panel if r["period"] > exact[-1]["period"]]
    if ticker == "AMZN" and latest:
        exact = amazon_panel(quotes)
        if exact:
            amazon_through = exact[-1]["period"]
            # Later local filings can extend the series. Never splice an incomplete
            # balance-sheet bridge into the original Amazon enterprise multiples.
            later = [dict(r, netdebt=None) for r in panel if r["period"] > amazon_through]
            panel = exact + later
            if not later and all(q.period_end_date <= amazon_through for q in rows):
                special = amazon_cases(exact, forecast, target, quotes.close[latest], latest, window)
    financial = stock.archetype in ("financial", "bank", "reit") or stock.sector in (
        "Financial Services", "Financials", "Real Estate")
    points = evaluate(panel, quotes, window, financial)
    labels = {key: title for key, title in LABELS.items() if any(key in p["models"] for p in points)}
    # Keep a price-only view even if the stock is an ETF or too recently listed.
    explanation = None
    if not latest:
        explanation = "No stored closing prices."
    elif not rows and not panel:
        explanation = "No company filings in the local history. A fund needs a holdings-based analysis."
    elif not panel:
        explanation = ("The statements have no reliable publication dates." if not any(q.filed_date for q in rows)
                       else "Four consecutive filed quarters and a nearby post-filing price are required.")
    elif not points or not (set(labels) - {"flat"}):
        explanation = "Too few comparable filing dates or usable denominators for this window."
    fallback = []
    if explanation and latest:
        month_end = {(d.year, d.month): d for d in quotes.days if d.year >= 2015}
        fallback = [dict(date=d, price=quotes.close[d]) for d in month_end.values()]
    # Market context is separate from the matched outcomes used for scoring.
    closes = [] if explanation else [
        dict(date=d, price=quotes.close[d]) for d in quotes.days if d >= points[0]["date"]
    ]
    missing_shares = sum(not positive(x["shares"]) for x in panel)
    missing_sales = sum(not positive(x["sales"]) for x in panel)
    return dict(ticker=ticker, window=window, latest=latest, labels=labels, points=points,
                today=datetime.now(ZoneInfo("America/New_York")).date(), closes=closes,
                missingShares=missing_shares, missingSales=missing_sales,
                first=quotes.days[0] if latest else None, fallback=fallback, reason=explanation,
                amazon=special, amazonThrough=amazon_through, financial=financial,
                lastStatement=max((x.period_end_date for x in rows), default=None))
