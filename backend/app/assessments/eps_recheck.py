"""Read-only EPS replay for pre-structured House reports.

The initial gate represented an unresolved comparison with a forced HOLD. Recheck
only its own input, and require a second, independent reason to wait. A result
here cannot publish a target, change a forecast, clear a method conflict or
supply a decision to the execution policy.
"""
import re

from sqlalchemy import select

from app.decision.engine import SIGNAL_LEVELS, investment_view
from app.decision.presentation import EPS_DEFERRAL, house_view
from app.decision.risk_flags import RiskFlag
from app.measurement.adjusted_eps import latest_issuer_eps
from app.measurement.eps_review import assess
from app.models.accountability import ResearchEvidence
from app.models.analysis import AnalysisReport
from app.models.decision import StockDecision


def _proof(judge, facts, marker):
    """A newer parser may recognize an old row. Require it inside the frozen excerpts."""
    claims = judge.get("unsupported_adjusted_eps_claims")
    if ("adjusted_eps_review" in judge or not judge.get("adjusted_eps_review_required")
            or not isinstance(claims, list) or not claims or not all(isinstance(c, str) for c in claims)
            or not facts.url or not facts.filed or not facts.excerpts or facts.basis_note
            or marker != facts.marker()):
        return None
    review = assess(judge, facts, historical=True)
    if review["adjusted_eps_review"]["status"] not in ("verified", "unused"):
        return None
    matches = {m["claim"]: m for m in review["adjusted_eps_table_matches"]}
    context = set(review["adjusted_eps_context"])
    excerpts = " ".join(facts.excerpts)
    recast = False
    for claim in claims:
        if claim in matches:
            m = matches[claim]
            if not all(q and any(q in ex for ex in facts.excerpts)
                       for q in [m["issuer_quote"], *m.get("additional_quotes", [])]):
                return None
        elif claim in context and re.search(
                r"\b(?:adjusted|non[- ]GAAP) (?:diluted )?EPS growth (?:is |must be marked )?"
                r"(?:unknown|unavailable|cannot be verified)\b", claim, re.I):
            # An explicitly unknown rate is no longer an earnings premise.
            if re.search(r"\b(?:but|yet|however|nevertheless) (?:it|growth|EPS)\b", claim, re.I):
                return None
        elif claim in context and re.search(
                r"\bnon[- ]GAAP EPS (?:is not comparable to|cannot be compared with)\b", claim, re.I):
            # Distinguish the abandoned historical basis from the issuer's new guide.
            if not (re.search(r"no longer exclude share-based compensation", excerpts, re.I)
                    and re.search(r"historical non-GAAP .{0,75}updated to include stock-based compensation",
                                  excerpts, re.I) and _matches_guide(claim, excerpts)):
                return None
            recast = True
        else:
            return None
    if matches:
        return review["adjusted_eps_review"]["summary"]
    if recast:
        return ("The issuer updated prior figures to include stock compensation. "
                "The judge excluded the old EPS basis from the guidance comparison.")
    return "The judge explicitly left adjusted EPS growth unknown. It contributes no growth evidence."


def _matches_guide(claim, excerpts):
    # Only compare the issuer's own forward range. The retired historical EPS
    # is explicitly excluded and must never be used to compute a growth rate.
    claim = re.sub(r"(\$[\d.]+[–-]\$[\d.]+) (FY\d{2,4}) guide\b", r"\2 \1 guide", claim, flags=re.I)
    guide = re.search(r"\bFY(\d{2}|\d{4}) (\$[\d.]+)[–-](\$[\d.]+) guide\b", claim, re.I)
    if not guide:
        return False
    year = guide[1][-2:]
    table = re.compile(r"Full Year Fiscal 20" + year + r" Guidance GAAP Non-GAAP FY" + year
                       + r" Change FY" + year + r" Change (?:(?!Guidance).){0,700}?"
                       r"Diluted Earnings Per Share \$[\d.]+ to \$[\d.]+ \d+% to \d+% "
                       + re.escape(guide[2] + " to " + guide[3]) + r" \d+% to \d+%", re.I)
    return bool(table.search(excerpts))


