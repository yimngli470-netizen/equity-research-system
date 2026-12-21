"""Reconcile Amazon prices against the filing, cash ledger and exact reviewed cases."""
from statistics import median

from app.valuation_model.amazon_house import MODEL, PRIMARY, CHECK, load_market
from .audit import CASES, iso


async def inputs(audit, db, ticker, forecast_id, values, at):
    from app.models.forecast import Forecast

    method = values["method"]
    try:
        f = await db.get(Forecast, forecast_id)
        if ticker != "AMZN" or not f or f.ticker != ticker:
            raise ValueError("wrong forecast")
        market = await load_market(db, f, values["scenarios"], values["price_at"],
                                   iso(method["price_date"]), at, iso(method["financial_end"]))
        if market != method["market_model"]:
            raise ValueError("calibration or funding mismatch")
        for name, raw in values["scenarios"].items():
            case = market["cases"][name]
            qs = raw["funded_quarters"]
            for i, dollars in enumerate(case["sales"]):
                audit.compare("segment_sales", f"{name} year {i + 1} sales", dollars,
                              sum(q["revenue"] for q in qs[i*4:i*4+4])/1e6, .001)
            audit.compare("segment_shares", name + " funded shares", case["shares"], qs[3]["shares"]/1e6, .00001)
            audit.compare("segment_shares", name + " final shares", case["final_shares"], qs[-1]["shares"]/1e6, .00001)
    except (ValueError, ArithmeticError, TypeError, KeyError, IndexError, AttributeError) as exc:
        audit.add("block", "market_inputs", f"Cannot verify Amazon financing or filing inputs ({exc}).")


def prices(audit, value, cases, packet):
    """Independently price each market leg and discount the reverse margin back to spot."""
    method = value["method"]
    model = method["market_model"]
    if (model != packet.get("market_model") or model["version"] != MODEL
            or method["assignment"].get("price_model") != MODEL or method["selected"] != PRIMARY
            or method["assignment"]["check"] != CHECK or value["horizon_months"] != 12
            or model["period"] != method["financial_end"] or model["spot"] != value["price_at"]
            or model["quote_date"] != method["price_date"]):
        raise ValueError("market pricing inputs differ from the review")
    for key in ("sales", "earnings"):
        anchor = model[key]
        if len(anchor["inputs"]) != 8 or anchor["factors"]["base"] != 1:
            raise ValueError("wrong calibration window or base multiple")
        audit.compare("market_median", key, anchor["median"], median(anchor["inputs"]), 1e-9)
    for name in CASES:
        case, row = cases[name], model["cases"][name]
        if (case["w_dcf"] != 0 or case.get("multiple_pe") is not None
                or case["check_price"] != row["check"] or case["multiple"] != row["primary"]):
            raise ValueError("wrong market pricing leg")
        y1, y2, y3 = row["sales"]
        shares = row["shares"]
        debt = model["opening_debt"] - row["cash_after_capex"] + row["financing_cost"]
        audit.compare("market_debt", name, row["net_debt"], debt, .001)
        audit.compare("market_sales", name, row["aws"]+row["other"]+row["residual"], y1, .001)
        sales = 1.8*y1 + 6.2*row["aws"] + 2.2*row["other"]
        earnings = row["year_two_operating"] + y2*model["depreciation_ratio"]
        audit.compare("market_ebitda", name, row["ebitda"], earnings, .001)
        for key, amount, field in (("sales", sales, "primary"), ("earnings", earnings, "check")):
            multiple = model[key]["median"] * model[key]["factors"][name]
            audit.compare("market_price", name + " " + key, row[field], (amount*multiple-debt)/shares, .00501)
        for pct in (8, 12, 15):
            rate = pct/100
            margin = row["required_margins"][str(pct)]
            annual, pv = y3, 0.
            for year in range(4, 11):
                fade = max(0, year-5)/5
                annual *= 1 + (1-fade)*row["growth"] + fade*.03
                pv += annual * margin * min((year-3)/4, 1) / (1+rate)**year
            pv += annual * 1.03 * margin / (rate-.03) / (1+rate)**10
            audit.compare("market_hurdle", f"{name} at {pct}%", pv/row["final_shares"], model["spot"], .001)
    audit.measures["market_cases"] = len(CASES)
