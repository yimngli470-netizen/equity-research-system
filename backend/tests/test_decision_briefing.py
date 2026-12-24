"""Small synthetic records for the read-only decisions, paper comparisons and coverage queue."""
from datetime import date, timedelta, datetime
import hashlib
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.agents.base import BaseAgent
from app.agents.judge_agent import JudgeAgent
from app.assessments.briefing import (
    change_in_inputs, compare_views, conversion, delta_summary, house_publication, portfolio_weights, prioritize, signal_read,
)
from app.assessments.entry_explanations import readiness
from app.assessments.history import NY
from app.assessments.strategy_board import compare, digest, read_chain, review_health, summarize
from app.models.accountability import ResearchEvidence
from app.models.financial import Financial
from app.models.portfolio import PortfolioAccount, PortfolioPosition
from app.models.price import DailyPrice
from app.models.stock import Stock
from app.pipeline import technical_coverage as jobs


def test_cash_alert_recomputed_on_matching_window_without_editing_claim():
    qs = [dict(period_end_date=date.fromisoformat(d), free_cash_flow=42, net_income=100)
          for d in ("2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31")]
    signal = dict(signal="TTM FCF / net income latest reading 48.9%",
                  evaluation=dict(period_end_date="2026-09-30"))
    check = change_in_inputs(dict(financials=qs), qs, [signal])
    assert "42.0%" in check and "48.9%" in check
    assert prioritize(risk=dict(kind="breach"), issue=check, changed=None, disputes=[])[0] == "system"
    signal["evaluation"]["period_end_date"] = "2026-06-30"
    assert change_in_inputs(dict(financials=qs), qs, [signal]) is None
    assert conversion(qs[:3]) is None
    assert conversion([qs[0], qs[0], *qs[2:]]) is None
    assert conversion([dict(q, net_income=0) for q in qs]) is None
    assert change_in_inputs(dict(financials=qs[1:]), qs, []).startswith("New financials")


def test_watch_condition_is_distinct_from_verified_breach():
    item = dict(status="tripped", severity="critical", signal="Reported growth under 18%",
                evaluation=dict(verdict="tripped", evidence_quote="Guidance is 17%"))
    assert signal_read(item)["kind"] == "check"
    item["evaluation"]["evidence_quote"] = "Reported growth was 17%"
    risk = signal_read(item)
    assert prioritize(risk=risk, issue=None, changed="Wait", disputes=[])[0] == "attention"
    item.update(status="active", evaluation=dict(verdict="approaching", reasoning="Q4 outlook of 18.5%"))
    assert signal_read(item)["kind"] == "guidance"
    assert prioritize(risk=signal_read(item), issue=None, changed=None, disputes=[])[0] == "investigate"
    assert prioritize(risk=None, issue=None, changed=None, disputes=[], stale=True)[0] == "system"
    assert compare_views({"ownership":"Negative"}, {"ownership":"Positive"}) == "Ownership Negative → Positive"
    assert compare_views(None, {"ownership":"Positive"}) is None


def test_incompatible_prices_and_failed_assessments_are_not_targets():
    saved = dict(targets=[dict(usd=80)], outlook_12m=dict(target_usd=60))
    reports = {"opus":SimpleNamespace(status="published", verdict="Hold", body=saved),
               "astra":SimpleNamespace(status="failed")}
    rows = delta_summary(reports, True)
    assert len(rows) == 1 and rows[0]["blocked"] and rows[0]["price"] is rows[0]["near"] is None


def test_house_publication_only_links_the_current_published_attempt():
    assert house_publication(None)["status"] == "pending"
    body = dict(valuation_day="2026-12-21", forecast_id=12,
                reconciliation=dict(findings=[dict(level="block")]))
    failed = house_publication(SimpleNamespace(status="failed", body=body))
    assert failed["status"] == "failed" and failed["forecast_id"] is failed["valuation_day"] is None
    assert house_publication(SimpleNamespace(status="published", body=body)) == dict(
        status="published", valuation_day="2026-12-21", forecast_id=12, blocked=True)


def account(points):
    return dict(history=[dict(session=d, equity=x, cash=x, gross_fraction=0.0) for d,x in points],
                positions={}, last_session=points[-1][0], cash=points[-1][1], events=[], trades=[],
                pending=[], fees=0., slippage=0.)