def _replay(report, judge, day, original, decision, saved, facts):
    body = report.body
    target = saved.get("valuation") or {}
    method = target.get("method") or {}
    packet = judge.get("reviewed_scenarios")
    fp = original.input_fingerprint or {}
    if (report.author != "house" or report.status != "published" or report.verdict != "HOLD"
            or body.get("report_markdown") != EPS_DEFERRAL or body.get("valuation_day") != str(day)
            or saved.get("judge") != judge or saved.get("decision") != body
            or original.run_date != day or original.report != judge or original.ticker != decision.ticker
            or not original.created_at <= decision.created_at <= report.event_at
            or decision.date != day or decision.reasoning != EPS_DEFERRAL or decision.final_signal != "HOLD"
            or decision.raw_signal not in SIGNAL_LEVELS or decision.risk_flags != body.get("risk_flags")
            or decision.judge_leaning != judge.get("leaning") or decision.judge_conviction != judge.get("conviction")
            or decision.judge_leaning != body.get("judge_leaning")
            or decision.judge_leaning not in ("neutral", "bull", "strong_bull")
            or not packet or packet != fp.get("scenario_packet") or packet != method.get("scenario_packet")
            or target.get("as_of") != str(day) or method.get("status") != body.get("status")
            or packet.get("price") != body.get("price_at") or packet.get("price_date") != body.get("price_date")
            or not body.get("forecast_id") or packet.get("forecast_id") != body["forecast_id"]
            or body.get("method_disagreement") or packet.get("disagreement") or method.get("disagreement")
            or any(f.get("level") == "block" for f in (body.get("reconciliation") or {}).get("findings", []))
            or not facts.filed or facts.filed > str(day)):
        return None
    reason = _proof(judge, facts, fp.get("adjusted_eps"))
    if not reason:
        return None
    flags = [RiskFlag(**r) for r in decision.risk_flags]
    signal, _, message = investment_view(decision.raw_signal, flags,
        dict(judge, adjusted_eps_review_required=False), decision.confidence, target)
    view = house_view(signal, judge["leaning"], message)
    if signal != "HOLD" or not view or view["review"] or view["entry"] != "Wait":
        return None
    if any(f.level == "critical" and f.category == "momentum" for f in flags):
        reason += " The original price decline still defers entry."
    elif (judge.get("investment_action") or {}).get("entry") == "wait":
        reason += " The original judge explicitly advised waiting."
    else:
        return None
    return dict(view, eps_explanation=reason, eps_url=facts.url, eps_filed=facts.filed)


def unresolved_eps(report, judge, day, original, saved, facts):
    """Explain an EPS gate independently from a valuation dispute. Never return a signal."""
    if (original.report != judge or saved.get("judge") != judge or saved.get("decision") != report.body
            or original.run_date != day or original.created_at > report.event_at
            or not facts.filed or facts.filed > str(day)):
        return None
    marker = (original.input_fingerprint or {}).get("adjusted_eps")
    if report.body.get("method_disagreement") and (note := _proof(judge, facts, marker)):
        return dict(resolved=True, detail=note + " The valuation dispute remains open.")
    if facts.basis_note:
        return dict(resolved=False, detail="The issuer changed its adjusted EPS definition without recasting "
                    "the comparison period. Use comparable GAAP figures or exclude the growth claim.")
    if marker and marker != facts.marker():
        return dict(resolved=False, detail="The current EPS evidence differs from the saved review. "
                    "A new assessment must use the current issuer table.")
    return None


async def review_hold(db, ticker, report, judge, day, *, diagnose=False):
    """Resolve only an original EPS abstention. Other publication checks still apply."""
    if (not report or not judge or not day or not judge.get("adjusted_eps_review_required")
            or "adjusted_eps_review" in judge or report.body.get("report_markdown") != EPS_DEFERRAL):
        return None
    original = await db.scalar(select(AnalysisReport).where(
        AnalysisReport.ticker == ticker, AnalysisReport.agent_type == "judge", AnalysisReport.run_date == day)
        .order_by(AnalysisReport.id.desc()).limit(1))
    decision = await db.scalar(select(StockDecision).where(StockDecision.ticker == ticker, StockDecision.date == day))
    evidence = await db.get(ResearchEvidence, report.evidence_id)
    if not original or not decision or not evidence:
        return None
    facts = await latest_issuer_eps(db, ticker)
    try:
        hold = _replay(report, judge, day, original, decision, evidence.payload, facts)
        if hold or not diagnose:
            return hold
        note = unresolved_eps(report, judge, day, original, evidence.payload, facts)
        if note:
            view = house_view(report.verdict, report.body.get("judge_leaning"), report.body.get("report_markdown"))
            return dict(view, eps_diagnostic=note)
    except (KeyError, TypeError, AttributeError, ValueError, ArithmeticError):
        # A malformed legacy report leaves this one deferral in place.
        return None
