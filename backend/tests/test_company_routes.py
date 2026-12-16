"""No subscriptions, live data, or local assignments needed."""
from datetime import date, datetime, timezone, timedelta
from types import SimpleNamespace
import json
from unittest.mock import AsyncMock
import httpx
import pytest

from app.assessments import worker
from app.assessments.differences import differences, disagreement
from app.assessments.performance import row_for
from app.assessments.research import make_request, decode_answer
from app.decision.engine import investment_view, entry_support
from app.decision.presentation import house_view
from app.forecast.model import _add_months
from app.ingestion import pipeline
from app.models.financial import Financial
from app.models.price import DailyPrice
from app.reconciliation.audit import Audit, FinancialConflict
from app.reconciliation.service import verify_receipt
from app.reconciliation.valuation import cash_flows
from app.valuation_model import routes
from app.valuation_model.target import compute_price_target
from tests.test_valuation_model import seed_model


@pytest.mark.parametrize("author", ["opus", "astra"])
def test_outlooks_are_distinct_and_replayable(author, tmp_path, monkeypatch):
    now = datetime(2028, 2, 29, 15, tzinfo=timezone.utc)
    run = SimpleNamespace(id="an-id", as_of=now.date(), ticker="TEST", event_at=now)
    job = make_request(run, author, {}, "claude-opus-test")
    near = dict(driver="New capacity may take a year to fill.", stance="Sell", target_usd=80)
    answer = dict(stance="Buy", report_markdown="Investments take time.", target_usd=155,
                  sources=[], quote_usd=100, quote_date=str(now.date()), required_return_pct=10)
    assert job["prompt"]["target_date"] == "2031-02-28"
    assert job["prompt"]["outlook_date"] == "2029-02-28"
    assert "outlook_12m" in job["schema"]["required"]
    assert decode_answer(answer) == answer
    with pytest.raises(ValueError):
        decode_answer(answer, require_outlook=True)
    for value in (True, -1, float("inf")):
        with pytest.raises(ValueError):
            decode_answer(dict(answer, outlook_12m=dict(near, target_usd=value)))
    annotated = dict(answer, outlook_12m=dict(near, _note=None))
    assert decode_answer(annotated, require_outlook=True) == dict(answer, outlook_12m=near)
    assert "_note" in annotated["outlook_12m"]
    for extra in ({"_note": "override"}, {"unknown": None}):
        with pytest.raises(ValueError):
            decode_answer(dict(answer, outlook_12m=dict(near, **extra)))
    answer["outlook_12m"] = near
    result = dict(at=now.isoformat(), job_id=worker.digest(job), response=dict(answer=answer))
    monkeypatch.setattr(worker, "queue_root", lambda: tmp_path)
    monkeypatch.setattr(worker, author + "_result", lambda *_: result)
    saved = SimpleNamespace(**worker.collect(job), attempt=1, author=author)
    assert saved.body["outlook_12m"]["date"] == "2029-02-28"
    assert saved.body["targets"] == [{"date": "2031-02-28", "usd": 155}]
    assert saved.body["reconciliation"]["measures"]["outlook_12m_price_change_pct"] == -20
    assert row_for(run, saved, author, {}, now)["rating"] == "Buy"
    annual = row_for(run, saved, author, {}, now, annual=True)
    assert annual["rating"] == "Sell" and annual["target"] == 80
    audit = Audit()
    verify_receipt(audit, saved, job, result)
    assert audit.measures["receipt_matched"]
    saved.body["outlook_12m"]["target_usd"] = 81
    verify_receipt(audit, saved, job, result)
    assert audit.findings[-1]["level"] == "block"
    del saved.body["outlook_12m"]
    legacy = row_for(run, saved, author, {}, now, annual=True)
    assert legacy["target"] is None and legacy["rating"] is None and legacy["status"] != "published"


def test_only_compare_like_periods():
    def report(author, price, target_date="2028-01-02"):
        return dict(author=author, attempt=1, status="published", verdict="Buy",
                    body=dict(status="ready", targets=[dict(usd=price, date=target_date)]))
    h, a, b = report("house", 60), report("astra", 180, "2030-01-02"), report("opus", 183, "2030-01-02")
    assert not differences([h, a, b], 90)
    a["body"]["outlook_12m"] = dict(date="2028-01-02", stance="Hold", target_usd=120)
    assert differences([h, a, b], 90)[0].startswith("12-month")
    h["house_view"] = {"review":"valuation"}
    assert not differences([h, a, b], 90)
    assert disagreement(90, 110, 100) and disagreement(135, 100)
    assert not disagreement(105, 100)


