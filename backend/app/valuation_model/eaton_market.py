"""Eaton market pricing conditional on cash conversion, spending and acquisition debt."""
from datetime import date, timedelta
from math import isclose
from statistics import mean, median, quantiles

from app.forecast.model import _add_months
from .economics import window_total
from .model_replay import Quotes, positive, total

MODEL = "etn-cycle-2"
LEGACY = "etn-cash-1"
PRIMARY = "Price / operating cash flow"
CHECK = "EV / gross profit"
PERIOD = date(2026, 9, 30)
FILED = date(2026, 11, 3)
STATEMENT = "https://www.sec.gov/Archives/edgar/data/1551182/000155118226000040/etn-20260930.htm"
GUIDE = ("https://www.eaton.com/content/dam/eaton/company/investor-relations/quarterly-earnings/"
         "filings/2026/q3/q3-2026-analyst-presentation.pdf#page=18")
# Mobility sales as a fraction of Jan–Sep consolidated sales (Q3 10-Q, segment note).
MOBILITY = 2460 / 24929
# Q1 2021 lacks comparable opening cash in the quarterly series. Start with Q2 2021.
OBSERVATIONS = 22


def guidance(history):
    ytd = history[:3]
    if ([r["end"] for r in ytd] != ["2026-09-30", "2026-06-30", "2026-03-31"]
            or any(date.fromisoformat(r["filed"]) > FILED for r in ytd)
            or sum(r["revenue"] for r in ytd) != 24929e6):
        raise ValueError("Review Eaton's fiscal dates and YTD sales before applying guidance.")
    result = {}
    # Preserve the separate capex line. Subtracting rounded FCF guidance from
    # rounded CFO guidance would understate the annual budget by $50 million.
    for key, label, low, high, actual in (
        ("operating_cash_margin", "Operating cash flow", 5e9, 5.4e9, 2943e6),
        ("capex_margin", "Capital expenditures for property, plant and equipment", 1.15e9, 1.15e9, 721e6),
    ):
        if sum(r[key] for r in ytd) != actual:
            raise ValueError(f"Eaton YTD {label} changed. Verify the new cash bridge.")
        annual = (low + high) / 2
        result[key] = dict(date=str(FILED), source=GUIDE if key == "capex_margin" else GUIDE.replace("#page=18", "#page=14"),
                           quote=label, year=2026, low=low,
                           high=high, annual=annual, ytd=actual, remaining=annual-actual, quarters=1)
    return result


def qualify(budget, latest, day, at):
    if (latest.ticker != "ETN" or latest.period_end_date != PERIOD or latest.filed_date != FILED
            or not FILED < day <= at <= date(2027, 2, 15) or budget["next_quarter"] != 4):
        raise ValueError("Refresh Eaton guidance and the Mobility transaction basis before pricing.")
    guide = guidance(budget["history"])
    for key, item in budget["guidance"].items():
        if any(item[k] != guide[key][k] for k in ("low", "high", "date", "year", "ytd")):
            raise ValueError("Conflicting Eaton cash guidance. Review the filing.")
    budget["guidance"] = guide


def _panel(fins, quotes):
    """One raw close strictly after each four-quarter block became public."""
    if len(fins) != OBSERVATIONS + 3:
        raise ValueError("Incomplete Eaton financial history.")
    for i, q in enumerate(fins):
        end = q.period_end_date
        if (q.ticker != "ETN" or q.source != "edgar" or not q.filed_date or end >= q.filed_date
                or end != _add_months(PERIOD + timedelta(days=1), -3*i) - timedelta(days=1)
                or q.period != f"Q{end.month//3} FY{end.year}"
                or not positive(q.revenue) or not 0 < q.gross_profit < q.revenue
                or not positive(q.shares_outstanding)
                or i and not .9 <= q.shares_outstanding/fins[i-1].shares_outstanding <= 1.1):
            raise ValueError("Inconsistent Eaton quarterly data or share units.")
    rows = []
    for i in reversed(range(OBSERVATIONS)):
        window = fins[i:i+4]
        q = window[0]
        day = quotes.at(max(r.filed_date for r in window) + timedelta(days=1))
        if (not day or rows and day <= rows[-1]["date"]
                or not positive(q.total_debt) or not positive(q.cash_and_equivalents)):
            raise ValueError("Missing Eaton post-filing price, debt or cash.")
        shares = q.shares_outstanding / 1e6
        debt = (q.total_debt - q.cash_and_equivalents) / 1e6
        sales, gross, cash, earnings = (total(window, k) for k in
                                         ("revenue", "gross_profit", "operating_cash_flow", "net_income"))
        if not all(positive(x) and x <= sales for x in (cash, gross, earnings)):
            raise ValueError("Invalid Eaton trailing metrics.")
        equity = quotes.close[day] * shares
        rows.append(dict(date=day, price=quotes.close[day], shares=shares, debt=debt, sales=sales,
                         cash=equity/cash, gross=(equity+debt)/gross, pe=equity/earnings,
                         cfo=cash, profit=gross, fcf=total(window, "free_cash_flow")))
    return rows


