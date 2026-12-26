"""Translate the house investment thesis, valuation and fundamental risks into a 1–3 year rating."""

import logging
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.decision.presentation import DEFERRALS, METHOD_DEFERRAL, EPS_DEFERRAL, FINANCIAL_DEFERRAL, VALUATION_DEFERRAL
from app.reconciliation.audit import numeric
from app.decision.risk_flags import RiskFlag, evaluate_risk_flags
from app.decision.sizing import compute_position_size
from app.models.analysis import AnalysisReport
from app.models.decision import StockDecision
from app.models.score import QuantFeature, StockScore
from app.models.stock import Stock

logger = logging.getLogger(__name__)

SIGNAL_LEVELS = ["SELL", "REDUCE", "HOLD", "BUY", "STRONG_BUY"]
CONFIDENCE_LEVELS = ["low", "moderate", "high"]


def _min_confidence(a: str, b: str | None) -> str:
    """The lower of two confidence levels (b may be None = no constraint)."""
    if b is None:
        return a
    return CONFIDENCE_LEVELS[min(
        CONFIDENCE_LEVELS.index(a) if a in CONFIDENCE_LEVELS else 1,
        CONFIDENCE_LEVELS.index(b) if b in CONFIDENCE_LEVELS else 1,
    )]


def _downgrade_signal(signal: str, steps: int = 1) -> str:
    """Downgrade a signal by N steps."""
    idx = SIGNAL_LEVELS.index(signal) if signal in SIGNAL_LEVELS else 2
    new_idx = max(0, idx - steps)
    return SIGNAL_LEVELS[new_idx]


def _cap_signal(signal: str, max_signal: str) -> str:
    """Cap a signal at a maximum level."""
    idx = SIGNAL_LEVELS.index(signal) if signal in SIGNAL_LEVELS else 2
    max_idx = SIGNAL_LEVELS.index(max_signal) if max_signal in SIGNAL_LEVELS else 2
    return SIGNAL_LEVELS[min(idx, max_idx)]


def _assess_confidence(
    feature_count: int,
    flags: list[RiskFlag],
    scores: dict[str, float],
) -> str:
    """Assess confidence in the signal based on data completeness and flags."""
    # Low confidence if few features (missing agent reports)
    if feature_count < 35:
        return "low"

    # Low confidence if many flags
    critical_count = sum(1 for f in flags if f.level == "critical")
    major_count = sum(1 for f in flags if f.level == "major")

    if critical_count >= 2:
        return "low"
    if critical_count >= 1 or major_count >= 3:
        return "moderate"

    # Check for extreme scores (very high conviction either way)
    composite_values = list(scores.values())
    if all(v > 0.7 for v in composite_values) or all(v < 0.3 for v in composite_values):
        return "high"

    # Decent data coverage, not too many flags
    if feature_count >= 45 and major_count <= 1:
        return "high"

    return "moderate"


def _apply_judge_gate(signal: str, judge: dict) -> tuple[str, str | None, list[str]]:
    """The dialectic judge (2.1) binds the decision: a bearish or low-conviction verdict caps the
    signal (and confidence), so a high quant screen can't ship as a strong buy the analyst doubts.
    Only ever *lowers* the signal — never raises it. Returns (signal, confidence_ceiling, notes)."""
    notes: list[str] = []
    leaning = str(judge.get("leaning") or "").lower()
    conviction = judge.get("conviction")

    leaning_cap = {"strong_bear": "REDUCE", "bear": "HOLD", "neutral": "HOLD"}.get(leaning)
    if leaning_cap:
        capped = _cap_signal(signal, leaning_cap)
        if capped != signal:
            notes.append(f"judge leaning '{leaning}' caps signal to {leaning_cap}")
        signal = capped

    ceiling: str | None = None
    if isinstance(conviction, (int, float)):
        if conviction < 0.35:
            capped = _cap_signal(signal, "HOLD")
            if capped != signal:
                notes.append(f"judge conviction {conviction:.2f} (<0.35) caps signal to HOLD")
            signal, ceiling = capped, "low"
        elif conviction < 0.5:
            capped = _cap_signal(signal, "BUY")
            if capped != signal:
                notes.append(f"judge conviction {conviction:.2f} (<0.5) caps STRONG_BUY to BUY")
            signal, ceiling = capped, "moderate"
        elif conviction < 0.6:
            ceiling = "moderate"
    return signal, ceiling, notes


