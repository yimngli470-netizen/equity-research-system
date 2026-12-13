"""Regression cases for the accounting, valuation and report publication boundaries."""
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, func

from app.assessments.history import begin_run
from app.decision.engine import investment_view
from app.decision.presentation import house_view
from app.forecast.model import ScenarioPath, aggregate, compile_scenario
from app.ingestion.edgar import _check_net_revenue
from app.ingestion import fundamentals
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentRun
from app.models.financial import Financial
from app.models.portfolio import PortfolioPosition
from app.models.stock import Stock
from app.reconciliation.audit import Audit, FinancialConflict, statements
from app.reconciliation.forecast import compiled
from app.reconciliation.guidance import compare_guidance
from app.reconciliation.independent import independent, weighted
from app.reconciliation.portfolio import render, summarize
from app.reconciliation.service import latest, verify_receipt
from app.reconciliation.valuation import cash_flows, pricing, decision


def codes(a):
    return {f["code"] for f in a.findings}


def test_lender_requires_same_filing_same_quarter_and_units():
    r = dict(accn="filing", start="2026-01-01", end="2026-03-31")
    source = {"us-gaap": {tag: {"units": {"USD": [dict(r, val=amount)]}} for tag, amount in (
        ("InterestIncomeExpenseNet", 700), ("NoninterestIncome", 300))}}
    def check(**overrides):
        _check_net_revenue(source, {1: {**r, "val": 80, **overrides}})
    check(accn="other")
    check(end="2026-06-30")
    check(val=1000)
    with pytest.raises(FinancialConflict):
        check()
    source["us-gaap"]["NoninterestIncome"]["units"] = {"EUR": [dict(r, val=300)]}
    check()


@pytest.mark.asyncio
async def test_fallback_keeps_filings_and_checks_currency(db, monkeypatch):
    import pandas as pd
    end = date(2025, 12, 31)
    db.add(Financial(ticker="XYZ", period_end_date=end, revenue=200, period="Q4 FY2025", source="edgar"))
    await db.commit()
    income = pd.DataFrame({pd.Timestamp(d): {"Total Revenue": 10, "Diluted Average Shares": 25}
                           for d in (end, date(2025, 9, 30))})
    raw = SimpleNamespace(quarterly_income_stmt=income, quarterly_cashflow=pd.DataFrame(),
                          quarterly_balance_sheet=pd.DataFrame(), info={"financialCurrency": "EUR"})
    monkeypatch.setattr(fundamentals.yf, "Ticker", lambda _: raw)
    with pytest.raises(ValueError, match="currency"):
        await fundamentals.ingest_financials(db, "XYZ")
    raw.info["financialCurrency"] = "USD"
    assert await fundamentals.ingest_financials(db, "XYZ") == 1
    a, b = (await db.scalars(select(Financial).order_by(Financial.period_end_date.desc()))).all()
    assert (a.revenue, a.source, b.source, b.shares_outstanding) == (200, "edgar", "yfinance", 25)


def test_source_checks_preserve_uncertainty():
    a = Audit()
    q = dict(period_end_date="2026-03-31", source="edgar", revenue=25, net_income=40,
             eps=1.0, shares_outstanding=20, operating_cash_flow=34, free_cash_flow=36)
    statements(a, {"financials": [q]}, date(2026, 6, 1))
    assert codes(a) == {"top_line", "share_basis", "cash_flow"}
    a.require_consistent()
    statements(a, {"financials": [q, dict(q, period_end_date="2025-12-31", shares_outstanding=-1,
                scale=1000, currency="EUR", filed_date="2027-01-01")]}, date(2026, 6, 1))
    assert {"scale", "currency", "vintage", "invalid_amount"} <= codes(a)
    with pytest.raises(FinancialConflict):
        a.require_consistent()


