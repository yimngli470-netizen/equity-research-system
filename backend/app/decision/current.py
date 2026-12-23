"""Apply current entry checks to the live view only. History keeps issued decisions."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.decision.engine import entry_support
from app.decision.presentation import house_view


def current_view(signal, leaning, reasoning, day, target):
    view = house_view(signal, leaning, reasoning)
    if (view and view["review"] == "adjusted_eps" and view["entry"] == "Deferred"
            and target and target.get("as_of") == str(day) and target.get("eps_evidence_recheck")
            and (target.get("method") or {}).get("disagreement")):
        return dict(view, review="method_disagreement")
    if view and view["entry"] == "Eligible":
        if (target or {}).get("as_of") != str(day) or entry_support(target) is not True:
            return dict(view, entry="Deferred", label="Needs review", review="valuation")
    return view


async def _recheck_disclosed_eps(db, ticker, value):
    """Attach a dated EPS explanation without changing the decision or the sealed judge.

    Only the original disclosure-based rule below may return a proof for
    current_view. It still requires identical passages and a separate hold.
    """
    from app.ingestion.earnings_disclosures import house_disclosures
    from app.measurement.adjusted_eps import IssuerEps, latest_issuer_eps
    from app.measurement.eps_periods import profit_comparison
    from app.models.analysis import AnalysisReport
    from app.valuation_model.review import review_packet

    packet = value["method"].get("scenario_packet")
    if not packet:
        return
    judge = await db.scalar(select(AnalysisReport).where(
        AnalysisReport.ticker == ticker, AnalysisReport.agent_type == "judge")
        .order_by(AnalysisReport.run_date.desc(), AnalysisReport.id.desc()).limit(1))
    if not judge or str(judge.run_date) != value.get("as_of"):
        return
    fp = judge.input_fingerprint or {}
    report = judge.report or {}
    if (fp.get("scenario_packet") != review_packet(packet)
            or fp.get("scenario_packet") != report.get("reviewed_scenarios")):
        return
    review = report.get("adjusted_eps_review")
    if isinstance(review, dict):
        if review.get("status") in ("verified", "warning", "blocked"):
            value["eps_review"] = dict(status=review["status"], summary=review["summary"],
                                       url=review.get("url"), historical=False)
        return
    claims = report.get("unsupported_adjusted_eps_claims")
    if not report.get("adjusted_eps_review_required") or not isinstance(claims, list) or not claims:
        return
    facts = await latest_issuer_eps(db, ticker)
    # Show a diagnostic only for the original release. Never issue a new
    # recommendation or use this result for eligibility, history or trades.
    if (facts.url and facts.filed and facts.filed <= str(judge.run_date)
            and fp.get("adjusted_eps") == facts.marker()):
        from app.measurement.eps_review import assess
        review = assess(report, facts, historical=True)["adjusted_eps_review"]
        value["eps_review"] = dict(status=review["status"], summary=review["summary"],
                                   url=facts.url, historical=True)
        return
    if fp.get("adjusted_eps") != IssuerEps().marker():
        value["eps_review"] = dict(status="warning", historical=True,
                                   summary="The current EPS evidence differs from the saved extract. "
                                           "The next full run will check a fresh filing snapshot.")
        return
    if not value["method"].get("disagreement"):
        return
    if not facts.url or facts.url not in (fp.get("issuer_disclosures") or []):
        return
    exhibits = [" ".join(d["excerpt"].split()) for d in await house_disclosures(db, ticker, judge.run_date)
                if d["source_url"] == facts.url and d["date"] == facts.filed]
    if len(exhibits) != 1:
        return
    for claim in claims:
        proof = isinstance(claim, str) and profit_comparison(claim, facts)
        if not proof or proof[0] not in exhibits[0]:
            return
    return {"filed": facts.filed, "url": facts.url, "claims": len(claims)}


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
    if value["method"].get("status") == "ready" and value.get("price_target") is not None:
        from app.valuation_model.price_sensitivity import pricing_test
        if comparison := pricing_test(pt):
            value["pricing_test"] = comparison
            from app.valuation_model.market_outlook import market_outlook
            preview, _ = market_outlook(pt)
            if preview:
                value["market_outlook"] = preview
    proof = await _recheck_disclosed_eps(db, ticker, value)
    if proof and value["method"].get("status") == "review_required":
        value["eps_evidence_recheck"] = proof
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