def _comparison(rows, quotes, *, annual=False):
    """Common realized closes. Annual diagnostic uses filings observed through the origin."""
    errors = {key: [] for key in ("cash", "gross", "pe", "flat")}
    dates = []
    for i in range(2 if annual else 8, len(rows)):
        now = rows[i]
        start = date.fromisoformat(now["date"]) if annual else now["date"]
        due = _add_months(start, 12)
        if due > quotes.days[-1]:
            break
        maturity = quotes.at(due)
        if not maturity:
            raise ValueError("Missing matched Eaton anniversary close.")
        dates.append([str(now["date"]), str(maturity)])
        outcome = quotes.close[maturity]
        growth = now["sales"] / rows[i-(1 if annual else 4)]["sales"]
        history = rows[:i+1] if annual else rows[i-8:i]
        for key in errors:
            forecast = now["price"]
            if key != "flat":
                multiple = median(r[key] for r in history)
                debt = now["debt"]/now["shares"] if key == "gross" else 0.
                forecast = (forecast + debt) / now[key] * growth * multiple - debt
            errors[key].append(forecast / outcome - 1)
    convention = ("expanding median through each 10-K close with at least three filings"
                  if annual else "median of eight earlier quarterly filing closes")
    return dict(dates=dates, count=len(dates),
                errors={k: dict(mape=mean(map(abs, v)), bias=mean(v)) for k, v in errors.items()},
                basis="Reconstructed overlapping 12-month comparisons. Trend each trailing metric by "
                      "trailing sales growth, hold shares and net debt fixed and use the "
                      f"{convention}. First close on or after anniversary. Restatements possible. "
                      "Descriptive only, distinct from issued House forecasts.")


# Use original annual statements for the older years. Aggregating local
# quarterly tags would give negative FY2016 sales and omit pre-2021 debt.
ANNUALS = (
    # SEC filing date, document, sales, cost of sales, CFO, attributable net income,
    # annual diluted shares, short debt, current long debt, long debt, cash ($M / M).
    ("2017-02-22", "000155118217000014/etn12312016form10-k.htm", 19747, 13400, 2552, 1922, 456.5, 14, 1552, 6711, 543),
    ("2018-02-28", "000155118218000074/etn12312017form10-k.htm", 20404, 13756, 2666, 2985, 447.0, 6, 578, 7167, 561),
    ("2019-02-27", "000155118219000045/etn12312018form10-k.htm", 21609, 14511, 2658, 2145, 436.9, 414, 339, 6768, 283),
    ("2020-02-26", "000155118220000050/etn12312019form10-k.htm", 21390, 14338, 3451, 2211, 420.8, 255, 248, 7819, 370),
    ("2021-02-24", "000155118221000022/etn-20201231.htm", 17858, 12408, 2944, 1410, 404.0, 1, 1047, 7010, 438),
    ("2022-02-23", "000155118222000004/etn-20211231.htm", 19628, 13293, 2163, 2144, 401.6, 13, 1735, 6831, 297),
    ("2023-02-23", "000155118223000004/etn-20221231.htm", 20752, 13865, 2533, 2462, 400.8, 324, 10, 8321, 294),
    ("2024-02-29", "000155118224000006/etn-20231231.htm", 23196, 14762, 3624, 3218, 401.1, 8, 1017, 8244, 488),
    ("2025-02-27", "000155118225000006/etn-20241231.htm", 24878, 15375, 4327, 3794, 399.4, 0, 674, 8478, 555),
    ("2026-02-26", "000155118226000007/etn-20251231.htm", 27448, 17131, 4472, 4087, 391.2, 1, 1136, 8758, 622),
)


def annual_rows(quotes):
    rows = []
    for filed, path, sales, cost, cfo, earnings, shares, short, current, long, cash in ANNUALS:
        # For each of these ten dated 10-Ks the following day was a trading day.
        # Never substitute a close from the filing date or move to a later week.
        day = date.fromisoformat(filed) + timedelta(days=1)
        price = quotes.close.get(day)
        if not positive(price):
            raise ValueError(f"Missing Eaton post-10-K close for {day}.")
        equity, debt = price * shares, short + current + long - cash
        rows.append(dict(date=str(day), price=price, filed=filed, shares=shares, sales=sales,
                         debt=debt, cfo=cfo, profit=sales-cost, income=earnings, cash=equity/cfo,
                         gross=(equity+debt)/(sales-cost), pe=equity/earnings,
                         source="https://www.sec.gov/Archives/edgar/data/1551182/" + path))
    return rows


