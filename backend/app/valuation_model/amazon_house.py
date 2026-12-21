"""AMZN market prices and required owner cash are answers to different questions."""
from datetime import date

from .market import calibration
from .amazon_lenses import MIX, _case
from .model_replay import Quotes, amazon_panel, positive

MODEL = "amzn-segments-1"
PRIMARY = "Segment sales"
CHECK = "Forward EV/EBITDA proxy"


def pricing_route(ticker, assignment):
    """Price the same funded reinvestment forecast without changing its operating inputs."""
    if ticker == "AMZN" and (assignment or {}).get("profile") == "reinvestment":
        return dict(assignment, price_model=MODEL, primary=PRIMARY, check=CHECK)
    return assignment


def calculate(prices, forecast, scenarios, spot, day, at, period):
    """Use only closes known on the quote date and the exact forecast's funded paths."""
    if (not positive(spot) or not 0 <= (at-day).days <= 7
            or not 0 <= (at-forecast.as_of).days <= 35):
        raise ValueError("Amazon requires a recent price and a forecast no more than 35 days old.")
    panel = amazon_panel(Quotes((d, p) for d, p in prices if d <= day))
    if (not panel or panel[-1]["period"] != period or period != date(2026, 9, 30)
            or not 0 <= (forecast.as_of - panel[-1]["date"]).days <= 120):
        raise ValueError("Update Amazon's dated segment, debt and depreciation inputs for this filing.")
    r = panel[-1]
    sales = calibration(panel, "basket", company="Amazon")
    earnings = calibration(panel, "forward", company="Amazon")
    cases = {}
    for name in MIX:
        scale = sales["median"] * sales["factors"][name]
        forward = earnings["median"] * earnings["factors"][name]
        c = _case(name, forecast.projections[name], scenarios[name]["dcf"], forecast.content_sha256,
                  r, spot, scale, forward)
        cases[name] = dict(
            primary=round(c["parts"], 2), check=round(c["forward"], 2),
            aws=c["aws"], other=c["other"], residual=c["residual"], sales=c["sales"],
            aws_growth=c["awsGrowth"], other_growth=c["otherGrowth"], growth=c["growth"],
            year_two_operating=c["operating"][1], ebitda=c["ebitda"],
            net_debt=c["net"], cash_after_capex=c["fcf"], financing_cost=c["cost"],
            shares=c["shares"], final_shares=scenarios[name]["dcf"]["cash_flows"][11]["shares"]/1e6,
            required_margins={str(round(h["rate"]*100)): h["margin"] for h in c["hurdles"]})
    return dict(version=MODEL, period=str(period), source=r["url"], forecast=forecast.content_sha256,
                quote_date=str(day), spot=spot, anchors=[str(x["date"]) for x in panel[-8:]],
                units="USD millions and millions of shares, except per-share prices",
                opening_debt=r["netdebt"], depreciation_ratio=r["da"]/r["sales"],
                operating_cash_margin=r["cfo"]/r["sales"], filed_fcf=r["fcf"],
                sales=sales, earnings=earnings, cases=cases,
                basis="12-month price proxies. Use the first four forecast quarters for sales, debt and shares, "
                      "the following four for EBITDA. Relative sales weights are 8 AWS, 4 advertising plus other, "
                      "1.8 remaining. EBITDA adds D&A at the filed sales ratio. Both share inputs and market risk. "
                      "Base uses eight post-filing median multiples. Bear and bull apply observed 10th and 90th "
                      "percentiles of one-year repricing relative to each prior eight-quarter median. "
                      "Overlapping historical stresses are not probabilities.",
                cash_test="At spot, required distributable cash / sales by year seven at 8%, 12% and 15% "
                          "annual return. Retain cash for three years, then ramp linearly. Sales growth holds "
                          "through year five and fades to 3% by year ten. Further dilution offset costs reduce "
                          "distributable cash. These are conditional hurdles, not forecasts.")


async def load_market(db, f, scenarios, spot, day, at, period):
    from sqlalchemy import select
    from app.models.price import DailyPrice

    prices = (await db.execute(select(DailyPrice.date, DailyPrice.close).where(
        DailyPrice.ticker == "AMZN", DailyPrice.date <= day))).all()
    try:
        return calculate(prices, f, scenarios, spot, day, at, period)
    except (IndexError, ArithmeticError, OSError, KeyError, TypeError) as exc:
        raise ValueError("Cannot match Amazon's historical pricing, funded shares and operating forecast.") from exc


def apply_prices(method, scenarios, market):
    method.update(market_model=market, multiple_basis="Eight filing closes · segment sales",
                  multiple_window="First four forecast quarters", target_basis=PRIMARY,
                  fair_value_basis="Present equity DCF sensitivity only")
    for name, case in scenarios.items():
        quote = market["cases"][name]
        case.update(multiple_value=quote["primary"], multiple_type=PRIMARY,
                    multiple_adjustment=None, multiple_eps=None, multiple_pe=None,
                    check_price=quote["check"])