def entry_support(target):
    """Return None for unverified prices and False for a reviewed price with no upside.

    The valuation pipeline only certifies a weighted target after it matches the
    dated, judge-approved cases. Never use an unreviewed preview or a Street price.
    """
    target = target or {}
    method = target.get("method") or {}
    checks = method.get("reconciliation") or {}
    approved = (checks.get("measures") or {}).get("weighted_target")
    price, quote, upside = (target.get(k) for k in ("price_target", "price_at", "upside"))
    if (method.get("disagreement") or method.get("status") != "ready" or not all(numeric(n) for n in (approved, price, quote, upside))
            or min(quote, price) <= 0 or price != approved
            or any(f["level"] == "block" for f in checks.get("findings", []))
            or abs(price / quote - 1 - upside) > .000051 + .0051 / quote):
        return None
    if method.get("market_model"):
        # A market re-rating can support a forecast even when the funded cash
        # economics do not support committing new capital at the current quote.
        measures = checks.get("measures") or {}
        cash_value = measures.get("fair_value")
        if (measures.get("market_cases") != 3 or not numeric(cash_value)
                or cash_value != target.get("fair_value")):
            return None
        if (method["market_model"].get("capital_conflict") or cash_value <= quote
                or method["market_model"].get("external_equity")
                or method["market_model"].get("needs_corporate_bonds")):
            return False
    return price > quote and upside > 0