def _anchor(rows, key, annual):
    levels = [r[key] for r in rows]
    inputs = levels[-9:-1]
    base = median(inputs)
    # Keep the current business mix in the base and expansion cases. Allow
    # compression to the earlier industrial regime on the downside only.
    full = [r[key] for r in annual]
    low = quantiles(full, n=10, method="inclusive")[0]
    high = quantiles(levels, n=10, method="inclusive")[-1]
    if not 0 < low < base < high:
        raise ValueError("Eaton history no longer supports a two-sided multiple stress.")
    return dict(median=base, inputs=inputs, observations=len(levels), levels=levels,
                post_disposal=median(full[-5:]), factors=dict(bear=low/base, base=1., bull=high/base))


def _case(name, raw, case, cash, gross, debt, at):
    qs = case["funded_quarters"]
    dcf = case["dcf"]
    flows = dcf["cash_flows"][:12]
    if (len(qs) != 12 or len(raw) != 12 or len(flows) != 12 or flows[0]["start"] != str(PERIOD)
            or dcf.get("financing") or any(
                q["end_approx"] != item["end_approx"] or q["end_approx"] != flow["end"]
                or not positive(q["revenue"]) or q["revenue"] != item["revenue"]
                or not 0 < q["gross_margin"] < 1 or q["gross_margin"] != item["gross_margin"]
                or q["operating_income"] != item["operating_income"] or q["net_income"] != item["net_income"]
                or q["operating_income"] > q["revenue"]*q["gross_margin"]
                or not positive(q["shares"]) or q["shares"] != flow["shares"]
                or not isclose(q["revenue"]*(q["operating_cash_margin"]-q["capex_margin"]),
                               flow["reported_fcf"], abs_tol=.01)
                for q, item, flow in zip(qs, raw, flows))):
        raise ValueError(f"Eaton {name} forecast differs from the funded operating path.")
    end = _add_months(at, 12)
    year = [dict(end_approx=q["end_approx"], sales=q["revenue"], gross=q["revenue"]*q["gross_margin"],
                 cash=q["revenue"]*q["operating_cash_margin"], capex=q["revenue"]*q["capex_margin"])
            for q in qs]
    sales, profit, cfo, capex = (window_total(year, at, end, key)/1e6
                                 for key in ("sales", "gross", "cash", "capex"))
    shares = dcf["target_shares"]/1e6
    # No unmodeled net borrowing, extra cash accumulation or assumed split-off.
    if (any(q.get("reserve_drawn") or q.get("earmarked") for q in qs)
            or not all(positive(x) for x in (shares, sales, profit, cfo, capex)) or cfo <= capex):
        raise ValueError("Eaton needs a reviewed balance-sheet and cash bridge.")
    price = cash["median"] * cash["factors"][name] * cfo / shares
    check = (gross["median"] * gross["factors"][name] * profit - debt) / shares
    if not positive(price) or not positive(check):
        raise ValueError("Eaton scenario implies nonpositive equity.")
    return dict(sales=sales, gross_profit=profit, operating_cash=cfo, capex=capex, shares=shares,
                net_debt=debt, reserve_draw=0., earmarked=0., primary=round(price, 2),
                check=round(check, 2), split_sensitivity=round(price*(1-MOBILITY), 2))


