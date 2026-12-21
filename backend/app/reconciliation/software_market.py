"""Reconcile the two software issuers' filed inputs and replay their dated prices."""
from app.valuation_model.software_market import MODELS, TAX, applies, load_market
from .audit import CASES, iso, numeric


async def inputs(audit, db, ticker, forecast_id, values, at):
    from sqlalchemy import select
    from app.forecast.issuer_guidance import guidance_sources
    from app.models.financial import Financial
    from app.models.forecast import Forecast
    from app.valuation_model.cash_budget import cash_inputs
    from app.valuation_model.software_cash import prepare, reviewed_liquidity

    method = values["method"]
    try:
        f = await db.get(Forecast, forecast_id)
        if ticker not in MODELS or not f or f.ticker != ticker:
            raise ValueError("wrong issuer or forecast")
        expected = await load_market(db, f, values["scenarios"], values["price_at"],
                                     iso(method["price_date"]), at, iso(method["financial_end"]))
        history = (await db.scalars(select(Financial).where(Financial.ticker == ticker)
                                    .order_by(Financial.period_end_date.desc()).limit(12))).all()
        budget = cash_inputs(history, await guidance_sources(db, ticker), at)
        prepare(ticker, budget, history[0], iso(method["price_date"]), at)
        if budget != method["cash_budget"]:
            raise ValueError("cash history or guidance changed")
        if ticker == "MSFT" and (not reviewed_liquidity(method["scenario_packet"])
                or method["scenario_packet"]["reserve_tests"] != method["reserve_tests"]):
            raise ValueError("liquidity differs from review")
        rows = history[:4]
        if (method["market_model"] != expected or expected["ticker"] != ticker
                or len(rows) != 4 or rows[0].period_end_date != iso(expected["period"])
                or rows[0].filed_date != iso(expected["filed"])
                or any(row.source != "edgar" for row in rows)
                or any(not 80 <= (a.period_end_date - b.period_end_date).days <= 100
                       for a, b in zip(rows, rows[1:]))):
            raise ValueError("market inputs or trailing filing periods differ")
        # Filing panel amounts are in millions. Allow rounding across four quarter rows.
        for field, key in (("filed_sales", "revenue"), ("filed_gross", "gross_profit"),
                           ("filed_cfo", "operating_cash_flow"), ("filed_operating", "operating_income")):
            audit.compare("market_history", key, expected[field], sum(getattr(row, key) for row in rows)/1e6, 2.)
        audit.compare("market_history", "Opening diluted shares", expected["opening_shares"],
                      rows[0].shares_outstanding/1e6, .01)
        for name in CASES:
            if values["scenarios"][name]["valuation_inputs"] != f.assumptions["scenarios"][name]["valuation_inputs"]:
                raise ValueError(f"{name} cash assumptions changed")
            funded = values["scenarios"][name]["funded_quarters"]
            margins = f.assumptions["scenarios"][name]["gross_margin_path"]
            for q, original, margin in zip(funded, f.projections[name]["quarters"], margins, strict=True):
                if (not numeric(margin) or not 0 < margin <= 1 or q["gross_margin"] != round(margin, 4)
                        or any(q[key] != original[key] for key in
                               ("end_approx", "operating_income", "net_income", "gross_margin", "revenue"))):
                    raise ValueError(f"{name} quarterly inputs changed")
    except (ArithmeticError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
        audit.add("block", "market_inputs", f"Cannot verify {ticker} forecast or filings ({exc}).")


def _factors(bounds):
    low, high = bounds["low"], bounds["high"]
    if (type(bounds["pairs"]) is not int or bounds["pairs"] < 24
            or not numeric(low) or not numeric(high) or not 0 < low < 1 < high):
        raise ValueError("Insufficient two-sided historical multiple changes")
    return dict(bear=low, base=1., bull=high)


def prices(audit, value, cases, packet):
    method = value["method"]
    model, route = method["market_model"], method["assignment"]
    ticker = model["ticker"]
    if not applies(ticker, route):
        raise ValueError("Wrong issuer or software valuation profile")
    version, primary, check = MODELS[ticker]
    msft = ticker == "MSFT"
    if (model != packet.get("market_model") or model["version"] != version
            or model.get("normalized_tax") != (TAX if msft else None)
            or route["price_model"] != version or method["selected"] != primary
            or route["primary"] != primary or route["check"] != check
            or model["primary_label"] != primary or model["check_label"] != check
            or method.get("explicit_reinvestment") is not True or packet.get("explicit_reinvestment") is not True
            or value["horizon_months"] != 12 or model["period"] != method["financial_end"]
            or model["spot"] != value["price_at"] or model["quote_date"] != method["price_date"]
            or method.get("operating_check")):
        raise ValueError(f"{ticker} pricing inputs differ from review")

    gross_factors = _factors(model["gross_bounds"])
    other_factors = _factors(model["secondary_bounds"])
    base = model["cases"]["base"]
    first, metric, multiple = ("first_eps", "eps", "pe") if msft else ("first_ocf", "ocf", "cash_multiple")
    if (not numeric(model["opening_debt"]) or
            not all(numeric(v) and v > 0 for v in (model["spot"], model["opening_shares"],
                                                   base[first], base["first_gross_profit"]))):
        raise ValueError(f"Invalid {ticker} opening inputs")
    equity = model["spot"] * model["opening_shares"]
    gross_anchor = (equity + model["opening_debt"]) / base["first_gross_profit"]
    other_anchor = (model["spot"] if msft else equity) / base[first]
    for name in CASES:
        x, c = model["cases"][name], cases[name]
        if (c["w_dcf"] != 0 or c["multiple"] != x["primary"] or c["check_price"] != x["check"]
                or c.get("multiple_pe") != (x["pe"] if msft else None)
                or not all(numeric(x[k]) and x[k] > 0 for k in (first, metric, multiple, "shares",
                       "first_gross_profit", "gross_profit", "gross_multiple", "primary", "check"))):
            raise ValueError(f"Invalid {ticker} {name} market case")
        gross = gross_anchor * gross_factors[name]
        other = other_anchor * other_factors[name]
        audit.compare("market_anchor", name + " EV/gross profit", x["gross_multiple"], gross, 1e-7)
        audit.compare("market_anchor", name + " " + multiple, x[multiple], other, 1e-7)
        gross_price = (gross*x["gross_profit"] - model["opening_debt"]) / x["shares"]
        other_price = other*x[metric] if msft else other*x[metric] / x["shares"]
        audit.compare("market_price", name + " " + primary, x["primary"], other_price if msft else gross_price, .00501)
        audit.compare("market_price", name + " " + check, x["check"], gross_price if msft else other_price, .00501)
    audit.measures["market_cases"] = len(CASES)