def test_paired_returns_rebase_and_refuse_missing_closes():
    old = account([("01", 50), ("02", 100), ("03", 110), ("04", 105)])
    new = account([("02", 100), ("03", 100), ("04", 103)])
    metrics = compare(new, old)
    assert metrics["start"] == "02" and metrics["intervals"] == 2
    assert metrics["difference"] == pytest.approx(-.02)
    # Inherited opening history may predate the first day the strategy could trade.
    later = compare(new, old, since="03")
    assert later["intervals"] == 1 and later["start"] == "03"
    assert later["difference"] == pytest.approx(1.03 - 105 / 110)
    assert compare(account([("04", 100)]), old)["difference"] is None
    with pytest.raises(ValueError):
        compare(account([("02", 100), ("04", 100)]), old)
    assert review_health(["01","02","03"], ["02","04"], "02", "04") == dict(
        recorded=2, scheduled=3, missed=["03"])


def test_pending_orders_cannot_be_scored_as_fills():
    a = account([("01", 100)])
    a["pending"].append(dict(action="buy", symbol="TEST", quantity=1))
    result = summarize(a, "02", ["02"], ["01"], "02", "accepted")
    assert result["days"] == result["closed"] == result["fills"] == 0
    assert result["returns"] is None and result["exposure"] is None and len(result["pending"]) == 1


def test_history_refuses_damaged_intermediate_receipt(tmp_path):
    (tmp_path / "manifest.json").write_text("{}")
    prev = digest({})
    days = ["2026-12-14", "2026-12-15"]
    for d in days:
        folder = tmp_path / "days" / d
        folder.mkdir(parents=True)
        (folder / "result.json").write_text("{}")
        seal = {"previous":prev, "hashes":{"result.json":hashlib.sha256(b"{}").hexdigest()}}
        (folder / "seal.json").write_text(json.dumps(seal))
        prev = digest(seal)
    assert read_chain(tmp_path, days)[1] == prev
    (tmp_path / "days" / days[0] / "result.json").write_text("[]")
    with pytest.raises(ValueError):
        read_chain(tmp_path, days)


def test_as_seen_preview_cannot_count_future_publication_or_fall_back():
    t = datetime(2026,12,18,10,tzinfo=NY)
    run = dict(ticker="ABC", as_of=t.date(), status="published", verdict="BUY",
               run_created=t, run_recorded=t, event_at=t, recorded_at=t, id=1,
               body=dict(price_at=100, price_date="2026-12-17", valuation_day=str(t.date()), status="ready",
                         targets=[dict(date="2027-12-18", usd=140)], judge_leaning="bull",
                         reconciliation={"measures":{"weighted_target":140}},
                         report_markdown="Investment view (1–3 years). Optimistic."))
    a = SimpleNamespace(**run, run_id="one")
    b = SimpleNamespace(**dict(run, run_recorded=t+timedelta(hours=1), recorded_at=t+timedelta(hours=4)),
                        run_id="two")
    assert readiness([a,b],["ABC"],t)["eligible"] == 1
    later = readiness([a,b],["ABC"],t+timedelta(hours=2))
    assert later["eligible"] == 0 and later["groups"] == {"pending":["ABC"]}


@pytest.mark.asyncio
async def test_judge_rejects_cache_without_structured_ownership(monkeypatch):
    item = SimpleNamespace(report={})
    async def hit(*args):
        return item
    monkeypatch.setattr(BaseAgent, "_get_smart_cached", hit)
    agent = object.__new__(JudgeAgent)
    for leaning in (None, [], "bullish", "bull"):
        item.report["leaning"] = leaning
        value = await agent._get_smart_cached(None, "ABC", {})
        assert (value is item) == (leaning == "bull")


def test_accelerated_queue_skips_still_current_and_failed_attempts():
    day = date(2026,12,18)
    dates = {"A":day-timedelta(days=28), "B":day-timedelta(days=35), "C":day}
    assert jobs.catch_up_queue(["A","B","C","D"], dates, day) == ["B","D"]


