"""GOOGL market expectations. Cash remaining after reinvestment still gates entry."""
from datetime import date
from math import isclose
from statistics import median

from .market import calibration
from .alphabet_cash import purchase_buffer, guidance
from .model_replay import Quotes, alphabet_panel, positive

MODEL = "googl-operating-1"
PRIMARY = "Price / operating cash flow"
CHECK = "EV / EBITDA proxy"


def _case(name, row, raw, case, cash, earnings, at=None):
    qs = case["funded_quarters"]
    flows = case["dcf"]["cash_flows"][:12]
    source = raw["quarters"]
    if (len(qs) != 12 or len(flows) != 12 or len(source) != 12
            or flows[0]["start"] != str(row["period"]) or case["dcf"].get("financing")
            or any(q["end_approx"] != orig["end_approx"] or q["end_approx"] != flow["end"]
                   or q["revenue"] != orig["revenue"] or not positive(q["revenue"])
                   or q["operating_income"] != orig["operating_income"]
                   or not positive(q["shares"]) or q["shares"] != flow["shares"]
                   or not isclose(q["revenue"]*(q["operating_cash_margin"]-q["capex_margin"]),
                                  flow["reported_fcf"], abs_tol=.01)
                   for q, orig, flow in zip(qs, source, flows))):
        raise ValueError(f"Alphabet {name} forecast does not match the funded cash flows.")
    year = qs[:4]
    sales = sum(q["revenue"] for q in year)/1e6
    cfo = sum(q["revenue"]*q["operating_cash_margin"] for q in year)/1e6
    capex = sum(q["revenue"]*q["capex_margin"] for q in year)/1e6
    operating = sum(q["operating_income"] for q in year)/1e6
    commitment = purchase_buffer(capex)/1e6  # due in the first four quarters from filing
    shares = year[-1]["shares"]/1e6
    drawn = year[-1].get("reserve_drawn", 0.)/1e6
    earmarked = year[-1].get("earmarked", 0.)/1e6
    if at:
        from app.forecast.model import _add_months
        from .economics import window_total
        due = _add_months(at, 12)
        path = [dict(q, cfo=q["revenue"]*q["operating_cash_margin"], capex=q["revenue"]*q["capex_margin"])
                for q in qs]
        sales, cfo, capex, operating = (window_total(path, at, due, key)/1e6 for key in
                                        ("revenue", "cfo", "capex", "operating_income"))
        shares = case["dcf"]["target_shares"]/1e6
        for left, right in zip(qs, qs[1:]):
            start = date.fromisoformat(left["end_approx"])
            end = date.fromisoformat(right["end_approx"])
            if start < due <= end:
                fraction = (due-start).days / (end-start).days
                def balance(key):
                    return ((1-fraction)*left.get(key, 0.) + fraction*right.get(key, 0.))/1e6
                drawn, earmarked = balance("reserve_drawn"), balance("earmarked")
                if not isclose(shares, balance("shares"), abs_tol=.000001):
                    raise ValueError("Mismatched Alphabet horizon shares.")
                break
        else:
            raise ValueError("Missing Alphabet forecast month.")
    proxy = operating + sales*row["da"]/row["sales"]
    debt = row["netdebt"] + drawn - earmarked
    primary = cash["median"] * cash["factors"][name] * cfo / shares
    check = (earnings["median"] * earnings["factors"][name] * proxy - debt) / shares
    if not all(positive(x) for x in (primary, check, cfo, proxy, operating)) or drawn < 0:
        raise ValueError("Invalid Alphabet cash flow or operating proxy.")
    peak = max(q.get("reserve_drawn", 0.) for q in qs)/1e6
    next_capex = sum(q["revenue"]*q["capex_margin"] for q in qs[1:5])/1e6
    return dict(purchase_buffer=commitment,
                **({"commitment_capex": sum(q["revenue"]*q["capex_margin"] for q in year)/1e6} if at else {}),
                new_capital=sum(q.get("new_capital", 0.) for q in qs)/1e6,
                new_shares=sum(q.get("issue_shares", 0.) for q in qs)/1e6, issue_price=qs[0].get("issue_price"),
                primary=round(primary, 2), check=round(check, 2), sales=sales, operating_cash=cfo,
                reserve_peak=peak, fy2027_capex=next_capex,
                capex=capex, operating_income=operating, ebitda=proxy, shares=shares,
                reserve_draw=drawn, earmarked=earmarked, net_debt=debt)