def calculate(fins, prices, forecast, scenarios, spot, day, at, period):
    if (period != PERIOD or forecast.ticker != "ETN" or not positive(spot) or not forecast.content_sha256
            or not 0 <= (at-day).days <= 7 or not 0 <= (at-forecast.as_of).days <= 35
            or not FILED <= forecast.as_of <= at <= date(2027, 2, 15)):
        raise ValueError("Review Eaton's quote, fiscal period, forecast date or separation terms.")
    quotes = Quotes((d, p) for d, p in prices if d <= day)
    rows = _panel(fins, quotes)
    row = rows[-1]
    if (quotes.close.get(day) != spot or fins[0].filed_date != FILED
            or fins[0].total_debt != 20106e6 or fins[0].cash_and_equivalents != 528e6):
        raise ValueError("Check Eaton's quote, Q3 acquisition debt and cash.")
    annual = annual_rows(quotes)
    cash, gross = _anchor(rows, "cash", annual), _anchor(rows, "gross", annual)
    cases = {name: _case(name, forecast.projections[name]["quarters"], scenarios[name], cash, gross,
                         row["debt"], at) for name in ("bear", "base", "bull")}
    # Isolate fundamental growth from changes in how the market prices it.
    # Today's quote enters this diagnostic only, never the multiple calibration.
    current = spot * row["shares"] / row["cfo"]
    for item in cases.values():
        item["no_rerating"] = round(current * item["operating_cash"] / item["shares"], 2)
        item["post_disposal"] = round(cash["post_disposal"] * item["operating_cash"] / item["shares"], 2)
        item["post_disposal_check"] = round((gross["post_disposal"] * item["gross_profit"]
                                             - item["net_debt"]) / item["shares"], 2)
    cycle = dict(annual=annual, comparison=_comparison(annual, quotes, annual=True),
                 basis="FY2016–25 10-Ks, equal annual weights, original diluted share averages. "
                       "The annual replay tests an alternative expanding median, not the downside stress. "
                       "Early years include Lighting and Hydraulics, businesses later sold. The recent "
                       "five annual observations start with the 2021 Hydraulics disposal year and "
                       "predate the 2026 acquisitions. These levels are sensitivities only.")
    return dict(version=MODEL, spot=spot, quote_date=str(day), period=str(period), source=STATEMENT,
                cycle=cycle,
                filed_shares=row["shares"], current_multiple=current,
                forecast=forecast.content_sha256, anchors=[str(r["date"]) for r in rows[-9:-1]],
                units="USD millions and millions of shares, except per-share prices",
                opening_debt=row["debt"], filed_sales=row["sales"], filed_fcf=row["fcf"],
                filed_cash=row["cfo"], filed_gross=row["profit"], mobility_sales_share=MOBILITY,
                cash=cash, gross=gross, cases=cases, comparison=_comparison(rows, quotes),
                basis="12-month price from operating cash flow before capex. EV/gross profit check "
                      "uses acquisition debt less cash. No credit for short-term investments. "
                      "Use funded shares at target and prorate approximate quarters to the target year. "
                      "Use eight prior post-filing median multiples with diluted share proxies. "
                      "Bear applies the 10th percentile of ten annual multiples including the pre-boom "
                      "industrial mix. Bull applies the 90th percentile of 22 recent quarterly multiples. "
                      "These stress levels are not estimated probabilities or hard price limits. "
                      "Assume consolidated operations and no split proceeds or tender. Mobility stress "
                      "removes its YTD sales share from cash at group margins with unchanged shares. "
                      "Review actual exchange terms before relying on a standalone price.")


async def load_market(db, f, scenarios, spot, day, at, period):
    from sqlalchemy import select
    from app.models.financial import Financial
    from app.models.price import DailyPrice

    fins = (await db.scalars(select(Financial).where(
        Financial.ticker == "ETN", Financial.period_end_date <= at, Financial.filed_date <= at
    ).order_by(Financial.period_end_date.desc()).limit(OBSERVATIONS+3))).all()
    prices = (await db.execute(select(DailyPrice.date, DailyPrice.close).where(
        DailyPrice.ticker == "ETN", DailyPrice.date <= day, DailyPrice.volume > 0))).all()
    try:
        return calculate(fins, prices, f, scenarios, spot, day, at, period)
    except (IndexError, ArithmeticError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Cannot match Eaton pricing to the funded forecast and filings.") from exc


def apply_prices(method, scenarios, market):
    method.update(market_model=market, multiple_basis=PRIMARY, multiple_window="12 months ending at target",
                  target_basis=PRIMARY, fair_value_basis="Present equity DCF sensitivity only")
    for name, case in scenarios.items():
        estimate = market["cases"][name]
        case.update(multiple_value=estimate["primary"], multiple_type=PRIMARY, multiple_pe=None,
                    multiple_eps=None, multiple_adjustment=None, check_price=estimate["check"])
    base = market["cases"]["base"]
    method["warnings"].append(f"The Eaton base uses {market['cash']['median']:.1f}× operating cash flow. "
                              f"At the quote's {market['current_multiple']:.1f}×, the same cash path gives "
                              f"${base['no_rerating']:,.2f}.")
    method["warnings"].append(f"Applying FY2021–25 annual medians gives ${base['post_disposal']:,.2f} "
                              f"on operating cash and ${base['post_disposal_check']:,.2f} on gross profit. "
                              "The bear tests a return to much lower industrial multiples.")
    method["warnings"].append("Eaton includes Mobility. Conditional separation could change earnings, "
                              "debt and share count. Removing its sales share of operating cash alone "
                              f"gives a base sensitivity of ${market['cases']['base']['split_sensitivity']:,.2f}.")
