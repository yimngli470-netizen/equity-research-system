"""A rule cannot fail prospectively on evidence evaluated at enrollment."""
from sqlalchemy import Date, cast, select, case
from app.models.kill_signal import KillSignalEvaluation as E, TickerKillSignal as S


def at_enrollment(signal, period, observed):
    return bool(signal.source in ("judge", "llm") and signal.created_at and period and observed
                and period <= observed <= signal.created_at.date())


def status_expression():
    """Retain legacy evaluations and source rows. Only reinterpret same-day AI triggers."""
    initial = select(E.id).where(E.signal_id == S.id, E.ticker == S.ticker,
        E.period_end_date == S.tripped_on, E.period_end_date <= E.as_of,
        E.as_of <= cast(S.created_at, Date)).correlate(S).exists()
    return case(((S.source.in_(("judge", "llm"))) & (S.status == "tripped") & initial, "active"),
                else_=S.status)


def assessment(signal, data, latest, status):
    out = dict(data, status=status, evaluation=latest)
    if signal.status == "tripped" and status == "active":
        out.update(tripped_on=None, tripped_note=None)
    if latest and latest["verdict"] == "tripped" and status == "active":
        out["evaluation"] = dict(latest, verdict="undetermined",
            reasoning="Starting observation. A later reporting period is needed to test this condition.")
    return out
