"""Shared Amazon operating bridge. History controls only affect the read-only sensitivity."""
from datetime import date
from statistics import median

from .model_replay import multiple, positive, valid

# Deliberately explicit mix assumptions. Total sales, profit and dilution come from
# the linked House forecast. A faster AWS mix displaces the residual, not total sales.
MIX = {"bear": (.18, .10, .07), "base": (.28, .17, .12), "bull": (.38, .22, .17)}
HURDLES = (.08, .12, .15)


def equity_factor(sales, shares, growth, hurdle, ramp=7):
    """PV per share per 100% of normalized distributable margin, years 4 onward.

    Growth holds through year five, then fades to 3%. Distributable margin
    ramps linearly from zero in year three. All dilution past year three is
    assumed offset at the expense of cash available to owners.
    """
    discounted = 0.
    for year in range(4, 11):
        sales *= 1 + growth + (.03 - growth) * max(0, year-5) / 5
        discounted += sales * min(1., (year-3)/(ramp-3)) / (1+hurdle)**year
    terminal = sales * 1.03 / (hurdle-.03) / (1+hurdle)**10
    return (discounted + terminal) / shares, terminal / (discounted + terminal), sales


def _case(name, projections, dcf, digest, r, price, scale, forward):
    aws_growth, other_growth, growth = MIX[name]
    qs, cash = projections["quarters"], dcf["cash_flows"][:12]
    finance = dcf["financing"]
    inputs = finance["inputs"]
    bridge = finance["explicit"]["quarters"]
    if not (digest and inputs["forecast"] == digest and inputs["period"] == str(r["period"])
            and len(cash) == len(qs) == len(bridge) == 12 and not finance["explicit"]["gap"]
            and cash[0]["start"] == str(r["period"])
            and all(c["end"] == q["end_approx"] == b["day"] and c["value"] == 0
                    and positive(q["revenue"]) and positive(c["shares"])
                    for c, q, b in zip(cash, qs, bridge))):
        raise ValueError("Unmatched or non-retained forecast")
    sales = [sum(q["revenue"] for q in qs[i:i+4])/1e6 for i in (0, 4, 8)]
    operating = [sum(q["operating_income"] for q in qs[i:i+4])/1e6 for i in (0, 4)]
    shares = cash[3]["shares"]/1e6
    aws = r["aws"] * (1+aws_growth)
    other = r["other"] * (1+other_growth)
    rest = sales[0]-aws-other
    if rest <= 0:
        raise ValueError("Negative residual")
    contrib = [scale * weight * dollars / shares for weight, dollars in zip((8, 4, 1.8), (aws, other, rest))]
    # Existing principal repayments reduce both debt and cash. A draw adds both.
    # Include the net cost of the notes and hedge, incremental interest and repurchases.
    fcf = sum(c["reported_fcf"] for c in cash[:4])/1e6
    financing_cost = (inputs["terms"]["face"] - inputs["net_proceeds"] + inputs["proceeds_cost"]
                      + sum(q["note_coupon"] + q["interest"] for q in bridge[:4])
                      + sum(c["repurchase_cash"] for c in cash[:4]))/1e6
    net = r["netdebt"] - fcf + financing_cost
    parts = sum(contrib) - net/shares
    da_ratio = r["da"] / r["sales"]
    ebitda = operating[1] + sales[1]*da_ratio
    target = (forward*ebitda - net) / shares
    hurdles = []
    for rate in HURDLES:
        factor, tail, final_sales = equity_factor(sales[2], cash[-1]["shares"]/1e6, growth, rate)
        fast = equity_factor(sales[2], cash[-1]["shares"]/1e6, growth, rate, 5)[0]
        hurdles.append(dict(rate=rate, margin=price/factor, faster=price/fast, terminal=tail,
                            finalSales=final_sales))
    if not all(positive(v) for v in (parts, target, ebitda)):
        raise ValueError("Invalid sensitivity")
    return dict(name=name, sales=sales, operating=operating, aws=aws, other=other, residual=rest,
                contrib=contrib, net=net, shares=shares, fcf=fcf, cost=financing_cost,
                parts=parts, forward=target, ebitda=ebitda, growth=growth, hurdles=hurdles,
                awsGrowth=aws_growth, otherGrowth=other_growth,
                daSensitivity=.01*sales[1]*forward/shares,
                mixSensitivity=10_000*(8-1.8)*scale/shares)


def amazon_cases(panel, forecast, target, price, day, window):
    """Input dates remain visible. Suppress this exercise on a broken forecast/filing link."""
    if not (panel and forecast and target and forecast.as_of <= target.as_of
            and (target.as_of == forecast.as_of or getattr(target, "forecast_as_of", None) == forecast.as_of) and positive(price)
            and day and abs((day - forecast.as_of).days) <= 35):
        return None
    r = panel[-1]
    if (r["date"] > min(forecast.as_of, day) or (forecast.as_of-r["date"]).days > 120
            or r["period"] != date(2026, 9, 30)):
        return None
    # This exercise is later than every filing close in the sample. The separate
    # historical chart *excludes* the current filing from each fitted multiple.
    sample = panel[-window:] if window else panel[:7]
    scale = multiple(sample, "parts")
    ratios = [(x["price"]*x["shares"]+x["netdebt"]) / (x["ebitda"]*(1+x["yoy"]))
              for x in sample if positive(x["ebitda"]) and valid(x["yoy"]) and x["yoy"] > -1]
    if not scale or len(ratios) < 4:
        return None
    forward = median(ratios)
    try:
        cases = [_case(name, forecast.projections[name], target.scenarios[name]["dcf"],
                       forecast.content_sha256, r, price, scale, forward) for name in MIX]
    except (KeyError, IndexError, TypeError, ValueError, ArithmeticError):
        return None
    return dict(cases=cases, forecast=forecast.as_of, filing=r["url"], period=r["period"],
                spot=price, date=day, scale=scale, forward=forward, debt=r["netdebt"],
                daRatio=r["da"]/r["sales"], currentSales=r["sales"], currentCash=r["fcf"],
                currentOperating=r["oi"], currentAWS=r["aws"], currentOther=r["other"])