@pytest.mark.asyncio
async def test_catch_up_empty_then_one_reservation_across_both_modes(db, tmp_path, monkeypatch):
    today = date(2026,12,18)
    universe = ["AAA","BBB","CCC","DDD"] + [f"S{i}" for i in range(19)]
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(dict(rules=dict(id="technical-010",model="gpt-6.3-astra",universe=universe))))
    monkeypatch.setattr(jobs, "route_for", lambda t: dict(profile="growth"))
    opts = dict(manifest=path, run=True, catch_up=True)
    assert not (await jobs.plan(db,today,**opts))["reserved"]
    for name in universe[:4]:
        db.add(Stock(ticker=name,name=name))
        db.add(DailyPrice(ticker=name,date=today,open=1,high=1,low=1,close=1,adj_close=1,volume=10))
        for n in range(8):
            db.add(Financial(ticker=name,period=f"Q{n%4+1}",period_end_date=today-timedelta(days=n*91),
                             source="edgar",filed_date=today,revenue=20,stock_based_comp=None if name=="AAA" else 1))
    await db.commit()
    result = await jobs.plan(db,today,**opts)
    assert result["symbols"] == ["BBB","CCC"] and result["remaining"] == ["DDD"]
    assert "compensation" in result["blocked"]["AAA"]
    await db.commit()
    second = await jobs.plan(db,today,run=True,manifest=path)
    assert second["symbols"] == result["symbols"] and second["catch_up"]
    assert await db.scalar(select(func.count()).select_from(ResearchEvidence)) == 1


@pytest.mark.asyncio
async def test_portfolio_queue_and_unavailable_dashboard_are_read_only(db, client, monkeypatch):
    import app.api.reading as api
    day = date(2026,12,18)
    for t in ["AAA","BBB"]:
        db.add(Stock(ticker=t,name=t))
        db.add(PortfolioPosition(ticker=t,shares=2))
    db.add(PortfolioAccount(id=1,cash=100))
    db.add(DailyPrice(ticker="AAA",date=day,open=10,high=10,low=10,close=10,adj_close=10,volume=10))
    await db.commit()
    assert await portfolio_weights(db,day) == {"AAA":None, "BBB":None}
    db.add(DailyPrice(ticker="BBB",date=day,open=40,high=40,low=40,close=40,adj_close=40,volume=10))
    await db.commit()
    assert await portfolio_weights(db,day) == {"AAA":.1,"BBB":.4}
    rows = (await client.get("/api/track-record/briefing")).json()["rows"]
    assert all(r["level"] == "system" and not r["view"] for r in rows) and len(rows)==2
    assert (await client.get("/api/track-record/briefing?ticker=aaa")).json()["rows"][0]["ticker"]=="AAA"
    assert (await client.get("/api/track-record/briefing?ticker=_")).status_code == 422
    def absent():
        raise ValueError("broken input")
    monkeypatch.setattr(api, "study_board", absent)
    assert (await client.get("/api/track-record/strategies")).status_code == 409
    assert await db.scalar(select(func.count()).select_from(ResearchEvidence)) == 0

def test_same_day_eps_resolution_only_updates_current_hold():
    from app.assessments.briefing import matching_hold
    from app.decision.presentation import EPS_DEFERRAL
    from app.assessments.briefing import dated_view

    now = datetime(2026, 12, 20, 19)
    packet = {"forecast_id": 42}
    report = SimpleNamespace(event_at=now, verdict="HOLD", status="published", body=dict(
        report_markdown=EPS_DEFERRAL, judge_leaning="neutral", valuation_day=str(now.date()),
        status="ready", probabilities={"base":.5}, targets=[{"date":"2027-12-20","usd":120}]))
    judge = dict(adjusted_eps_review_required=True, reviewed_scenarios=packet)
    decision = SimpleNamespace(created_at=now + timedelta(seconds=30), date=now.date(), final_signal="HOLD",
                               judge_leaning="neutral", reasoning="Investment view (1–3 years). Wait for results.")
    target = dict(as_of=str(now.date()), method=dict(status="ready", scenario_packet=packet, target_date="2027-12-20"),
                  probabilities={"base":.5}, price_target=120)
    assert matching_hold(report, judge, decision, target)["label"] == "Hold"
    assert dated_view(report)["label"] == "Needs review"
    for changed in [dict(target, price_target=125), dict(target, as_of="2026-12-21"),
                    dict(target, method=dict(target["method"], scenario_packet={"forecast_id":43})),
                    dict(target, method=dict(target["method"], disagreement={"reference":120})), None]:
        assert not matching_hold(report, judge, decision, changed)
    decision.final_signal = "BUY"
    assert not matching_hold(report, judge, decision, target)
    decision.final_signal = "HOLD"
    decision.created_at = now
    assert not matching_hold(report, judge, decision, target)
