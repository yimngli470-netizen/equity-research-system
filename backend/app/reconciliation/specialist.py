"""Audit a specialist target against live sources before release and its own receipt thereafter."""
from app.forecast.model import _add_months
from app.valuation_model import specialist_pricing as model
from app.valuation_model.review import check_review
from app.valuation_model.routes import route_for
from .audit import CASES, iso

VERSIONS = {v[0] for v in model.MODELS.values()} | {model.ASML_V1[0]}


def identified(method):
    return ("specialist_model" in method
            or "specialist_id" in (method.get("scenario_packet") or {})
            or (method.get("assignment") or {}).get("price_model") in VERSIONS)


def _scenarios(expected):
    return {name: dict(blended=c["target"], eps_at_horizon=c["forward_eps_proxy"], check_price=c["check_price"])
            for name, c in expected["cases"].items()}


async def inputs(audit, db, ticker, forecast_id, values, at):
    """Check the close, matched statement/FX, and plan again after the judge call."""
    method = values["method"]
    if forecast_id is not None:
        audit.add("block", "forecast_identity", "The specialist valuation cannot consume an industrial forecast.")
    if not values["scenarios"] and method.get("status") == "unavailable":
        return
    try:
        route = model.pricing_route(ticker, route_for(ticker))
        expected = await model.build(db, ticker, route, at=at, quote_day=iso(method["price_date"]),
                                     close=values["price_at"], horizon_months=values["horizon_months"])
        if (route != method["assignment"] or expected != method["specialist_model"]
                or _scenarios(expected) != values["scenarios"]):
            raise ValueError("Changed source or scenario.")
    except (ArithmeticError, KeyError, TypeError, AttributeError, ValueError, IndexError):
        audit.add("block", "specialist_inputs", "Specialist inputs no longer match the qualified sources and price.")


def prices(audit, value, judge):
    """Replay the saved arithmetic. The challenger is diagnostic and has zero target weight."""
    from app.valuation_model.target import scenario_summary
    method = value["method"]
    ready = method.get("status") == "ready"
    if not ready and value.get("price_target") is None and not value.get("scenarios"):
        return
    try:
        expected = model.replay(method["specialist_model"])
        route = method["assignment"]
        packet = model.packet(method, expected)
        if (not model.applies(expected["ticker"], route)
                or route != model.pricing_route(expected["ticker"], route, version=expected["version"])
                or route.get("price_model") != expected["version"]
                or method.get("reference_check") != expected["reference"]
                or method.get("scenario_packet") != packet
                or method.get("financial_end") != expected["period"]
                or method.get("earnings_basis") != expected["earnings_basis"]
                or method.get("target_basis") != expected["selected"]
                or any(method.get(k) != expected[k] for k in ("selected", "valuation_date", "price_date", "target_date"))
                or value["price_at"] != expected["price"] or str(value["as_of"]) != expected["valuation_date"]
                or value["horizon_months"] != 12 or method["earnings_start"] != expected["target_date"]
                or iso(method["earnings_end"]) != _add_months(iso(expected["target_date"]), 12)):
            raise ValueError("Changed specialist identity, source, horizon or price.")
        if (value.get("forecast_as_of") is not None or value.get("fair_value") is not None
                or value.get("modes") or method.get("market_model") or method.get("disagreement")
                or value["scenarios"] != scenario_summary(_scenarios(expected))):
            raise ValueError("Changed specialist scenario prices, earnings basis or pricing method.")
        audit.measures.update(specialist_id=packet["specialist_id"], specialist_period=expected["period"],
                              specialist_version=expected["version"], priced_cases=3)
        if not ready:
            if value.get("price_target") is not None or value.get("upside") is not None:
                raise ValueError("An unreviewed valuation cannot carry a weighted target.")
            return
        if check_review(judge, packet) or judge.get("reviewed_scenarios") != packet:
            raise ValueError("Missing acceptance of the exact dated specialist cases.")
        raw, weights = judge["scenario_probabilities"], value["probabilities"]
        total = sum(raw[k] for k in ("bull", "base", "bear"))
        if (weights.get("source") != "judge" or set(weights) != {*CASES, "source"}
                or any(weights[k] != raw[k] / total for k in CASES)):
            raise ValueError("Weights differ from the reviewed probabilities.")
        target = sum(weights[k] * expected["cases"][k]["target"] for k in CASES)
        audit.compare("weighted_price", "Specialist target", value["price_target"], round(target, 2), .000001)
        audit.compare("upside", "Price change", value["upside"], round(target / expected["price"] - 1, 4), .000001)
        if not any(f["level"] == "block" for f in audit.findings):
            audit.measures["weighted_target"] = round(target, 2)
    except (ArithmeticError, KeyError, TypeError, ValueError, AttributeError, IndexError) as exc:
        audit.add("block", "specialist_pricing", str(exc) if type(exc) is ValueError else
                  "Incomplete specialist valuation inputs.")


def publication(audit, run, facts, body, value):
    """The archive is self-contained. A later quote, filing or editable target cannot alter it."""
    method = value.get("method") or {}
    saved = method.get("specialist_model") or {}
    if not saved and not body.get("specialist_id") and not body.get("targets") and not value.get("scenarios"):
        return
    try:
        quote = facts["prior_daily_close"]
        checks = method["reconciliation"]
        if (run.ticker != saved["ticker"] or facts["company"]["ticker"] != run.ticker
                or str(run.as_of) != saved["valuation_date"] or body.get("forecast_id") is not None
                or not body.get("specialist_id") or body["specialist_id"] != audit.measures.get("specialist_id")
                or body["specialist_basis"] != saved["basis"] or body["specialist_id"] != checks["measures"]["specialist_id"]
                or checks["measures"].get("weighted_target") != value.get("price_target")
                or body["valuation_day"] != saved["valuation_date"] or body["price_date"] != saved["price_date"]
                or quote["date"] != saved["price_date"] or quote["price"] != saved["price"]
                or body["target_date"] != saved["target_date"] or body["selected_method"] != saved["selected"]
                or any(body[k] != method[k] for k in ("status", "assignment"))
                or any(body[k] != value[k] for k in ("price_at", "scenarios", "probabilities"))):
            raise ValueError
        rows = {q["period_end_date"]: q for q in facts.get("financials") or []}
        releases = [d["period_end"] for d in facts.get("issuer_disclosures") or []
                    if d.get("kind") == "earnings_release" and d.get("period_end")]
        if any(d > saved["period"] for d in [*rows, *releases]):
            raise ValueError
        if saved["kind"] == "bank":
            for q in saved["inputs"]["quarters"]:
                row = rows[q["end"]]
                if (row["source"] != "edgar" or row["filed_date"] != q["filed"]
                        or row["net_income"] != q["income"] or row["total_equity"] != q["equity"]):
                    raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        audit.add("block", "specialist_identity", "The House report differs from its dated specialist evidence.")
        audit.measures.pop("weighted_target", None)
