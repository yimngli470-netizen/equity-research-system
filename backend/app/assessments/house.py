"""Publish the house conclusion alongside the independent reports for the same request."""
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select

from app.accountability.store import utcnow
from app.assessments.history import record_report
from app.models.assessment import AssessmentRun, AssessmentReport


async def check_run(db, ticker, run_id):
    run = await db.get(AssessmentRun, run_id)
    if not run or run.ticker != ticker or run.origin == "archived_vintage":
        raise ValueError("Unknown pipeline run for this ticker")
    return run


async def publish_decision(db, run_id, decision, target, judge, *, valuation_row=None):
    run = await check_run(db, decision.ticker, run_id)
    target = target or {}
    method = target.get("method") or {}
    dated = []
    if method.get("status") == "ready" and target.get("price_target") is not None and method.get("target_date"):
        dated.append({"date": method["target_date"], "usd": target["price_target"]})
    body = {"targets": dated, "method_disagreement": method.get("disagreement"),
            "selected_method": method.get("selected"), "assignment": method.get("assignment"), "risk_flags": decision.risk_flags,
            "judge_leaning": (judge or {}).get("leaning"), "valuation_day": str(decision.date), "report_markdown": decision.reasoning, "confidence": decision.confidence,
            "price_at": target.get("price_at"), "price_date": method.get("price_date"),
            "status": method.get("status", "unavailable"), "issues": method.get("issues", []),
            "forecast_id": (method.get("scenario_packet") or {}).get("forecast_id"),
            "probabilities": target.get("probabilities"), "scenarios": target.get("scenarios")}
    packet = method.get("scenario_packet") or {}
    if packet.get("specialist_id"):
        body.update(specialist_id=packet["specialist_id"], specialist_basis=method["specialist_model"]["basis"])
    body["valuation_version"] = method.get("version")
    body["peer_aggregation"] = method.get("peer_aggregation")
    body["scale_version"] = method.get("scale_version")
    body["target_date"] = method.get("target_date")
    body["reverse_dcf"] = packet.get("reverse_dcf")
    # Save only a response to this exact packet. Other analysts never see it.
    if judge and judge.get("reviewed_scenarios") == packet:
        review = judge.get("scenario_review") or {}
        if isinstance(review, dict):
            body["gap_review"] = {k: review[k].strip() for k in ("gap_driver", "resolution_test")
                                  if isinstance(review.get(k), str) and review[k].strip()}
    from app.models.accountability import ResearchEvidence
    from app.reconciliation.service import house_checks
    facts = (await db.get(ResearchEvidence, run.evidence_id)).payload
    checks = await house_checks(db, run, facts, decision.final_signal, body, judge or {}, target)
    body["reconciliation"] = checks.snapshot()
    # Calculation only, after the binding verdict and official targets are final.
    from app.valuation_model.market_outlook import for_publication
    outlook, receipt = for_publication(valuation_row, run, body, target)
    if outlook:
        body["market_outlook"] = outlook
    from app.valuation_model.fundamental import matches
    value = method.get("fundamental_value")
    if (isinstance(value, dict) and value.get("reconstructed") is False and value.get("status") == "ready"
            and run.as_of == decision.date and str(decision.date) == target.get("as_of")
            and dated and not any(f["level"] == "block" for f in body["reconciliation"]["findings"])
            and matches(decision.ticker, target, value)):
        body["fundamental_value"] = value
    from app.assessments.conditional import forecast
    body["conditional_forecast"] = forecast(run, body, target, judge, valuation_row, today=run.as_of)
    previous = await db.scalar(select(AssessmentReport.attempt).where(
        AssessmentReport.run_id == run_id, AssessmentReport.author == "house")
        .order_by(AssessmentReport.attempt.desc()).limit(1))
    return await record_report(db, run_id, "house", attempt=(previous or 0) + 1,
        status="published", model="House", event_at=utcnow(), verdict=decision.final_signal,
        body=jsonable_encoder(body), evidence=jsonable_encoder({"starting_evidence": run.evidence_id, "valuation": target,
                            "judge": judge, "risk_flags": decision.risk_flags, "decision": body,
                            "market_calculation": receipt}))


async def record_failure(session, key, error, limited=False):
    """A failed substage after a successful publication must never erase that call."""
    from app.accountability.store import lock
    async with session.begin() as db:
        await lock(db, f"assessment-report:{key}:house")
        last = await db.scalar(select(AssessmentReport).where(
            AssessmentReport.run_id == key, AssessmentReport.author == "house")
            .order_by(AssessmentReport.attempt.desc()).limit(1))
        if last and last.status == "published":
            return
        info = {"error": str(error or "House decision unavailable")[:700], "usage_limited": limited}
        await record_report(db, key, "house", status="failed", model="House", verdict=None,
                            attempt=last.attempt + 1 if last else 1, event_at=utcnow(),
                            body=info, evidence=info)
