"""A supported non-entry rating survives a missing target, never a broken evidence chain."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace as Record

import pytest

from app.assessments.opinion import opinion_basis
from app.assessments.opportunities import screen
from app.assessments.recommendations import recommendation
from app.decision.presentation import house_view
from app.models.document import Document
from app.valuation_model.economics import MODEL_VERSION
from app.valuation_model.investigation import _challenge

DAY = date(2026, 12, 21)
AT = datetime(2026, 12, 21, 23, tzinfo=timezone.utc)
Q = date(2026, 9, 30)
SOURCE = "https://www.sec.gov/Archives/edgar/data/123/123/release.htm"


def fixture(signal="HOLD", lean="neutral", entry="wait"):
    packet = dict(price=80., price_date=str(DAY), target_date="2027-12-21", forecast_id=5)
    method = dict(version=MODEL_VERSION, financial_end=str(Q), price_date=str(DAY),
                  scenario_packet=packet, status="unavailable")
    action = dict(mechanism="See renewal volumes", entry=entry, verified_source=SOURCE,
                  issuer_quote="Renewals fell", exit_basis="business_impairment")
    judge = dict(ticker="AA", leaning=lean, investment_action=action,
                 reviewed_scenarios=packet, scenario_review={"status": "unavailable"})
    body = dict(status="unavailable", forecast_id=5, price_at=80., valuation_day=str(DAY),
                price_date=str(DAY), judge_leaning=lean,
                report_markdown="Investment view (1–3 years). Monitor retention.")
    run = Record(event_at=AT, id="run", ticker="AA", evidence_id="facts", as_of=DAY)
    report = Record(id="published", run_id="run", status="published", author="house", event_at=AT,
                    verdict=signal, body=body)
    original = dict(as_of=str(DAY), price_at=80., method=method)
    saved = deepcopy(dict(starting_evidence="facts", decision=body, judge=judge, valuation=original))
    price = Record(as_of=DAY, forecast_as_of=Q, horizon_months=12, ticker="AA",
                   price_at=80., price_target=None, method=deepcopy(method))
    facts = dict(financials=[dict(period_end_date=str(Q), source="edgar", revenue=1.)])
    row = dict(ticker="AA", day=DAY, period=Q, view=house_view(signal, lean, body["report_markdown"]),
               key="run", changed=None, next_test=None, target=None, risks=[], target_day=None,
               house_publication={"blocked": False})
    return dict(row=row, run=run, report=report, saved=saved, price=price, facts=facts, specialist=None, today=DAY)


async def test_wait_survives_missing_target_but_cannot_qualify_or_override_evidence(db):
    args = fixture()
    basis = await opinion_basis(db, **args)
    assert basis
    row = args["row"]
    def read():
        return recommendation(row, run=args["run"], facts=args["facts"], reports={"house": args["report"]},
            periods=[dict(period_end_date=Q)], price=args["price"], quote=Record(close=80., date=DAY),
            expected=DAY, now=AT, health=dict(status="current"), scope=True, basis=basis)
    c = read()
    assert (c["label"], c["pricing"], c["entry"], c["target"]) == ("Hold", "rated_only", "Deferred", None)
    assert c["target_reason"] and not c["portfolio_action"]
    result = screen(dict(row, current=c, held=False, monitoring={}), [], "earnings")
    assert not result["eligible"] and "research-only" in result["reason"]
    row["evidence_issue"] = "A newer filing exists."
    assert read()["label"] is None and read()["rating_basis"] is None
    row.update(evidence_issue=None, risks=[{"kind": "breach"}])
    assert read()["label"] is None


async def test_exit_needs_actual_same_issuer_evidence(db):
    args = fixture("REDUCE", "bear")
    assert not await opinion_basis(db, **args)
    for issuer, quoted in [("BB", "Renewals fell"), ("AA", "Renewals rose"), ("AA", "Renewals  fell")]:
        db.add(Document(ticker=issuer, date=DAY, source_url=SOURCE, doc_type="earnings_release",
                        content=quoted, title="Quarterly release"))
        await db.flush()
        assert bool(await opinion_basis(db, **args)) == (issuer == "AA" and "fell" in quoted)
    args["saved"]["judge"]["investment_action"]["exit_basis"] = "valuation"
    assert not await opinion_basis(db, **args)


async def test_eligible_judge_needs_explicit_recorded_valuation_cap_for_hold(db):
    assert not await opinion_basis(db, **fixture("BUY", "bull", "eligible"))
    args = fixture("HOLD", "bull", "eligible")
    assert not await opinion_basis(db, **args)
    args["report"].body["risk_flags"] = [{"level": "critical", "category": "valuation"}]
    args["saved"]["decision"] = deepcopy(args["report"].body)
    assert await opinion_basis(db, **args)


@pytest.mark.parametrize("change", ["conflict", "unlinked", "changed", "expired", "newer", "eps", "split",
                                    "unverified", "mismatch", "blocked", "target", "forecast", "currency"])
async def test_no_opinion_exception(db, change):
    x = fixture()
    if change == "conflict":
        x["price"].method["disagreement"] = {"gap": 40}
    elif change == "unlinked":
        x["saved"]["starting_evidence"] = "other"
    elif change == "changed":
        x["price"].method["scenario_packet"]["price"] = 79
    elif change == "expired":
        x["today"] += timedelta(days=31)
    elif change == "newer":
        x["row"]["period"] = DAY
    elif change == "eps":
        x["saved"]["judge"]["adjusted_eps_review_required"] = True
    elif change == "split":
        x["row"]["distribution"] = True
    elif change == "unverified":
        x["facts"]["financials"][0]["source"] = "vendor"
    elif change == "mismatch":
        x["saved"]["judge"]["reviewed_scenarios"] = {}
    elif change == "blocked":
        x["price"].method["reconciliation"] = dict(findings=[{"level": "block"}])
    elif change == "target":
        x["price"].price_target = 111
    elif change == "forecast":
        x["price"].method["version"] = "old"
    elif change == "currency":
        x["specialist"] = dict(kind="foreign", current_basis=False)
    assert await opinion_basis(db, **x) is None


def test_fixed_margin_sales_equivalence_requires_reproducible_inputs():
    cases = {n: dict(target=v) for n, v in zip(("bear", "base", "bull"), (85., 100., 120.))}
    cases["base"].update(normalized_pe=dict(sales=1000., applied_margin=.25, historical_margin=.25),
                         dcf_target=35., multiple_target=100., applied_earnings_multiple=12.)
    p = dict(cases=cases, price=80., price_date=str(DAY), target_date="2027-12-21", multiple_check=dict(
             sales_test=dict(equivalent_ps=3., target_sales=1000., flat_price_sales=800.)))
    def explain():
        return _challenge(p, 80., DAY, {}, "matched")
    assert explain()["kind"] == "cycle" and "3.00×" in explain()["finding"]
    cases["base"]["normalized_pe"]["applied_margin"] = .3
    assert explain()["kind"] != "cycle"


def test_coverage_repair_depends_on_request_and_new_financials():
    from app.assessments.recommendations import resolution
    for attempt in ("no_request", "not_requested"):
        assert "linked House" in resolution({}, dict(attempts=dict(house=attempt)), [])
    c = dict(attempts=dict(house="published"), target=None, target_reason="Missing forecast.")
    row = dict(evidence_issue=f"New financials through {Q} arrived after this report.")
    statements = [dict(period_end_date=Q, stock_based_comp=None)]
    assert "cash-settled" in resolution(row, c, statements)
    statements[0]["stock_based_comp"] = 10
    assert "cash-settled" not in resolution(row, c, statements)