def investment_view(raw, flags, judge, confidence, target):
    """One 1–3 year action. Price momentum informs the screen/confidence, not a second veto."""
    checks = ((target or {}).get("method") or {}).get("reconciliation") or {}
    if any(f["level"] == "block" for f in checks.get("findings", [])):
        return "HOLD", "low", FINANCIAL_DEFERRAL
    views = {"strong_bear": "SELL", "bear": "REDUCE", "neutral": "HOLD",
             "bull": "BUY", "strong_bull": "STRONG_BUY"}
    leaning = (judge or {}).get("leaning")
    signal = views.get(leaning)
    reasons = []
    if signal is None:
        signal = "HOLD"
        confidence = "low"
        reasons.append("A current directional house thesis is unavailable. Defer opening or adding until the business case is established.")
    else:
        factors = judge.get("decisive_factors")
        first = next((item.strip() for item in factors if isinstance(item, str) and item.strip()), "") if isinstance(factors, list) else ""
        reasons.append(first or f"The judge's investment thesis is {leaning.replace('_', ' ')}.")
        if (SIGNAL_LEVELS.index(raw) - 2) * (SIGNAL_LEVELS.index(signal) - 2) < 0:
            confidence = _min_confidence(confidence, "moderate")
            if signal == "STRONG_BUY":
                signal = "BUY"
            reasons.append("The underlying screen points the other way, reducing conviction.")
        signal, ceiling, _ = _apply_judge_gate(signal, judge)
        confidence = _min_confidence(confidence, ceiling)
    fundamental = [f for f in flags if f.category != "momentum" and f.rule != "negative_sentiment"]
    critical = [f for f in fundamental if f.level == "critical"]
    if critical:
        signal = _cap_signal(signal, "HOLD")
        reason = critical[0].message if critical[0].rule != "ai_overvalued" else "The valuation model indicates a material premium to fair value"
        if critical[0].rule == "ai_overvalued" and ((target or {}).get("method") or {}).get("market_model"):
            reason = ("The valuation analyst questions whether cash after reinvestment supports today's price. "
                      "The 12-month target estimates what investors may pay for the business")
        reasons.append(reason.rstrip(".") + ".")
    # A single economic risk can fire several checks. Count each category only once.
    major = {f.category for f in fundamental if f.level == "major"} - {f.category for f in critical}
    if major and signal in ("BUY", "STRONG_BUY"):
        signal = _downgrade_signal(signal, min(SIGNAL_LEVELS.index(signal) - SIGNAL_LEVELS.index("HOLD"), len(major)))
        reasons.append("Material " + " and ".join(sorted(major)) + " risks temper the positive thesis.")
    if (judge or {}).get("adjusted_eps_review_required"):
        return "HOLD", "low", EPS_DEFERRAL
    action = (judge or {}).get("investment_action") or {}
    if not isinstance(action, dict):
        action = {}
    mechanism = str(action.get("mechanism") or "").strip()
    if ((target or {}).get("method") or {}).get("disagreement") and not (
            signal in ("REDUCE", "SELL") and action.get("exit_basis") == "business_impairment"
            and action.get("verified_source") and mechanism):
        return "HOLD", "low", METHOD_DEFERRAL
    target_ready = target and (target.get("method") or {}).get("status") == "ready"
    if signal in ("REDUCE", "SELL"):
        impairment = action.get("exit_basis") == "business_impairment" and action.get("verified_source")
        overpriced = (action.get("exit_basis") == "valuation" and target_ready
                      and not (target["method"].get("market_model") or {}).get("external_equity")
                      and target.get("upside") is not None and target["upside"] < 0)
        if mechanism and (impairment or overpriced):
            reasons.append(mechanism)
        else:
            signal, confidence = "HOLD", "low"
            reasons.append("Evidence for trimming is incomplete. Hold existing shares and defer a new position.")
    headwind = any(f.category == "momentum" and f.level == "critical" for f in flags)
    if leaning in ("bull", "strong_bull") and (headwind or action.get("entry") in ("wait", "insufficient")):
        signal = "HOLD"
        reasons.append("The ownership thesis is positive. Hold existing shares and wait before initiating or adding."
                       + (" The sustained price decline warrants caution on entry." if headwind else ""))
        if action.get("entry") == "insufficient":
            confidence = "low"
        trigger = action.get("review_trigger")
        if isinstance(trigger, str) and trigger.strip():
            reasons.append("Revisit entry when this condition can be assessed: " + trigger.strip())
    if signal in ("BUY", "STRONG_BUY"):
        support = entry_support(target)
        if support is None:
            return "HOLD", "low", VALUATION_DEFERRAL
        if not support:
            signal = "HOLD"
            if (target["method"].get("market_model") or {}).get("capital_conflict"):
                reasons.append("The base case assumes lower spending than the issuer expects next year. "
                               "Wait for evidence that the additional investment can be funded.")
            elif (target["method"].get("market_model") or {}).get("external_equity"):
                reasons.append("Wait for evidence that the investment program can be financed. "
                               "The market prices assume hypothetical new shares to cover cash shortfalls.")
            elif (target["method"].get("market_model") or {}).get("needs_corporate_bonds"):
                reasons.append("Wait for confirmation that spending can be funded without selling corporate bonds.")
            elif target.get("upside", 0) > 0 and target["method"].get("market_model"):
                reasons.append("The market target suggests upside, but projected cash after reinvestment "
                               "does not cover the current price at the modeled cost of equity. Wait before adding.")
            else:
                reasons.append("The reviewed target offers no positive price return at this quote. Wait before adding.")
    return signal, confidence, "Investment view (1–3 years). " + " ".join(reasons)


@dataclass
class DecisionResult:
    ticker: str
    date: date
    raw_signal: str
    raw_composite: float
    final_signal: str
    confidence: str
    risk_flags: list[dict]
    reasoning: str
    scores: dict[str, float]
    created_at: datetime | None = None  # actual run timestamp (not the date-only `date`)
    judge_leaning: str | None = None
    judge_conviction: float | None = None
    position_sizing: dict | None = None
    price_target: dict | None = None