def test_guidance_keeps_period_and_basis_separate():
    quote = ("Fiscal year 2027 guidance: earnings per share between $10 and $11. "
             "Second Quarter Fiscal 2027 Guidance GAAP Non-GAAP Q2FY27 Change "
             "Total Revenue $4,931 to $4,954 Operating Income $971 to $988 "
             "Diluted Earnings Per Share $2.55 to $2.60 $3.17 to $3.22 Dollars are in millions.")
    q1 = dict(eps=2.796, operating_income=978e6, revenue=4944e6)
    sources = [{"quotes": [quote], "date": "2026-11-19"}]
    a = Audit()
    compare_guidance(a, "Q1 FY2027", sources, q1)
    assert len(a.findings) == 1 and "2.796" in a.findings[0]["detail"]
    assert a.measures["guidance"]["revenue"]["low"] == 4931e6
    a.require_consistent()
    b = Audit()
    compare_guidance(b, "Q2 FY2027", sources, q1)
    assert not b.measures
    compare_guidance(b, "Q1 FY2027", [{"quotes": ["Q2 FY2027 adjusted EPS $4 to $5."]}], q1)
    assert not b.measures


def test_all_quarters_replay_with_injected_share_and_period_errors():
    ds = [{"end": end, "period": f"Q{i} FY2025", "shares": 500, "revenue": 10000+i*5}
          for i, end in enumerate(("2025-03-31", "2025-06-30", "2025-09-30", "2025-12-31"), 1)]
    inputs = {"drivers": ds, "medians": {}}
    raw = dict(revenue_yoy_path=[.13251]*12, operating_margin_path=[.23598]*12, net_factor=.79, share_change_qoq=-.012)
    path = ScenarioPath.from_llm(raw, {})
    def case():
        q = compile_scenario(path, [s["revenue"] for s in ds], date(2025,12,31), 500)
        return dict(quarters=q, **aggregate(q), net_factor=.79, share_change_qoq=-.012)
    p = {n: case() for n in ("base", "bear", "bull")}
    f = SimpleNamespace(as_of=date(2026,1,31), projections=p, assumptions={"scenarios": {k: raw for k in p}},
        base_next_q_eps=p["base"]["quarters"][0]["eps"], base_ntm_eps=p["base"]["ntm_eps"],
        base_ntm_revenue=p["base"]["ntm_revenue"])
    a = Audit()
    compiled(a, f, inputs)
    assert not a.findings and a.measures["projection_rows"] == 36
    p["bull"]["quarters"][11]["shares"] *= 1000
    p["bear"]["quarters"][1]["eps"] *= 2
    f.base_ntm_eps += 1
    ds[0]["end"] = "2024-03-31"
    compiled(a, f, inputs)
    assert {"projection_math", "aggregate", "headline", "anchor_period"} <= codes(a)
    with pytest.raises(FinancialConflict):
        a.require_consistent()


def test_receipt_change_does_not_disappear_during_publication():
    answer = dict(stance="Hold", report_markdown="Original assessment.", sources=[], target_usd=100)
    report = SimpleNamespace(author="opus", model="model", verdict="Hold",
                             body=dict(report_markdown=answer["report_markdown"], targets=[dict(usd=100)]))
    request = dict(author=report.author, model=report.model)
    a = Audit()
    verify_receipt(a, report, request, dict(response=dict(answer=answer)))
    assert not a.findings and a.measures["receipt_matched"]
    report.body["targets"][0]["usd"] = 105
    b = Audit()
    verify_receipt(b, report, request, dict(response=dict(answer=answer)))
    assert codes(b) == {"receipt"}
    with pytest.raises(FinancialConflict):
        b.require_consistent()


def test_missing_run_stays_visible_in_private_report():
    rows = [dict(ticker="<unknown>", reports={})]
    stats = summarize(rows)
    assert stats["holdings_by_level"]["gap"] == 1 and stats["reports"] == 0
    page = render(dict(rows=rows, summary=stats, generated_at="2026-01-01T00:00:00Z"))
    assert "&lt;unknown&gt;" in page and "<unknown>" not in page and "Report missing" in page


def test_dilution_and_target_earnings_window_are_checked():
    rows = [dict(shares=10, net_income=30, eps=3, end_approx=end)
            for end in ("2027-03-31", "2027-06-30", "2027-09-30", "2027-12-31")]
    case = dict(funded_quarters=rows, eps_at_horizon=12)
    a = Audit()
    cash_flows(a, {"bear":case}, date(2025,12,31), date(2026,12,31))
    assert not {"funded_eps","earnings_window"} & codes(a)
    rows[0]["eps"] = 4
    cash_flows(a, {"bear":case}, date(2025,12,31), date(2026,12,31))
    assert {"funded_eps","earnings_window"} <= codes(a)


