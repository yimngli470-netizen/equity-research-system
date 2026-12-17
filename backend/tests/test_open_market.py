"""The read path never creates decisions. All timestamps and paper balances below are synthetic."""
from datetime import date, datetime, timezone
import hashlib
import json
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accountability import store
from app.assessments import technical_studies as studies
from app.assessments.entry_explanations import explain, issues
from app.assessments.entry_study import classification
from app.assessments.history import begin_run, record_report
from app.decision.presentation import EPS_DEFERRAL
from app.models.forecast import Forecast
from app.models.stock import Stock


def report(day):
    return dict(price_date=str(day), price_at=100, status="ready", valuation_day=str(day),
                judge_leaning="bull", report_markdown="Investment view (1–3 years). Positive.",
                targets=[dict(date="2028-01-01", usd=150)], reconciliation=dict(measures=dict(weighted_target=150)))


@pytest.mark.parametrize("month", [7, 12])
async def test_after_utc_midnight_forecast_and_ny_run_share_a_day(db, monkeypatch, month):
    now = datetime(2026, month, 15, 1, 30, tzinfo=timezone.utc)
    from app.assessments import history
    monkeypatch.setattr(store, "utcnow", lambda: now)
    monkeypatch.setattr(history, "utcnow", lambda: now)
    db.add(Stock(ticker="ABC", name="Test"))
    await db.flush()
    # Mirror the Compose business clock, restoring the test process on all paths.
    try:
        with monkeypatch.context() as ctx:
            ctx.setenv("TZ", "America/New_York")
            time.tzset()
            run = await begin_run(db, "ABC", uuid4())
            forecast = await store.append_revision(db, Forecast, "ABC", dict(assumptions={}, projections={}), {})
            assert forecast.created_at == now
            assert run.as_of == forecast.as_of == date.fromtimestamp(now.timestamp()) == date(2026, month, 14)
    finally:
        time.tzset()


async def test_explain_same_run_before_cutoff_only(db):
    from datetime import timedelta
    from app.assessments.entry_study import NY
    db.add(Stock(ticker="ABC", name="Test"))
    await db.flush()
    run = await begin_run(db, "ABC", uuid4())
    b = report(run.as_of)
    b.update(report_markdown=EPS_DEFERRAL, valuation_day=str(run.as_of + timedelta(days=1)))
    b["reconciliation"]["findings"] = [dict(level="existing", code="adjusted_eps")]
    instant = datetime.now(timezone.utc)
    await record_report(db, run.id, "house", status="published", model="house",
                        event_at=instant, verdict="HOLD", body=b, evidence={})
    when = instant.astimezone(NY).date()
    review = dict(day=str(when+timedelta(days=1)), cohort={"ABC":dict(report=run.id, as_of=str(run.as_of),
                  group="missing", reason="No supported valuation", verdict="HOLD")})
    assert await explain(db, review) == {"ABC":["Adjusted EPS evidence on hold","Valuation and run dates differ"]}
    assert await explain(db, dict(review, day=str(when))) == {}
    assert await explain(db, dict(review, cohort={"DEF":review["cohort"]["ABC"]})) == {}


async def test_coverage_ignores_only_unlinked_legacy_runs(db, monkeypatch, tmp_path):
    from app.assessments import history
    from app.models.financial import Financial
    from app.pipeline import technical_coverage as coverage
    day = date(2026,12,16)
    manifest = tmp_path/"manifest.json"
    names = ["AAA","BBB","CCC","DDD"] + [f"T{i}" for i in range(19)]
    manifest.write_text(json.dumps(dict(rules=dict(id="technical-010", model="gpt-6.3-astra", universe=names))))
    monkeypatch.setattr(coverage, "route_for", lambda t:dict(profile="reinvestment"))
    for sym in names[:4]:
        db.add(Stock(ticker=sym, name=sym))
        await db.flush()
        db.add(Financial(ticker=sym, period="Q3", period_end_date=date(2026,9,30),
                         filed_date=date(2026,11,2), source="edgar"))
        now = datetime(2026,12,7 if sym in ("AAA","BBB") else 14,16,tzinfo=timezone.utc)
        monkeypatch.setattr(history, "utcnow", lambda:now)
        run = await begin_run(db, sym, uuid4())
        if sym in ("BBB","CCC"):
            await record_report(db, run.id, "house", status="failed", model="House", event_at=now,
                                verdict=None, body={"error":"limit"}, evidence={})
    plan = await coverage.plan(db, day, manifest=manifest)
    assert plan["symbols"] == ["AAA"]
    assert plan["latest"]["AAA"]["last_review"] == "None"
    assert plan["latest"]["BBB"]["last_review"] == "2026-12-07"
    assert plan["latest"]["CCC"]["last_review"] == "2026-12-14"
    assert plan["latest"]["DDD"]["last_review"] == "2026-12-14"