async def run_decision(
    db: AsyncSession,
    ticker: str,
    *, run_id: str | None = None,
) -> DecisionResult:
    """Run the decision engine for a ticker.

    Requires scoring to have been run first (reads from stock_scores + quant_features).
    """
    today = date.today()
    if run_id:
        from app.assessments.house import check_run
        await check_run(db, ticker, run_id)

    # Fetch latest score
    score_result = await db.execute(
        select(StockScore)
        .where(StockScore.ticker == ticker)
        .order_by(StockScore.date.desc())
        .limit(1)
    )
    score = score_result.scalar_one_or_none()

    if not score:
        raise ValueError(f"No score found for {ticker}. Run scoring first.")

    scores = {
        "growth": score.growth_score,
        "profitability": score.profitability_score,
        "valuation": score.valuation_score,
        "momentum": score.momentum_score,
        "sentiment": score.sentiment_score,
        "risk": score.risk_score,
        "event": score.event_score,
    }
    raw_signal = score.signal
    raw_composite = score.composite_score

    # Fetch latest features as a flat dict
    feat_result = await db.execute(
        select(QuantFeature)
        .where(QuantFeature.ticker == ticker, QuantFeature.category != "validation")
        .order_by(QuantFeature.date.desc())
        .limit(100)
    )
    all_features = feat_result.scalars().all()

    # Only use the latest date
    features: dict[str, float] = {}
    feature_count = 0
    if all_features:
        latest_date = all_features[0].date
        for f in all_features:
            if f.date == latest_date and not f.feature_name.startswith("news_"):
                features[f.feature_name] = f.feature_value
                feature_count += 1

    # Run risk flags
    flags = evaluate_risk_flags(scores, features)

    # Assess confidence from data completeness + flags
    confidence = _assess_confidence(feature_count, flags, scores)

    # The judge supplies the starting investment thesis for the rating.
    judge = (
        await db.execute(
            select(AnalysisReport)
            .where(AnalysisReport.ticker == ticker, AnalysisReport.agent_type == "judge")
            .order_by(AnalysisReport.run_date.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    judge_report = judge.report if judge and isinstance(judge.report, dict) and "error" not in judge.report else None

    if judge_report and judge_report.get("adjusted_eps_review_required"):
        from app.measurement.adjusted_eps import latest_issuer_eps, recheck_saved_judge
        judge_report = recheck_saved_judge(judge_report, judge.input_fingerprint, await latest_issuer_eps(db, ticker))

    judge_leaning = judge_conviction = None
    if judge_report:
        judge_leaning = judge_report.get("leaning")
        jc = judge_report.get("conviction")
        judge_conviction = float(jc) if isinstance(jc, (int, float)) else None

    # Price target (roadmap 4.3): deterministic DCF + multiple blend, scenario-weighted by the
    # judge's probabilities. Best-effort; None when no forecast exists (we don't conjure numbers).
    price_target: dict | None = None
    pt_row = None
    try:
        from app.valuation_model.target import compute_price_target
        from app.valuation_model.presentation import price_target_payload
        pt_row = await compute_price_target(db, ticker, judge_report)
        if pt_row is not None:
            price_target = price_target_payload(pt_row)
    except Exception:
        logger.exception("[decision] price target failed for %s", ticker)

    final_signal, confidence, reasoning = investment_view(
        raw_signal, flags, judge_report, confidence, price_target)

    # Position sizing (roadmap 3.4): translate the binding signal into a target weight, conditioned
    # on conviction + data confidence + risk flags + sector concentration + the calibration shrink
    # (3.3). Deterministic; best-effort — a sizing hiccup must never break the decision.
    position_sizing: dict | None = None
    try:
        stock = (
            await db.execute(select(Stock).where(Stock.ticker == ticker))
        ).scalar_one_or_none()
        archetype = stock.archetype if stock else None

        # Concentration + current holding from the REAL book (6.2): how much of total capital is
        # already in this name's sector, how correlated it is with the rest of the book, and what we
        # hold today. Empty book ⇒ neutral concentration + zero current weight (the target IS the add).
        from app.portfolio.service import book_concentration
        bc = await book_concentration(db, ticker)

        if bc is not None and reasoning not in DEFERRALS:
            from app.thesis.calibration import calibration_shrink
            cal_factor, cal_note = await calibration_shrink(db, archetype)

            position_sizing = compute_position_size(
                final_signal=final_signal,
                confidence=confidence,
                conviction=judge_conviction,
                risk_flags=[f.to_dict() for f in flags],
                sector_weight=bc.sector_weight,
                corr_with_book=bc.corr_with_book,
                current_weight_pct=round(bc.held_weight * 100, 2),
                calibration_factor=cal_factor,
                calibration_note=cal_note,
            ).to_dict()
    except Exception:
        logger.exception("[decision] position sizing failed for %s", ticker)

    # Save to DB
    flag_dicts = [f.to_dict() for f in flags]

    existing = await db.execute(
        select(StockDecision).where(
            StockDecision.ticker == ticker,
            StockDecision.date == today,
        )
    )
    row = existing.scalar_one_or_none()

    if row:
        row.raw_signal = raw_signal
        row.raw_composite = raw_composite
        row.final_signal = final_signal
        row.confidence = confidence
        row.risk_flags = flag_dicts
        row.reasoning = reasoning
        row.judge_leaning = judge_leaning
        row.judge_conviction = judge_conviction
        row.position_sizing = position_sizing
        # One decision row per (ticker, date) — bump created_at so it tracks the LATEST run today,
        # not the first. The dashboard reads this as "last run".
        row.created_at = func.now()
    else:
        row = StockDecision(
            ticker=ticker,
            date=today,
            raw_signal=raw_signal,
            raw_composite=raw_composite,
            final_signal=final_signal,
            confidence=confidence,
            risk_flags=flag_dicts,
            reasoning=reasoning,
            judge_leaning=judge_leaning,
            judge_conviction=judge_conviction,
            position_sizing=position_sizing,
        )
        db.add(row)

    if run_id:
        from app.assessments.house import publish_decision
        await publish_decision(db, run_id, row, price_target, judge_report, valuation_row=pt_row)
    await db.commit()
    await db.refresh(row)  # resolve the server-side created_at...
    created_at = row.created_at  # ...and capture it now, before journaling commits expire the row

    # Thesis journal (roadmap 3.1): snapshot this verdict as the last pipeline step (run-once, not a
    # scheduler). Best-effort — journaling must never break the decision.
    try:
        from app.thesis.journal import snapshot_thesis
        await snapshot_thesis(db, ticker, decision_signal=final_signal)
    except Exception:
        logger.exception("[thesis] snapshot failed for %s", ticker)

    # Offer this run's judge kill_criteria as CANDIDATES on the standing kill-signal list. Pure
    # DB work (no LLM) and idempotent on (ticker, signal) — nothing becomes active without the
    # user accepting it in the UI. Best-effort: never break the decision.
    try:
        from app.kill_signals import sync_judge_candidates
        await sync_judge_candidates(db, ticker)
    except Exception:
        logger.exception("[kill] judge candidate sync failed for %s", ticker)

    # Grade any PAST thesis whose predictions have now come due (3.2). Cheap no-op when nothing is
    # due; an LLM grading pass only fires when a kill-criterion's by_date has passed.
    try:
        from app.thesis.grading import grade_due_theses
        await grade_due_theses(db, ticker)
    except Exception:
        logger.exception("[thesis] grading failed for %s", ticker)

    # Grade resolved forecast quarters (4.2): our EPS vs actual vs street-at-the-time.
    # Fully deterministic (no LLM); cheap no-op when nothing has resolved.
    try:
        from app.forecast.grading import grade_due_forecasts
        await grade_due_forecasts(db, ticker)
    except Exception:
        logger.exception("[forecast] grading failed for %s", ticker)

    # Research note (5.1): compile the professional deliverable from everything this run produced.
    # Deterministic assembly, zero LLM; best-effort.
    try:
        from app.notes.builder import build_research_note
        await build_research_note(db, ticker)
    except Exception:
        logger.exception("[note] build failed for %s", ticker)

    logger.info(
        "[decision] %s → raw=%s final=%s confidence=%s flags=%d",
        ticker, raw_signal, final_signal, confidence, len(flags),
    )

    return DecisionResult(
        ticker=ticker,
        date=today,
        raw_signal=raw_signal,
        raw_composite=raw_composite,
        final_signal=final_signal,
        confidence=confidence,
        risk_flags=flag_dicts,
        reasoning=reasoning,
        scores=scores,
        created_at=created_at,
        judge_leaning=judge_leaning,
        judge_conviction=judge_conviction,
        position_sizing=position_sizing,
        price_target=price_target,
    )
