from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.assessments.history import begin_run
from app.assessments.house import publish_decision
from app.assessments.performance import summarize
from app.decision.engine import investment_view
from app.decision.presentation import EPS_DEFERRAL, house_view
from app.models.decision import StockDecision
from app.models.stock import Stock


def test_ownership_can_be_positive_while_entry_waits():
    signal, _, reason = investment_view("BUY", [], {
        "leaning": "bull", "conviction": .8, "investment_action": {"entry": "wait"},
    }, "high", None)
    assert signal == "HOLD"
    assert house_view(signal, "bull", reason) == dict(label="Hold", ownership="Positive", entry="Wait", review=None)
    assert house_view("BUY", "bull", reason)["entry"] == "Eligible"
    assert house_view("REDUCE", "bear", reason)["entry"] == "Avoid"
    assert house_view("HOLD", "neutral", "Old decision") is None
    assert house_view("HOLD", "neutral", reason + EPS_DEFERRAL)["review"] is None


def test_deferral_is_distinct_but_still_in_recorded_score():
    signal, _, reason = investment_view("BUY", [], {
        "leaning": "bull", "conviction": .8, "adjusted_eps_review_required": True,
    }, "high", None)
    assert (signal, reason) == ("HOLD", EPS_DEFERRAL)
    assert house_view(signal, "bull", reason) == dict(
        label="Needs review", ownership="Positive", entry="Deferred", review="adjusted_eps")
    rows = [dict(key=str(i), author="house", legacy=False, entry=i, mark=i+1, ticker="ABC",
                 status="published", correct=i == 1, deferred=i == 1, excess=.01 if i == 1 else -.12)
            for i in [1, 2]]
    summary = summarize(rows)["house"]
    assert (summary["hits"], summary["graded"]) == (1, 2)
    assert (summary["deferred"], summary["opinions"], summary["opinion_hits"]) == (1, 1, 0)


@pytest.mark.asyncio
async def test_daily_and_saved_reports_resolve_their_own_evidence_status(db, client):
    db.add(Stock(ticker="ABC", name="Test"))
    await db.commit()
    record = StockDecision(ticker="ABC", date=date(2025, 5, 5), final_signal="HOLD",
                           raw_signal="HOLD", raw_composite=.5, confidence="low", risk_flags=[],
                           judge_leaning="bear", reasoning=EPS_DEFERRAL)
    db.add(record)
    await db.commit()
    run = await begin_run(db, "ABC", uuid4())
    decision = SimpleNamespace(ticker="ABC", date=datetime.now(timezone.utc).date(), reasoning=EPS_DEFERRAL,
                               confidence="low", risk_flags=[], final_signal="HOLD")
    await publish_decision(db, run.id, decision, {
        "price_target": 155, "price_at": 100,
        "method": {"status": "ready", "target_date": "2030-06-15", "price_date": "2026-05-02"},
    }, {"leaning": "bull"})
    await db.commit()
    last = (await client.get("/api/decision/ABC/latest")).json()
    assert last["house_view"]["ownership"] == "Negative"
    assert last["house_view"]["label"] == "Needs review" and last["final_signal"] == "HOLD"
    detail = (await client.get(f"/api/independent-assessments/ABC/runs/{run.id}")).json()["reports"][0]
    assert detail["verdict"] == "HOLD" and detail["house_view"]["entry"] == "Deferred"
    calls = (await client.get("/api/track-record/performance?ticker=ABC")).json()
    rows = [r for r in calls["rows"] if r["author"] == "house"]
    assert calls["summary"]["house"]["deferred"] == 2
    assert {r["house_view"]["ownership"] for r in rows} == {"Negative", "Positive"}
    assert all(r["rating"] == "HOLD" and r["deferred"] for r in rows)
    recent = next(r for r in rows if not r["legacy"])
    assert recent["implied"] == pytest.approx(.55) and not recent.get("tension")