def test_ledger_and_target_gate_do_not_silently_issue_a_hold():
    a = Audit()
    cash_flows(a, {"base": {"dcf": {"terminal_growth": .09, "discount_rate": .08}}},
               date(2026,1,1), date(2027,1,1))
    assert "cash_ledger" in codes(a)
    result = investment_view("BUY", [], {"leaning": "bull"}, "high", {"method":{"reconciliation":a.snapshot()}})
    assert house_view(result[0], "bull", result[2])["label"] == "Needs review"
    b = Audit()
    decision(b, "BUY", {"status":"unavailable"}, {}, {})
    assert "unpriced_buy" in codes(b)
    b.require_consistent()


def test_case_prices_and_weights_are_independent_of_published_target():
    cases = {k: dict(blended=n, w_dcf=.5, multiple=n+2, dcf=n-2, dcf_today=n-5, eps_at_horizon=5,
                     implied_forward_pe=n/5) for k,n in zip(("bear","base","bull"), (50,100,150))}
    packet = {"cases":{k:dict(target=v["blended"], implied_forward_pe=v["implied_forward_pe"])
                       for k,v in cases.items()}}
    probs = {"bear":.2,"base":.6,"bull":.2}
    judge = dict(reviewed_scenarios=packet, scenario_probabilities=probs.copy(),
        scenario_review=dict(reconciliation="Accepted.", status="accepted",
          cases={k:dict(reason="Checked.", **v) for k,v in packet["cases"].items()}))
    v = dict(method=dict(status="ready", scenario_packet=packet, target_date="2027-01-01"),
        price_at=100, price_target=100, probabilities=probs, scenarios=cases, upside=0,
        fair_value=95, as_of="2026-01-01", horizon_months=12)
    a = Audit()
    pricing(a, v, judge)
    assert not a.findings
    cases["bear"]["implied_forward_pe"] = 1
    cases["base"]["dcf"] += 7
    probs["bull"] = .4
    pricing(a, v, judge)
    assert {"blend", "implied_pe", "weight", "probability", "weighted_price", "upside"} <= codes(a)


def test_explicit_weighted_mean_is_distinct_from_final_target():
    text = """| Scenario | p | Price | +Divs |
|---|---|---|---|
| Bear |25%|$109|$115|
| Base |50%|$163|$170|
| Bull |25%|$212|$219|

Probability‑weighted price ≈ **$165**. I choose $173.
"""
    a = Audit()
    weighted(a, text)
    assert a.measures["scenario_math"]["computed"] == 161.75
    assert codes(a) == {"weighted_claim"}
    b = Audit()
    weighted(b, text.replace("165", "162"))
    assert not b.findings
    c = Audit()
    weighted(c, text.replace("| Price |","| Price (€) |"))
    assert not c.measures


def test_independent_hurdle_does_not_launder_a_hypothetical_quote():
    a = Audit()
    body = dict(quote_usd=100,quote_date="2025-01-01", required_return_pct=15,
          targets=[{"usd":133.1,"date":"2028-01-01"}],
          report_markdown="If the price falls to $50 this offers 39% annualized appreciation.")
    independent(a, body, "Hold", "2028-01-01", date(2025,1,2), {})
    assert abs(a.measures["price_cagr_pct"]-10)<.02 and not a.findings
    body["report_markdown"] = "The implied 22% annualized appreciation assumes no dividends."
    independent(a, body, "Hold", "2028-01-01", date(2025,1,2), {})
    assert codes(a) == {"price_cagr"}


@pytest.mark.asyncio
async def test_replay_read_only_no_filling_gaps_from_prior_runs(db, client):
    db.add_all([Stock(ticker="XYZ", name="Test"), PortfolioPosition(ticker="XYZ", shares=2)])
    await db.commit()
    first = await begin_run(db, "XYZ", uuid4())
    current = await begin_run(db, "XYZ", uuid4())
    await db.commit()
    count = await db.scalar(select(func.count()).select_from(ResearchEvidence))
    assert first.id != current.id
    path = f"/api/independent-assessments/XYZ/runs/{current.id}/reconciliation"
    actual = (await client.get(path)).json()
    assert actual == (await latest(db))[0]
    assert all(r["status"]=="missing" for r in actual["reports"].values())
    assert (await client.get(path.replace("XYZ","ABC"))).status_code == 404
    assert await db.scalar(select(func.count()).select_from(ResearchEvidence)) == count
    assert await db.scalar(select(func.count()).select_from(AssessmentRun)) == 2
