"""Verify the funded earnings and cash constraints, then reproduce archived prices."""
from app.valuation_model.nvidia_market import MODEL, PRIMARY, CHECK, load_market
from .audit import CASES, iso


async def inputs(audit, db, ticker, forecast_id, values, at):
    from app.models.forecast import Forecast
    from .service import live_rows
    m = values["method"]
    try:
        f = await db.get(Forecast, forecast_id)
        expected = await load_market(db, f, values["scenarios"], values["price_at"],
                                     iso(m["price_date"]), at, iso(m["financial_end"]))
        rows = await live_rows(db, ticker)
        if (ticker != "NVDA" or m["market_model"] != expected or len(rows) < 8
                or rows[0]["period_end_date"] != iso(expected["period"])):
            raise ValueError("NVIDIA filing or pricing inputs changed")
        audit.compare("market_history", "Gross profit", expected["filed_gross"],
                      sum(r["gross_profit"] for r in rows[:4])/1e6, 2.)
        audit.compare("market_history", "Opening diluted shares", expected["opening_shares"],
                      rows[0]["shares_outstanding"]/1e6, .01)
        cash = sum(r["free_cash_flow"] for r in rows[:8])
        profit = sum(r["operating_income"] for r in rows[:8]) * .83
        audit.compare("operating_cash", "Filed FCF", m["cash_conversion"]["free_cash_flow"], cash, .01)
        audit.compare("operating_cash", "After-tax operating profit", m["cash_conversion"]["income"], profit, .01)
        for k, c in values["scenarios"].items():
            audit.compare("operating_cash", k, c["dcf"]["fcf_conversion"], cash/profit, 1e-8)
            for q, original in zip(c["funded_quarters"], f.projections[k]["quarters"], strict=True):
                if any(q[field] != original[field] for field in ("end_approx","operating_income","gross_margin","revenue")):
                    raise ValueError(f"{k} quarterly inputs changed")
    except (ArithmeticError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
        audit.add("block", "market_inputs", f"Cannot verify NVIDIA forecast or filings ({exc}).")


def prices(audit, value, cases, packet):
    method = value["method"]
    model = method["market_model"]
    route = method["assignment"]
    if (model != packet.get("market_model") or model["version"] != MODEL or model["normalized_tax"] != .17
            or route["price_model"] != MODEL or route["check_policy"] != MODEL or method["selected"] != PRIMARY
            or route["primary"] != PRIMARY or route["check"] != CHECK or value["horizon_months"] != 12
            or model["period"] != method["financial_end"] or model["spot"] != value["price_at"]
            or model["quote_date"] != method["price_date"] or method.get("operating_check")):
        raise ValueError("NVIDIA pricing inputs differ from review")
    base = model["cases"]["base"]
    opening = model["spot"] * model["opening_shares"] + model["opening_debt"]
    pe = model["spot"] / base["first_eps"]
    gross = opening / base["first_gross_profit"]
    trailing = opening / model["filed_gross"]
    for key, expected in (("pe", pe), ("gross_multiple", gross), ("trailing_gross_multiple", trailing),
                          ("first_eps", base["first_eps"]), ("first_gross_profit", base["first_gross_profit"])):
        audit.compare("market_anchor", key, model[key], expected, 1e-7)
    for bounds in (model["pe_bounds"], model["gross_bounds"]):
        if bounds["pairs"] < 24 or not 0 < bounds["low"] < 1 < bounds["high"]:
            raise ValueError("NVIDIA historical multiple stress unsupported")
    lower, upper = model["gross_bounds"]["low"], model["gross_bounds"]["high"]
    recovery = max(1., (1+model["median_gross_multiple"]/trailing)/2)
    for k in CASES:
        x, c = model["cases"][k], cases[k]
        if (c["w_dcf"] != 0 or c["multiple"] != x["primary"] or c["check_price"] != x["check"]
                or c["multiple_pe"] != x["pe"] or x["net_debt"] != model["opening_debt"]
                or min(x["shares"], x["eps"], x["gross_profit"], x["continuation_factor"]) <= 0):
            raise ValueError("Invalid NVIDIA market cases")
        factor = x["continuation_factor"]/base["continuation_factor"]
        applied = pe * max(model["pe_bounds"]["low"], min(model["pe_bounds"]["high"], factor))
        gp = gross * dict(bear=lower, base=1., bull=min(recovery, upper))[k]
        for field, expected in (("pe", applied), ("gross_multiple", gp), ("primary", applied*x["eps"]),
                                ("check", (gp*x["gross_profit"] - x["net_debt"])/x["shares"]),
                                ("unchanged_pe_price", pe*x["eps"]),
                                ("unchanged_gross_price", (gross*x["gross_profit"]-x["net_debt"])/x["shares"])):
            audit.compare("market_price", k+" "+field, x[field], expected,
                          1e-7 if field in ("pe","gross_multiple") else .00501)
    audit.measures["market_cases"] = len(CASES)