def test_weighted_reference_cannot_override_entry_checks():
    instant = datetime(2026,12,15,1,tzinfo=timezone.utc)
    day = date(2026,12,16)
    as_of = date(2026,12,14)
    r = SimpleNamespace(ticker="ABC", run_id="1", id="2", run_created=instant, run_recorded=instant,
                        event_at=instant, recorded_at=instant, status="published", as_of=as_of,
                        verdict="BUY", body=report(as_of))
    assert classification([r], day, "ABC")["group"] == "kept"
    assert issues(r, day) == []
    r.body["valuation_day"] = "2026-12-15"
    assert classification([r], day, "ABC")["group"] == "missing"
    assert issues(r, day) == ["Valuation and run dates differ"]
    r.body["method_disagreement"] = True
    assert "Valuation methods disagree" in issues(r, day)
    r.body.update(targets=[], status="unavailable", issues=["Operating funding gap through year end"])
    assert "Operating funding gap" in issues(r, day)


def test_open_projection_checks_parent_head_and_receipts(tmp_path, monkeypatch):
    monkeypatch.setattr(studies, "ROOT", tmp_path)
    folder = tmp_path/"open-014-015"
    folder.mkdir()
    def save(path, obj):
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(json.dumps(obj))
        return studies.digest(obj)
    prior, first = "2026-12-16", "2026-12-17"
    def control(review, close):
        h = save(tmp_path/"forward-010"/"days"/review/"seal.json", dict(day=review))
        return dict(through=close, verified="ok", reviews=[dict(review=review)]), h
    paper, key = control(prior, "2026-12-15")
    reg = dict(first=first, study=folder.name, anchor=prior, anchor_seal=key, initial_cash=100000)
    book = dict(equity=100000, holdings=[], fees=0, modeled_slippage=0, pending=[], curve=[], trades=[],
                max_drawdown=0, closed_trades=0, mean_close_exposure=0)
    data = dict(study=folder.name, verified="ok", first=first, through=paper["through"], control_seal=key,
                behind=False, last=None, control_review=prior, head=save(folder/"manifest.json",reg),
                reviews=[], books={"014":book, "015":book})
    save(folder/"dashboard.json",data)
    assert studies.open_market(paper) == data
    paper, key = control(first, prior)
    assert studies.open_market(paper)["unavailable"]
    path = folder/"days"/first
    match = dict(day=first, session=prior, parent=key)
    book.update(curve=[[prior,100000]])
    state = dict(last_session=prior, fees=0, slippage=0, positions={}, trades=[], pending=[],
                 history=[dict(session=prior, equity=100000, gross_fraction=0)])
    arms = {k:dict(status="no_candidates", decisions=None) for k in data["books"]}
    result = dict(accounts={k:state for k in arms}, answers=arms, match=match)
    save(path/"result.json", result)
    seal = dict(previous=data["head"], hashes={"result.json":hashlib.sha256((path/"result.json").read_bytes()).hexdigest()})
    data.update(head=save(path/"seal.json",seal), last=first, control_review=first, through=prior,
                control_seal=key, reviews=[dict(match, arms=arms)])
    save(folder/"dashboard.json", data)
    assert studies.open_market(paper) == data
    for change in [dict(control_seal="unrelated"), dict(head="mismatch"), dict(books={}), dict(behind=True)]:
        save(folder/"dashboard.json", dict(data, **change))
        assert studies.open_market(paper)["unavailable"]
    save(folder/"dashboard.json",data)
    save(path/"result.json", {})
    assert studies.open_market(paper)["unavailable"]