@pytest.mark.parametrize("profile", ["cycle", "subscription", "reinvestment", "earnings"])
async def test_real_calculator_uses_one_method_across_cases(db, tmp_path, monkeypatch, profile):
    path = tmp_path / "assignments.json"
    path.write_text(json.dumps({"SAMPLE":dict(profile=profile, driver="Check demand.")}))
    monkeypatch.setattr(routes, "CONFIG", path)
    monkeypatch.setattr("app.valuation_model.wacc._fetch_risk_free", lambda: {date.today()-timedelta(days=1): .04})
    at = date.today()
    f = await seed_model(db, "SAMPLE", at)
    terms = {"basis":"Multi-year customer contracts", "maturity_year":9}
    if profile == "reinvestment":
        terms.update(operating_cash_margin=[.36,.38,.40], capex_margin=[.22,.20,.18])
    if profile == "cycle":
        terms.update(sustainable_net_margin=.21)
    f.assumptions = {"scenarios":{n:{"valuation_inputs":terms} for n in ("base","bull","bear")}}
    end = _add_months(at,-1)
    for i in range(16):
        day = _add_months(end,-3*i)
        if i >= 8:
            db.add(Financial(ticker="SAMPLE", period="prior", period_end_date=day,
                   filed_date=day+timedelta(days=15), revenue=1e9, operating_income=.3e9,
                   shares_outstanding=1e8, net_income=.24e9))
        db.add(DailyPrice(ticker="SAMPLE", date=day+timedelta(days=16), open=25, high=25,
                          low=25, close=25, adj_close=25, volume=100))
    await db.commit()
    pt = await compute_price_target(db, "SAMPLE", None, persist=False)
    assert pt.method["status"] == "ready", pt.method["issues"]
    case = pt.scenarios["base"]
    assert case["dcf"]["maturity_year"] == 9
    if profile == "earnings":
        assert pt.method["selected"] == "Equity DCF" and case["multiple_value"] is None
    else:
        assert pt.method["disagreement"]["low"] < pt.method["disagreement"]["high"]
        assert pt.method["scenario_packet"]["assignment"]["profile"] == profile
        assert case["multiple_value"] > 0
    if profile == "subscription":
        assert case["multiple_ps"] and case["multiple_pe"] is None
    if profile == "cycle":
        assert case["cycle_income"] == 840000000
    if profile == "reinvestment":
        assert case["dcf"]["cash_flows"][0]["reported_fcf"] == pytest.approx(.14 * case["funded_quarters"][0]["revenue"])
    for c in pt.scenarios.values():
        assert c["w_dcf"] == (0 if profile == "cycle" else 1)
        assert c["blended"] == (c["multiple_value"] if profile=="cycle" else c["dcf"]["price_at_horizon"])
    audit = Audit()
    cash_flows(audit,pt.scenarios,at,_add_months(at,12))
    assert not audit.findings
    if profile == "reinvestment":
        case["funded_quarters"][0]["capex_margin"] = .1
        cash_flows(audit,pt.scenarios,at,_add_months(at,12))
        assert any(f["level"]=="block" for f in audit.findings)


def test_material_dispute_preserves_thesis_but_defers_entry():
    target = dict(price_target=200,price_at=100,upside=1,method=dict(status="ready",disagreement={"low":40},
                  reconciliation={"measures":{"weighted_target":200}}))
    assert entry_support(target) is None
    signal, _, reason = investment_view("BUY", [], {"leaning":"bull"}, "high", target)
    view = house_view(signal,"bull",reason)
    assert view["review"] == "method_disagreement" and view["entry"] == "Deferred"
    assert view["ownership"] == "Positive"


async def test_retry_connection_once_never_retry_conflicting_financials(monkeypatch):
    monkeypatch.setattr(pipeline.asyncio, "sleep", AsyncMock())
    read = AsyncMock(side_effect=[httpx.ConnectError("offline"), 8])
    monkeypatch.setattr(pipeline, "ingest_financials_edgar", read)
    assert await pipeline.filed_statements(None, "SAMPLE") == 8 and read.await_count == 2
    read.side_effect = FinancialConflict("conflicting sales")
    with pytest.raises(FinancialConflict):
        await pipeline.filed_statements(None, "SAMPLE")
    assert read.await_count == 3


async def test_annual_comparison_counts_new_failures_and_excludes_old_questions(db):
    from uuid import uuid4
    from app.assessments.history import begin_run, record_report
    from app.assessments.performance import performance
    from app.models.stock import Stock
    db.add(Stock(ticker="ANN", name="Annual test"))
    await db.flush()
    for requested in (False, True):
        run = await begin_run(db, "ANN", uuid4())
        prompt = {"outlook_date": "2030-03-01"} if requested else {}
        await record_report(db, run.id, "astra", status="failed", model="test", verdict=None,
                            event_at=run.event_at, body={"error": "timeout"},
                            evidence={"request": {"prompt": prompt}})
    yearly = await performance(db, 12, ticker="ANN", annual=True)
    assert {r["key"] for r in yearly["rows"]} == {run.id}
    assert yearly["summary"]["astra"]["total"] == 1
    assert yearly["summary"]["astra"]["published"] == 0
    historic = await performance(db, 12, ticker="ANN")
    assert historic["summary"]["astra"]["total"] == 2
