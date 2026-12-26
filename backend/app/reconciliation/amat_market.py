"""Reconcile Applied Materials' operating budget and both dated pricing methods."""
from statistics import quantiles

from app.valuation_model import amat_cash
from app.valuation_model.amat_market import MODEL, PRIMARY, CHECK, WINDOW, load_market
from .audit import CASES, iso, numeric


async def inputs(audit, db, ticker, forecast_id, values, at):
    from sqlalchemy import select
    from app.models.financial import Financial
    from app.models.forecast import Forecast

    m = values["method"]
    try:
        f = await db.get(Forecast, forecast_id)
        if ticker != "AMAT" or not f or f.ticker != ticker:
            raise ValueError("wrong forecast")
        day = iso(m["price_date"])
        market = await load_market(db, f, values["scenarios"], values["price_at"], day, at, iso(m["financial_end"]))
        if market != m["market_model"]:
            raise ValueError("market inputs changed")
        if market["period"] == amat_cash.PERIOD:
            rows = list((await db.scalars(select(Financial).where(Financial.ticker == ticker,
                        Financial.period_end_date <= at).order_by(Financial.period_end_date.desc()).limit(24))).all())
            raw = {name: f.assumptions["scenarios"][name]["valuation_inputs"] for name in CASES}
            terms, proof = amat_cash.budget(rows, day, at, f.projections, raw, m["share_funding"]["stock_comp_ratio"])
            actual = dict(m["equipment_cash"])
            actual.pop("flat_conversion_tests")
            if proof != actual:
                raise ValueError("cash or working capital inputs changed")
            for name, case in values["scenarios"].items():
                if terms[name] != case["valuation_inputs"]:
                    raise ValueError(f"{name} operating or capex budgets changed")
                sales = market["cases"][name]["sales"]
                if not 0 < sales or case["dcf"].get("stock_comp_ratio") != proof["sbc_margin"]:
                    raise ValueError("stock compensation or sales mismatch")
    except (ArithmeticError, TypeError, ValueError, KeyError, IndexError, AttributeError) as exc:
        audit.add("block", "market_inputs", f"Cannot verify AMAT forecast, cash or filing history ({exc}).")


def prices(audit, value, cases, packet):
    """Reprice archived records from the original post-filing observations only."""
    method = value["method"]
    market, route = method["market_model"], method["assignment"]
    if (market != packet.get("market_model") or market["version"] != MODEL
            or route["price_model"] != MODEL or route["primary"] != PRIMARY or route["check"] != CHECK
            or method["selected"] != PRIMARY or value["horizon_months"] != 12
            or market["period"] != method["financial_end"] or market["spot"] != value["price_at"]
            or market["quote_date"] != method["price_date"] or len(market["history"]) != WINDOW):
        raise ValueError("AMAT pricing inputs differ from review")
    if market["period"] == amat_cash.PERIOD:
        if (method["equipment_cash"] != packet["equipment_cash"]
                or method["equipment_cash"]["policy"] != amat_cash.POLICY
                or method.get("explicit_reinvestment") is not True):
            raise ValueError("AMAT cash plan differs from review")
    ps, ev = [], []
    previous = None
    for row in market["history"]:
        period, filed, close = iso(row["period"]), iso(row["filed"]), iso(row["date"])
        if (not period < filed < close <= iso(market["quote_date"])
                or not 1 <= (close-filed).days <= 7
                or previous and not 75 <= (period-previous).days <= 100
                or not all(numeric(row[k]) and row[k] > 0 for k in ("price", "shares", "sales", "oi"))
                or not numeric(row["netdebt"])):
            raise ValueError("AMAT historical valuation inputs are invalid")
        previous = period
        cap = row["price"]*row["shares"]
        ps.append(cap/row["sales"])
        ev.append((cap + row["netdebt"])/row["oi"])
    if previous != iso(market["period"]) or market["opening_debt"] != market["history"][-1]["netdebt"]:
        raise ValueError("AMAT opening debt or period mismatch")
    for key, history in (("sales", ps), ("earnings", ev)):
        for name, expected in zip(CASES, quantiles(history, n=4, method="inclusive")):
            audit.compare("market_multiple", name+" "+key, market[key][name], expected, 1e-9)
    for name in CASES:
        c, row = cases[name], market["cases"][name]
        if (c["w_dcf"] != 0 or c["multiple"] != row["primary"] or c["check_price"] != row["check"]
                or c.get("multiple_pe") is not None or c["multiple_ps"] != market["sales"][name]
                or min(row["sales"], row["operating_income"], row["shares"]) <= 0):
            raise ValueError("AMAT prices or method changed after review")
        audit.compare("market_price", name+" P/S", row["primary"],
                      row["sales"]*market["sales"][name]/row["shares"], .00501)
        audit.compare("market_price", name+" EV/operating income", row["check"],
                      (row["operating_income"]*market["earnings"][name]-market["opening_debt"])/row["shares"], .00501)
    audit.measures["market_cases"] = len(CASES)
