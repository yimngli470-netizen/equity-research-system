"""Apply current entry checks to the live view only. History keeps issued decisions."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.decision.engine import entry_support
from app.decision.presentation import house_view


def current_view(signal, leaning, reasoning, day, target):
    view = house_view(signal, leaning, reasoning)
    if view and view["entry"] == "Eligible":
        if (target or {}).get("as_of") != str(day) or entry_support(target) is not True:
            return dict(view, entry="Deferred", label="Needs review", review="valuation")
    return view


async def latest_price_target(db: AsyncSession, ticker: str) -> dict | None:
    from app.models.price_target import PriceTarget
    from app.valuation_model.presentation import price_target_payload
    from app.models.financial import Financial

    pt = (
        await db.execute(
            select(PriceTarget).where(PriceTarget.ticker == ticker)
            .order_by(PriceTarget.as_of.desc()).limit(1)
        )
    ).scalar_one_or_none()
    if pt is None:
        return None
    latest_end = (await db.execute(select(Financial.period_end_date)
        .where(Financial.ticker == ticker).order_by(Financial.period_end_date.desc()).limit(1))).scalar_one_or_none()
    from app.valuation_model.notice import matching_review, valuation_notice
    value = price_target_payload(pt, latest_financial_end=latest_end)
    if review := await matching_review(db, ticker, value):
        value["notice"] = valuation_notice(value["method"], review)
    if value.get("price_target") is None:
        from app.valuation_model.routes import route_for
        from app.valuation_model.specialist import specialist_check
        # Current reference only. Never hydrate a dated assessment with a newer filing.
        route = route_for(ticker)
        check = await specialist_check(db, ticker, route)
        value["reference_check"] = check
        if (check or {}).get("outlook"):
            model = check["outlook"]
            stale = model["historical"]
            value["notice"] = dict(
                title="Historical scenario test" if stale else "Scenario test only",
                reason=(f"Inputs cover {model['as_of']}. Latest stored close {model['latest_close']}."
                        if stale else "Three unweighted cases are available. No investment rating follows from them."),
                action="Updated inputs and model validation are required." if stale else
                       "The model needs an independent track record before it can inform an entry.")
        elif check and value["method"].get("status") == "unavailable":
            value["notice"] = valuation_notice(value["method"], current_route=route)
    if not value.get("reference_check"):
        from app.valuation_model.trials import current_trial
        trial = current_trial(ticker, pt.as_of, latest_end)
        if trial:
            value["model_trial"] = trial
    return value
