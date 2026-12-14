"""Saved reports, scenario arithmetic, house inputs and portfolio risk. No network or real portfolio."""
from datetime import date, datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.agents.synthesis import _condense
from app.assessments import worker
from app.assessments.history import begin_run, record_report
from app.assessments.research import make_request
from app.assessments.scenario_math import calculate
from app.models.stock import Stock
from app.portfolio.risk import exposures, summarize
from app.reconciliation.audit import Audit
from app.reconciliation.service import verify_receipt
from app.valuation_model.notice import matching_review, valuation_notice
from app.valuation_model.specialist import Foreign, Fund, bank, foreign, fund, specialist_check


def challenged():
    packet = {"cases": {k: {"dcf_earnings_to_cash": .25, "dcf_weight": 1}
                        for k in ["bear", "base", "bull"]}}
    return {"status": "review_required", "scenario_packet": packet,
            "issues": ["Judge challenged the scenario range. Cash flow recovery depends on capex."]}


def test_specific_notice_and_precedence():
    m = challenged()
    judge = {"investment_action": {"review_trigger": "Watch for spending guidance. Then check returns."}}
    notice = valuation_notice(m, judge)
    assert "25.0%" in notice["reason"] and "capex" in notice["detail"]
    assert notice["evidence"] == "Watch for spending guidance."
    assert "manual approval" in notice["action"]
    m["scenario_packet"]["cases"]["base"]["dcf_earnings_to_cash"] = .32
    assert "25.0%" not in valuation_notice(m)["reason"]
    assert valuation_notice(dict(m, issues=[]))["title"] == "Target withheld"
    blocked = dict(m, reconciliation={"findings": [{"level": "block", "detail": "Wrong shares."}]})
    assert valuation_notice(blocked, judge)["reason"] == "Wrong shares."
    assert valuation_notice(dict(m, status="refresh_required", issues=["Stale."]))["reason"] == "Stale."
    assert valuation_notice(dict(status="unavailable", assignment={"profile":"bank"}))["title"].startswith("Specialist")
    assert valuation_notice(dict(status="ready")) is None


def test_specialist_explanation_follows_live_route_and_leaves_history_alone():
    legacy = {"status": "unavailable", "issues": ["No company forecast available."]}
    for route, phrase in (({"profile":"fund"}, "holdings"), ({"profile":"bank"}, "Book value"),
                          ({"profile":"equipment", "reporting_currency":"EUR"}, "exchange rates")):
        current = valuation_notice(legacy, current_route=route)
        assert current["title"] == "Specialist valuation needed" and phrase in current["reason"]
        assert valuation_notice(legacy)["title"] == "Forecast missing"
        failure = dict(legacy, reconciliation={"findings":[{"level":"block", "detail":"Conflicting inputs."}]})
        assert valuation_notice(failure, current_route=route)["title"] == "Financial checks failed"


def test_unpriced_range_explains_shared_inputs_and_specific_evidence():
    m = challenged()
    m["issues"] = ["Judge challenged the scenario range. I cannot accept these weights. "
                   "The common inputs include a high discount rate and low cash conversion."]
    packet = m["scenario_packet"]
    packet.update(price=100, price_date="2026-10-02")
    for c in packet["cases"].values():
        c.update(target=95, dcf_cost_of_equity=.11)
    m["review_trigger"] = "Next release (expected in February 2027): updated margin and cost guidance."
    notice = valuation_notice(m)
    assert "11.00%" in notice["reason"] and "5.0% below" in notice["reason"]
    assert "updated margin and cost guidance" in notice["evidence"]
    assert "February 2027" in notice["detail"]
    m.update(normalized_net_income=12e9, issues=["Judge challenged the scenario range. Shared normalized income."])
    assert "$12.00B" in valuation_notice(m)["reason"]
    packet["cases"]["bull"]["target"] = 105
    assert "below" not in valuation_notice(m)["reason"]


