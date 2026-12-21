"""Recompute both Alphabet market prices before publication. Keep cash tests separate."""
from statistics import median

from app.valuation_model.alphabet_market import MODEL, PRIMARY, CHECK, load_market
from .audit import CASES, iso, numeric


async def inputs(audit, db, ticker, forecast_id, values, at):
    from app.models.forecast import Forecast
    from app.valuation_model.cash_budget import allocate

    method = values["method"]
    try:
        f = await db.get(Forecast, forecast_id)
        if ticker != "GOOGL" or not f or f.ticker != ticker:
            raise ValueError("wrong forecast")
        market = await load_market(db, f, values["scenarios"], values["price_at"],
                                   iso(method["price_date"]), at, iso(method["financial_end"]))
        if market != method["market_model"]:
            raise ValueError("calibration or cash mismatch")
        budget = method["cash_budget"]
        from app.valuation_model.alphabet_cash import guidance, reviewed_liquidity
        if (not reviewed_liquidity(method["scenario_packet"]) or budget["guidance"]["capex_margin"] != guidance()
                or method["scenario_packet"]["reserve_tests"] != method["reserve_tests"]):
            raise ValueError("Unverified liquidity or capex assumptions")
        recent = budget["history"][:4]
        if len(recent) != 4 or recent[0]["end"] != market["period"]:
            raise ValueError("missing matching four-quarter cash history")
        # SEC quarterly values can differ from the annual-minus-YTD bridge by rounding.
        for key, amount in (("revenue", market["filed_sales"]),
                            ("operating_cash_margin", market["operating_cash_margin"]*market["filed_sales"]),
                            ("capex_margin", market["operating_cash_margin"]*market["filed_sales"]-market["filed_fcf"])):
            audit.compare("market_history", key, sum(r[key] for r in recent)/1e6, amount, 2.)
        for name in CASES:
            raw = values["scenarios"][name]
            terms = f.assumptions["scenarios"][name]["valuation_inputs"]
            expected = allocate(f.projections[name]["quarters"], terms, budget)
            for q, check in zip(raw["funded_quarters"], expected):
                for key in ("operating_cash_margin", "capex_margin"):
                    audit.compare("market_budget", name + " " + key, q[key], check[key], 1e-9)
    except (ValueError, ArithmeticError, TypeError, KeyError, IndexError, AttributeError) as exc:
        audit.add("block", "market_inputs", f"Cannot verify Alphabet forecast or filing inputs ({exc}).")


def prices(audit, value, cases, packet):
    method = value["method"]
    model = method["market_model"]
    if (model != packet.get("market_model") or model["version"] != MODEL
            or method["assignment"].get("price_model") != MODEL or method["selected"] != PRIMARY
            or method["assignment"]["primary"] != PRIMARY or method["assignment"]["check"] != CHECK
            or value["horizon_months"] != 12 or model["period"] != method["financial_end"]
            or model["spot"] != value["price_at"] or model["quote_date"] != method["price_date"]):
        raise ValueError("Alphabet pricing inputs differ from the review")
    for key in ("cash", "earnings"):
        anchor = model[key]
        factors = anchor["factors"]
        if (len(anchor["inputs"]) != 8 or anchor["observations"] < 24 or factors["base"] != 1
                or not 0 < factors["bear"] < 1 < factors["bull"]
                or not all(numeric(v) and v > 0 for v in anchor["inputs"])):
            raise ValueError("invalid calibration or stress")
        audit.compare("market_median", key, anchor["median"], median(anchor["inputs"]), 1e-9)
    for name in CASES:
        case, row = cases[name], model["cases"][name]
        if (case["w_dcf"] != 0 or case.get("multiple_pe") is not None
                or case["check_price"] != row["check"] or case["multiple"] != row["primary"]):
            raise ValueError("wrong market pricing leg")
        cash = model["cash"]["median"] * model["cash"]["factors"][name]
        ev = model["earnings"]["median"] * model["earnings"]["factors"][name]
        proxy = row["operating_income"] + row["sales"]*model["depreciation_ratio"]
        debt = model["opening_debt"] + row["reserve_draw"] - row["earmarked"]
        audit.compare("market_commitments", name, row["purchase_buffer"], max(0., 213400-row["capex"]), .001)
        if name == "base" and model["capital_conflict"] != (row["fy2027_capex"] <= 200000):
            raise ValueError("Incorrect issuer spending comparison")
        audit.compare("market_debt", name, row["net_debt"], debt, .001)
        audit.compare("market_ebitda", name, row["ebitda"], proxy, .001)
        audit.compare("market_price", name + " P/OCF", row["primary"],
                      cash*row["operating_cash"]/row["shares"], .00501)
        audit.compare("market_price", name + " EV/EBITDA", row["check"],
                      (ev*proxy-debt)/row["shares"], .00501)
    audit.measures["market_cases"] = len(CASES)
