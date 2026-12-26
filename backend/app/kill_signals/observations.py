"""Versioned observations of existing thesis conditions. Never invokes an analyst."""
import re

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select

from app.accountability.contracts import digest
from app.accountability.store import lock, save_evidence
from app.kill_signals.service import list_signals
from app.models.kill_signal import KillSignalEvaluation as Evaluation

_FORWARD = re.compile(r"\b(?:guidance|guides?|guided|outlook|forecasts?|projects?|projected|"
                      r"expects?|expected to|anticipates?|estimates?|expects? to|will be)\b", re.I)
_GUIDANCE_TEST = re.compile(r"\b(?:guidance|outlook|forecast)\b", re.I)


def guidance_only(text, evaluation):
    """An outlook cannot breach a reported-results condition, even with a matching number."""
    return (not _GUIDANCE_TEST.search(text) and
            bool(_FORWARD.search(" ".join(evaluation.get(k) or "" for k in ("evidence_quote", "reasoning")))))


def condition_version(signal):
    return {k: signal.get(k) for k in ("id", "ticker", "signal", "severity", "by_date",
                                        "rationale", "source", "origin_as_of")}


def observation(signal):
    ev = signal.get("evaluation") or {}
    verdict = ev.get("verdict")
    if guidance_only(signal["signal"], ev) and verdict in ("tripped", "approaching"):
        state = "guidance"
    elif signal["status"] == "tripped":
        state = "breach" if ev.get("evidence_quote") and verdict == "tripped" else "check"
    elif verdict == "approaching":
        state = "near"
    elif verdict == "not_tripped" and ev.get("evidence_quote"):
        state = "clear"
    else:
        state = "unknown"
    version = condition_version(signal)
    return dict(version=digest(version), condition=version, state=state, evaluation=ev)


async def observed_conditions(db, ticker):
    return [observation(s) for s in await list_signals(db, ticker)
            if s["status"] in ("active", "tripped")]


async def archive_evaluations(db, ticker, signals, rows, evidence):
    """Keep the old upsert projection for compatibility, plus both sides of any correction.

    The original evidence shown to a legacy evaluator is unknown. Never attach a
    later packet or an edited threshold to that historical reading.
    """
    period = rows[0]["period_end_date"]
    await lock(db, f"condition-evaluations:{ticker}:{period}")
    old = (await db.scalars(select(Evaluation).where(
        Evaluation.ticker == ticker, Evaluation.period_end_date == period,
        Evaluation.signal_id.in_([r["signal_id"] for r in rows])))).all()
    previous = {e.signal_id: e for e in old}
    packet = await save_evidence(db, {"kind": "condition-input-v1", "ticker": ticker, "evidence": evidence})
    for row in rows:
        sig = signals[row["signal_id"]]
        condition = jsonable_encoder(condition_version(vars(sig)))
        before = previous.get(sig.id)
        prior = None
        if before:
            prior = await save_evidence(db, dict(kind="condition-verdict-v1", ticker=ticker,
                evaluation=jsonable_encoder({k: getattr(before, k) for k in row})))
        current = await save_evidence(db, dict(kind="condition-verdict-v1", ticker=ticker,
            evaluation=jsonable_encoder(row)))
        await save_evidence(db, dict(kind="condition-review-v1", ticker=ticker,
            version=digest(condition), condition=condition, input_id=packet.id,
            previous_id=prior.id if prior and prior.id != current.id else None, verdict_id=current.id))