async def test_never_borrow_a_different_or_ambiguous_review(db):
    db.add(Stock(ticker="TIP", name="Sample"))
    await db.flush()
    value = {"method": challenged(), "as_of": "2026-12-05"}
    for n in (1, 2):
        run = await begin_run(db, "TIP", uuid4())
        action = {"investment_action": {"review_trigger": f"Driver {n}."}}
        await record_report(db, run.id, "house", model="test", verdict="Hold", status="published",
                            event_at=run.event_at, body={"result": "tested"},
                            evidence={"valuation": value, "judge": action})
        assert await matching_review(db, "TIP", value) == (action if n == 1 else None)
        assert await matching_review(db, "OTHER", value) is None
        assert await matching_review(db, "TIP", dict(value, as_of="2026-12-04")) is None
        assert await matching_review(db, "TIP", dict(value, method=dict(challenged(), issues=["Other"]))) is None


def distribution(basis="weighted"):
    return dict(basis=basis, cases=[
        dict(name="Lower", price_usd=0, probability_pct=25),
        dict(name="Upper", price_usd=126.54, probability_pct=75)])


@pytest.mark.parametrize("author", ["opus", "astra"])
def test_weighted_price_receipt_and_horizons(author, tmp_path, monkeypatch):
    now = datetime(2028, 2, 29, 15, tzinfo=timezone.utc)
    run = SimpleNamespace(id="test-id", as_of=now.date(), ticker="TEST", event_at=now)
    job = make_request(run, author, {}, "test-model")
    assert "scenarios_36m" in job["schema"]["required"]
    answer = dict(stance="Hold", target_usd=None, scenarios_36m=distribution(),
                  report_markdown="I chose the weighted mean.", sources=[],
                  quote_usd=88, quote_date=str(now.date()), required_return_pct=10,
                  outlook_12m=dict(stance="Sell", driver="Slow orders.", target_usd=70))
    result = dict(at=now.isoformat(), job_id=worker.digest(job), response=dict(answer=answer))
    monkeypatch.setattr(worker, "queue_root", lambda: tmp_path)
    monkeypatch.setattr(worker, author + "_result", lambda *_: result)
    saved = SimpleNamespace(**worker.collect(job), attempt=1, author=author)
    assert saved.body["targets"] == [{"usd": 94.91, "date": "2031-02-28"}]
    assert saved.body["outlook_12m"]["target_usd"] == 70
    audit = Audit()
    verify_receipt(audit, saved, job, result)
    assert audit.measures["receipt_matched"]
    saved.body["targets"][0]["date"] = "2029-02-28"
    verify_receipt(audit, saved, job, result)
    assert audit.findings[-1]["level"] == "block"
    saved.body["targets"][0]["date"] = "2031-02-28"
    saved.body["scenario_calculation"]["weighted_usd"] = 0
    verify_receipt(audit, saved, job, result)
    assert audit.findings[-1]["level"] == "block"


@pytest.mark.parametrize("bad", [{"probability_pct": 10}, {"probability_pct": True},
                                  {"name": " LOWER "}, {"price_usd": float("inf")}, {"price_usd": -1}])
def test_preserve_discretion_do_not_guess_weighted_price(bad):
    assert calculate(None, 70) == (70, None)
    d = distribution()
    assert calculate(d, 80)[0] == 94.91
    assert calculate(dict(d, basis="discretionary"), 80)[0] == 80
    d["cases"][1].update(bad)
    assert calculate(d, 80)[0] is None
    price, check = calculate(dict(d, basis="discretionary"), 80)
    assert price == 80 and check["status"] == "invalid"


def test_editorial_news_never_enters_debate():
    assert _condense("news", {"summary":"Headline", "overall_sentiment":1}) == {}
    assert _condense("earnings", {"summary":"Reported."}) == {"summary":"Reported."}


async def test_editorial_policy_applies_to_cached_reports(db):
    from app.agents.fingerprints import ISSUER_POLICY
    from app.agents.synthesis import _latest_report
    from app.models.analysis import AnalysisReport
    from app.quant.ai_features import _get_latest_report

    row = AnalysisReport(ticker="TIP", agent_type="valuation", run_date=date.today(),
                         report={"summary": "Older report"}, input_fingerprint={})
    db.add(row)
    await db.flush()
    for read in (_latest_report, _get_latest_report):
        assert await read(db, "TIP", "valuation") is None
    row.input_fingerprint = {"issuer_policy":ISSUER_POLICY}
    row.report = {"summary":"Updated report"}
    await db.flush()
    for read in (_latest_report, _get_latest_report):
        assert await read(db, "TIP", "valuation") == row.report