def calculate(prices, forecast, scenarios, spot, day, at, period):
    if (not positive(spot) or not forecast.content_sha256 or not 0 <= (at-day).days <= 7
            or not 0 <= (at-forecast.as_of).days <= 35):
        raise ValueError("Alphabet needs a recent quote and a forecast no more than 35 days old.")
    quotes = Quotes((d, p) for d, p in prices if d <= day)
    panel = alphabet_panel(quotes)
    if (quotes.close.get(day) != spot or not panel or panel[-1]["period"] != period
            or not 0 <= (forecast.as_of-panel[-1]["date"]).days <= 120):
        raise ValueError("Check Alphabet's filing, dated quote and post-filing close before pricing.")
    row = panel[-1]
    cash = calibration(panel, "cfo", company="Alphabet", enterprise=False)
    earnings = calibration(panel, "ebitda", company="Alphabet")
    from .alphabet_cash import CALENDAR
    aligned = (scenarios["base"].get("cash_budget") or {}).get("calendar_capex") == CALENDAR
    cases = {n: _case(n, row, forecast.projections[n], scenarios[n], cash, earnings, at if aligned else None)
             for n in ("bear", "base", "bull")}
    # A directional outlook supplies no numeric FY27 growth rate. Keep the analyst's
    # own conditional path and make the cash constraint explicit in the decision.
    capital_conflict = cases["base"]["fy2027_capex"]*1e6 <= guidance()["annual"]
    # Isolate the role of forecast depreciation. EV/EBIT uses the same post-filing
    # observations and capital structure but does not add back D&A.
    ebit_multiples = [(r["shares"]*r["price"] + r["netdebt"])/r["oi"] for r in panel[-8:]]
    ebit_multiple = median(ebit_multiples)
    from .alphabet_cash import liquidity
    for row_case in cases.values():
        row_case["after_depreciation"] = round((ebit_multiple * row_case["operating_income"]
                                               - row_case["net_debt"]) / row_case["shares"], 2)
        row_case["after_capex"] = row_case["operating_cash"] - row_case["capex"]
    peak = max(r["reserve_peak"] + r["purchase_buffer"] for r in cases.values())
    return dict(depreciation_check=dict(basis="EV / operating income, trailing eight filing median. "
                "One multiple across cases. Same forecast and balance sheet. Sensitivity only.",
                inputs=ebit_multiples, median=ebit_multiple),
                external_equity=any(x["new_capital"] > 0 for x in cases.values()),
                window="to_target" if aligned else "first_four",
                needs_corporate_bonds=peak*1e6 > liquidity()["limit"],
                capital_conflict=capital_conflict, version=MODEL, spot=spot, quote_date=str(day), period=str(period), source=row["url"],
                forecast=forecast.content_sha256, anchors=[str(r["date"]) for r in panel[-8:]],
                units="USD millions and millions of shares, except per-share prices",
                opening_debt=row["netdebt"], depreciation_ratio=row["da"]/row["sales"],
                operating_cash_margin=row["cfo"]/row["sales"], filed_fcf=row["fcf"],
                filed_sales=row["sales"], cash=cash, earnings=earnings, cases=cases,
                basis="12-month price from operating cash flow before capex. Check EV over operating "
                      "income plus estimated depreciation at the filed sales ratio. "
                      + ("Prorate the year ending at target and use target shares. " if aligned else
                         "Use the first four forecast quarters and funded Q4 shares. ")
                      + "No recurring equity gains or private "
                      "stake add-on. EV includes preferred claims and deducts cash and marketable securities. "
                      "Before share repurchases, set aside surplus cash for projected equipment shortfalls. "
                      "Ring-fence any purchases due above the matching first-year capex budget against "
                      "liquidity, including potential operating commitments. "
                      "The dated 2027 spending stresses are conditional, not issuer estimates. Base uses median "
                      "multiples at eight filing closes. Down/up stresses use historical 10th/90th "
                      "percentiles of one-year repricing relative to trailing eight-quarter medians. "
                      "These overlap and share risks. They do not determine probabilities.")


async def load_market(db, f, scenarios, spot, day, at, period):
    from sqlalchemy import select
    from app.models.price import DailyPrice

    prices = (await db.execute(select(DailyPrice.date, DailyPrice.close).where(
        DailyPrice.ticker == "GOOGL", DailyPrice.date <= day))).all()
    try:
        return calculate(prices, f, scenarios, spot, day, at, period)
    except (IndexError, ArithmeticError, OSError, KeyError, TypeError) as exc:
        raise ValueError("Cannot match Alphabet pricing to the funded forecast and filings.") from exc


def apply_prices(method, scenarios, market):
    method.update(market_model=market, multiple_basis=PRIMARY, multiple_window=(
        "Twelve months to target" if market.get("window") == "to_target" else "First four forecast quarters"),
                  target_basis=PRIMARY, fair_value_basis="Present equity DCF sensitivity only")
    for name, case in scenarios.items():
        estimate = market["cases"][name]
        case.update(multiple_value=estimate["primary"], multiple_type=PRIMARY, multiple_pe=None,
                    multiple_eps=None, multiple_adjustment=None, check_price=estimate["check"])
