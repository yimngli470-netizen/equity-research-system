"""Sanitized numerical examples. No external sources or new analyst calls."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

from sqlalchemy import func, select

from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentReport, AssessmentRun
from app.valuation_model import investigation as module

DAY = date(2026, 12, 18)


def packet():
    return dict(price=150., price_date=str(DAY), target_date="2027-12-20", forecast_id=19,
                cases=dict(bear=dict(target=40.), base=dict(target=80., dcf_target=80.,
                           multiple_target=160., forward_gaap_eps=6.), bull=dict(target=110.)))


def test_required_growth_and_alternative_outside_range():
    p = dict(packet(), reverse_dcf=dict(price=150., required_growth=.2, mature_income=121.,
              year_three_income=100., years=2, as_of=str(DAY), end="2031-09-30", rate=.1, stable_growth=.03))
    p["cases"]["base"]["maturity"] = dict(sales=400., income=121.)
    stress = dict(tests=[dict(test="base", target=80.), dict(test="low rate", target=94.),
                         dict(test="high rate", target=70.), dict(test="blocked", target=None)])
    view = module._challenge(p, 150., DAY, None, "Dated", stress=stress)
    assert "20.0%" in view["finding"] and "10.0%" in view["finding"]
    assert view["reference_only"] and "outside" in view["test"]
    assert any(r["value"] == "+10.0 pp" for r in view["checks"])
    assert any(r["value"] == "36.0%" for r in view["checks"])
    assert any(r["value"] == "$94.00" and "1 blocked" in r["detail"] for r in view["checks"])
    assert module._challenge(p, 149., DAY, None, "Dated")["status"] == "limited"
    p["price_date"] = "2026-12-19"
    assert module._challenge(p, 150., DAY, None, "Dated")["status"] == "limited"


def test_cash_ramp_replays_frozen_price_and_rejects_unmatched_margin():
    factor, _, _ = module.equity_factor(1000., 10., .10, .12)
    c = dict(sales=[850., 920., 1000.], final_shares=10., growth=.10,
             required_margins={"12": 150. / factor}, aws_growth=.22)
    p = dict(packet(), market_model=dict(version="amzn-segments-1", quote_date=str(DAY),
             spot=150., cases=dict(base=c)))
    view = module._challenge(p, 150., DAY, None, "Dated")
    assert f"{150./factor:.1%}" in view["finding"]
    faster, _, _ = module.equity_factor(1000., 10., .10, .12, ramp=5)
    assert faster > factor and any(r["value"] == f"{150./faster:.1%}" for r in view["checks"])
    c["required_margins"]["12"] *= 1.05
    assert module._challenge(p, 150., DAY, None, "Dated")["status"] == "limited"


def test_first_quarter_draw_is_conditional_on_available_cash_and_filing_date():
    q = dict(end="2026-12-30", operating=37e9, capex=43e9)
    method = dict(cash_plan=dict(first_quarters=dict(base=q)), financial_end="2026-09-30")
    row = dict(source="edgar", cash_and_equivalents=12e9, period_end_date="2026-09-30", filed_date="2026-10-31")
    view = module._funding(method, [row], DAY, "Dated")
    assert "$6.00B" in view["finding"] and "$4.80B" in view["finding"]
    assert view["checks"][-1]["value"] == "$38.20B" and view["status"] == "limited"
    row["filed_date"] = "2026-12-19"
    assert len(module._funding(method, [row], DAY, "Dated")["checks"]) == 1


def test_cash_settlement_never_treats_gross_cash_as_unencumbered():
    gap = dict(shortfall=40e6, scenario="bear", filed_cash=1000e6, cash_period="2026-09-30",
               shortfalls=[dict(end="2030-09-30", deficit=40e6)])
    view = module._funding(dict(tail_funding_gap=gap), [], DAY, "Dated")
    assert "bear" in view["finding"] and view["checks"][-1]["value"] == "4.0%"
    assert view["status"] == "limited"
    gap["shortfall"] = 39e6
    assert module._funding(dict(tail_funding_gap=gap), [], DAY, "Dated")["kind"] == "evidence"


def test_compensation_recheck_is_separate_and_never_uses_zero(monkeypatch):
    rows = [dict(period_end_date="2026-09-30", filed_date="2026-11-03",
                 revenue=1000., stock_based_comp=None) for _ in range(8)]
    monkeypatch.setattr(module, "supplement", lambda t, r, d: (r, None))
    assert module._compensation("AAA", rows, DAY, "Dated")["status"] == "limited"
    monkeypatch.setattr(module, "supplement", lambda t, r, d:
                        ([SimpleNamespace(revenue=1000., stock_based_comp=10.)] * 8, {"captured": str(d)}))
    view = module._compensation("AAA", rows, DAY, "Dated")
    assert "1.00%" in view["finding"] and "Supplement checked" in view["basis"]
    assert rows[0]["stock_based_comp"] is None


def test_specialist_keeps_its_own_date_and_never_issues_target():
    reference = dict(through="2026-12-03", title="Bank", price_book=1.5, outlook_issue="Missing assumptions.")
    view = module._specialist(reference, DAY, "Dated")
    assert "15.0%" in view["finding"] and "2026-12-03" in view["basis"]
    assert view["reference_only"] and view["status"] == "limited" and "target" not in view


async def test_linked_published_run_only_and_no_actions(db, monkeypatch):
    monkeypatch.setattr(module, "route_for", lambda t: None)
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    p = packet()
    body = dict(price_date=str(DAY), price_at=150., forecast_id=19,
                scenarios={k: dict(blended=v["target"]) for k,v in p["cases"].items()})
    method = dict(price_date=str(DAY), target_date=p["target_date"], scenario_packet=p,
                  issues=["Judge challenged the range. An operating funding gap is possible."])
    db.add_all([ResearchEvidence(id="s", payload=dict(financials=[])),
                ResearchEvidence(id="e", payload=dict(starting_evidence="s", decision=body,
                                 valuation=dict(method=method)))])
    await db.flush()
    db.add(AssessmentRun(id="r", ticker="AAA", as_of=now.date(), event_at=now,
                         origin="company_pipeline", evidence_id="s"))
    await db.flush()
    db.add(AssessmentReport(id="p", run_id="r", author="house", attempt=1, model="House",
                            status="published", body=body, event_at=now, evidence_id="e"))
    await db.commit()
    assert not await module.investigate(db, {"BBB": "r"}, today=now.date())
    assert not await module.investigate(db, {"AAA": "r"}, today=DAY)
    view = (await module.investigate(db, {"AAA": "r"}, today=now.date()))["AAA"]
    assert view["kind"] == "earnings" and "25.0×" in view["finding"]
    assert not db.new and not db.dirty
    assert await db.scalar(select(func.count()).select_from(AssessmentReport)) == 1