def test_mix_and_shocks_use_one_complete_basis():
    positions = [dict(ticker="ONE", shares=2, sector="Chip", estimated_weight=.7),
                 dict(ticker="TWO", shares=1, sector="Chip", estimated_weight=.3)]
    closes = dict(ONE=20, TWO=10)
    days = list(range(64))
    bars = {t: {i: 100 + i for i in days} for t in ("ONE", "TWO")}
    bars["SPY"] = {d: 100 for d in days}
    r = summarize(positions, 50, days, closes, bars)
    assert r["basis"] == "shares" and r["sector_weights"] == {"Chip": .5}
    assert r["shock"] == pytest.approx(-.1) and r["gap"] == pytest.approx(.315)
    assert r["pairs"][0]["corr"] == pytest.approx(1)
    assert exposures(positions, 50, {"ONE":20}) == (None, {})
    positions[1]["shares"] = None
    r = summarize(positions, 50, days, closes, bars)
    assert r["basis"] == "estimated" and r["single_shock"] == pytest.approx(-.14)
    assert r["mix"] == pytest.approx(.63)
    del bars["TWO"][6]
    incomplete = summarize(positions, 50, days, closes, bars)
    assert "gap" not in incomplete and "TWO" in incomplete["issue"] and "pairs" not in incomplete
    positions[1]["estimated_weight"] = .5
    assert exposures(positions, 50, closes) == (None, {})


def test_book_value_requires_matched_common_equity():
    table = ("($ and shares in thousands, except per share amounts) September 30, 2026 June 30, 2026 "
             "Equity (GAAP) $ 2,400 Common stock outstanding (as of period end) 300 100 "
             "Book value per common share (GAAP) $ 8.00")
    day, end = date(2026, 11, 2), date(2026, 9, 30)
    result = bank(table, end, 2400000, day, 12)
    assert result["price_book"] == 1.5 and result["implied_roe"] == pytest.approx(.15)
    assert "target" not in result
    for text in (table * 2, table.replace("8.00", "8.20"), table.replace("2,400", "2,500")):
        with pytest.raises(ValueError):
            bank(text, end, 2400000, day, 12)


SOURCE = "https://example.org/facts"
DAY = date(2026, 11, 5)


def test_foreign_quarters_fx_and_listing_basis():
    q = [dict(source=SOURCE, eps=1.0, reported=DAY, end=date(2025,12,31))]
    q.extend(dict(source=SOURCE, eps=1.0, reported=DAY, end=date(2026,m,30)) for m in (3,6,9))
    item = Foreign(kind="foreign", ticker="TEST", currency="EUR", captured=DAY, price_date=DAY,
                   listing_source=SOURCE, ordinary_per_listing=2.0, fx_date=DAY, usd_per_local=1.25,
                   fx_source=SOURCE, eps_basis="basic", quarters=q)
    assert foreign(item, 120)["trailing_pe"] == 12
    with pytest.raises(ValueError):
        foreign(item.model_copy(update=dict(fx_date=date(2026, 11, 4))), 120)
    with pytest.raises(ValueError):
        foreign(item.model_copy(update=dict(quarters=[item.quarters[0]]*4)), 120)


async def test_dated_fund_cannot_mix_quotes_or_use_stale_data(db, tmp_path, monkeypatch):
    item = Fund(kind="fund", ticker="TEST", captured=DAY, price_date=DAY, nav_date=DAY, nav_usd=100,
                sponsor_close_usd=101, nav_source=SOURCE, weights_source=SOURCE,
                weights_date=date(2026,9,30), top_issuers_pct={"One":25,"Two":12})
    assert fund(item, 101)["premium"] == pytest.approx(.01)
    assert fund(item, 101)["top_two_weight"] == .37
    with pytest.raises(ValueError):
        fund(item, 102)
    monkeypatch.setattr("app.valuation_model.specialist.ROOT", tmp_path)
    (tmp_path/"TEST.json").write_text(item.model_dump_json())
    ref = await specialist_check(db, "TEST", {"profile":"fund"}, today=date(2026,12,12))
    assert ref["unavailable"] and "31 days" in ref["summary"]
