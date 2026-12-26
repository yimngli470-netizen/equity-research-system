"""Tie Eaton's market targets back to filings, guidance, forecast and funded shares."""
from statistics import median, quantiles

from app.valuation_model.eaton_market import (
    MODEL, LEGACY, PRIMARY, CHECK, OBSERVATIONS, MOBILITY, load_market, guidance, annual_rows,
)
from app.valuation_model.model_replay import Quotes
from .audit import CASES, iso, numeric


async def inputs(audit, db, ticker, forecast_id, values, at):
    from app.models.forecast import Forecast
    from app.valuation_model.cash_budget import allocate

    method = values["method"]
    try:
        f = await db.get(Forecast, forecast_id)
        if ticker != "ETN" or not f or f.ticker != ticker:
            raise ValueError("wrong forecast")
        market = await load_market(db, f, values["scenarios"], values["price_at"],
                                   iso(method["price_date"]), at, iso(method["financial_end"]))
        if market != method["market_model"]:
            raise ValueError("market calibration or cash path changed")
        budget = method["cash_budget"]
        history = budget["history"]
        if (budget["guidance"] != guidance(history) or budget["next_quarter"] != 4
                or history[0]["end"] != market["period"] or len(history) < 4):
            raise ValueError("unverified fiscal calendar or cash guidance")
        for key, amount in (("revenue", market["filed_sales"]), ("operating_cash_margin", market["filed_cash"]),
                            ("capex_margin", market["filed_cash"] - market["filed_fcf"])):
            audit.compare("market_history", key, sum(r[key] for r in history[:4])/1e6, amount, .001)
        for name in CASES:
            raw = values["scenarios"][name]
            if raw["cash_budget"] != budget:
                raise ValueError("scenario cash budget differs from reviewed guidance")
            terms = f.assumptions["scenarios"][name]["valuation_inputs"]
            expected = allocate(f.projections[name]["quarters"], terms, budget, name=name)
            margins = f.assumptions["scenarios"][name]["gross_margin_path"]
            if raw["valuation_inputs"] != terms:
                raise ValueError(f"{name} operating cash or capex assumptions changed")
            for q, check, margin in zip(raw["funded_quarters"], expected, margins, strict=True):
                if (not numeric(margin) or not 0 < margin < 1 or q["gross_margin"] != round(margin, 4)
                        or q["operating_income"] > q["gross_margin"] * q["revenue"]):
                    raise ValueError(f"{name} gross profit differs from analyst inputs")
                for key in ("operating_cash_margin", "capex_margin"):
                    audit.compare("market_budget", name+" "+key, q[key], check[key], 1e-9)
    except (ValueError, ArithmeticError, TypeError, KeyError, IndexError, AttributeError) as exc:
        audit.add("block", "market_inputs", f"Cannot verify Eaton forecast or filing inputs ({exc}).")


def prices(audit, value, cases, packet):
    method = value["method"]
    model = method["market_model"]
    if (model != packet.get("market_model") or model["version"] not in (MODEL, LEGACY)
            or method["assignment"].get("price_model") != model["version"] or method["selected"] != PRIMARY
            or method["assignment"]["primary"] != PRIMARY or method["assignment"]["check"] != CHECK
            or value["horizon_months"] != 12 or model["period"] != method["financial_end"]
            or model["spot"] != value["price_at"] or model["quote_date"] != method["price_date"]
            or model["mobility_sales_share"] != MOBILITY):
        raise ValueError("Eaton pricing inputs differ from review.")
    if model["version"] == MODEL:
        annual = model["cycle"]["annual"]
        if annual != annual_rows(Quotes((iso(r["date"]), r["price"]) for r in annual)):
            raise ValueError("Eaton annual figures differ from the original 10-Ks.")
    for key in ("cash", "gross"):
        anchor = model[key]
        factors, levels = anchor["factors"], anchor["levels"]
        if (len(levels) != anchor["observations"] or len(levels) != OBSERVATIONS
                or anchor["inputs"] != levels[-9:-1] or factors["base"] != 1
                or not 0 < factors["bear"] < 1 < factors["bull"]
                or not all(numeric(v) and v > 0 for v in levels)):
            raise ValueError("Invalid Eaton calibration or stress data.")
        center = median(anchor["inputs"])
        audit.compare("market_median", key, anchor["median"], center, 1e-9)
        low_inputs = levels
        if model["version"] == MODEL:
            low_inputs = [r[key] for r in annual]
            audit.compare("market_median", key+" FY21–25", anchor["post_disposal"], median(low_inputs[-5:]), 1e-9)
        low = quantiles(low_inputs, n=10, method="inclusive")[0]
        high = quantiles(levels, n=10, method="inclusive")[-1]
        for name, level in (("bear", low), ("bull", high)):
            audit.compare("market_stress", name+" "+key, factors[name], level/center, 1e-9)
    current = model["spot"]*model["filed_shares"]/model["filed_cash"]
    audit.compare("market_spot", "price / cash", model["current_multiple"], current, 1e-9)
    for name in CASES:
        case, row = cases[name], model["cases"][name]
        if (case["w_dcf"] != 0 or case.get("multiple_pe") is not None or row["reserve_draw"]
                or row["earmarked"] or min(row["shares"], row["gross_profit"], row["capex"]) <= 0
                or row["operating_cash"] <= row["capex"]
                or case["check_price"] != row["check"] or case["multiple"] != row["primary"]):
            raise ValueError("Incorrect Eaton pricing or funding.")
        price = model["cash"]["median"] * model["cash"]["factors"][name] * row["operating_cash"]/row["shares"]
        ev = model["gross"]["median"] * model["gross"]["factors"][name] * row["gross_profit"]
        audit.compare("market_debt", name, row["net_debt"], model["opening_debt"], .001)
        for key, amount in (("primary", price), ("check", (ev-row["net_debt"])/row["shares"]),
                            ("split_sensitivity", price*(1-MOBILITY)),
                            ("no_rerating", current*row["operating_cash"]/row["shares"])):
            audit.compare("market_price", name+" "+key, row[key], amount, .00501)
        if model["version"] == MODEL:
            audit.compare("market_price", name+" annual cash", row["post_disposal"],
                          model["cash"]["post_disposal"]*row["operating_cash"]/row["shares"], .00501)
            audit.compare("market_price", name+" annual EV", row["post_disposal_check"],
                          (model["gross"]["post_disposal"]*row["gross_profit"]-row["net_debt"])/row["shares"], .00501)
    audit.measures["market_cases"] = len(CASES)
