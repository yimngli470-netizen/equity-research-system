"""Shared post-filing market calibration, independent of the operating forecast."""
from statistics import median, quantiles

from .model_replay import positive


def pricing_route(ticker, assignment):
    from . import alphabet_market, amazon_house, nvidia, software_market

    from . import specialist_pricing
    if ticker in specialist_pricing.SUPPORTED:
        return specialist_pricing.pricing_route(ticker, assignment)
    if software_market.applies(ticker, assignment):
        model, primary, check = software_market.MODELS[ticker]
        return dict(assignment, primary=primary, check=check, price_model=model, explicit_cash=True)

    if nvidia.applies(ticker, assignment):
        from . import nvidia_market as nv
        return dict(assignment, primary=nv.PRIMARY, check=nv.CHECK, price_model=nv.MODEL, check_policy=nv.MODEL)

    if ticker == "ETN" and (assignment or {}).get("profile") == "reinvestment":
        from . import eaton_market as etn
        return dict(assignment, price_model=etn.MODEL, primary=etn.PRIMARY, check=etn.CHECK, explicit_cash=True)
    if ticker == "AMAT" and (assignment or {}).get("profile") == "equipment":
        from . import amat_market as amat
        return dict(assignment, price_model=amat.MODEL, primary=amat.PRIMARY, check=amat.CHECK)
    if ticker == "GOOGL" and (assignment or {}).get("profile") == "reinvestment":
        return dict(assignment, price_model=alphabet_market.MODEL, primary=alphabet_market.PRIMARY,
                    check=alphabet_market.CHECK, cash_policy="2026q3-calendar-v2")
    return amazon_house.pricing_route(ticker, assignment)


def calibration(panel, field, *, company, enterprise=True):
    """Compare one-year-later multiples with eight observations known at each origin."""
    ratios = {}
    for row in panel:
        if not positive(row[field]):
            continue
        ev = row["price"] * row["shares"] + (row["netdebt"] if enterprise else 0)
        if not positive(ev):
            raise ValueError(f"Invalid {company} market valuation.")
        period = row["period"]
        ratios[period.year * 4 + (period.month - 1) // 3] = ev / row[field]
    last = panel[-1]["period"]
    end = last.year * 4 + (last.month - 1) // 3

    def window(q):
        return [ratios[i] for i in range(q - 7, q + 1) if i in ratios]

    now = window(end)
    shocks = [ratios[q + 4] / median(window(q)) for q in sorted(ratios)
              if q + 4 in ratios and len(window(q)) == 8]
    if len(now) != 8 or len(shocks) < 24:
        raise ValueError(f"{company} needs eight consecutive filing closes and 24 completed repricing observations.")
    deciles = quantiles(shocks, n=10, method="inclusive")
    if not 0 < deciles[0] < 1 < deciles[-1]:
        raise ValueError(f"{company}'s historical multiples no longer support a two-sided range.")
    return dict(median=median(now), observations=len(shocks), inputs=now,
                factors=dict(bear=deciles[0], base=1., bull=deciles[-1]))
