"""Prospective price sensitivities never change the binding targets or ratings."""
from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.assessments.history import begin_run, read_run
from app.assessments.house import publish_decision
from app.forecast.model import _add_months
from app.models.accountability import ResearchEvidence
from app.models.stock import Stock
from app.reconciliation.audit import Audit
from app.valuation_model.economics import ValuationPolicy, window_total
from app.valuation_model.equity import equity_dcf
from app.valuation_model.market_outlook import calculate, for_publication, market_outlook
from app.valuation_model.target import scenario_summary


def example(at=date(2026, 1, 1), close=75.):
    start = at.replace(day=1)
    due = _add_months(at, 12)
    end = _add_months(due, 12)
    cases = {}
    weights = dict(bear=.20, base=.50, bull=.30)
    for name, income in zip(weights, (65., 100., 145.)):
        qs = [dict(end_approx=str(_add_months(start, 3*(i+1))), revenue=1000.,
                   shares=100., net_income=income, eps=income/100.) for i in range(12)]
        policy = ValuationPolicy(6, .02 if name == "bear" else .03, 1., "fixture")
        dcf = equity_dcf(qs, .8, .10, policy, at, due, 100., reference_price=close, stock_comp_ratio=0)
        cases[name] = dict(dcf=dcf, funded_quarters=qs, w_dcf=1., blended=dcf["price_at_horizon"],
                           eps_at_horizon=window_total(qs, due, end, "eps"))
    official = round(sum(weights[n]*c["blended"] for n, c in cases.items()), 2)
    packet = dict(forecast_id=7, price=close, price_date=str(at-timedelta(days=1)), target_date=str(due),
                  cases={n: dict(dcf_weight=1, target=c["blended"], dcf_target=c["blended"],
                                 forward_gaap_eps=round(c["eps_at_horizon"], 4)) for n, c in cases.items()})
    method = dict(status="ready", valuation_date=str(at), price_date=str(at-timedelta(days=1)),
                  target_date=str(due), earnings_start=str(due), earnings_end=str(end),
                  earnings_basis="GAAP", scenario_packet=packet,
                  reconciliation=Audit(measures=dict(forecast_id=7, weighted_target=official)).snapshot())
    return SimpleNamespace(as_of=at, ticker="ABC", price_at=close, horizon_months=12,
                           scenarios=cases, method=method, price_target=official, probabilities=weights)


def snapshot(pt):
    return dict(method=pt.method, price_target=pt.price_target, price_at=pt.price_at,
                probabilities=pt.probabilities, scenarios=scenario_summary(pt.scenarios))


@pytest.mark.parametrize("close", [23., 75.])
def test_round_trip_and_residual_value_on_both_sides_of_fair_value(close):
    pt = example(close=close)
    saved = deepcopy(pt)
    result, inputs = market_outlook(pt)
    assert result and result == calculate(inputs) and pt == saved
    assert result["role"] == "research_only"
    rates = result["rates"]
    assert rates["house"] == .1
    assert (rates["unchanged"] < .1) == (close > 50)
    assert rates["halfway"] == pytest.approx((.1+rates["unchanged"])/2)
    assert 0 < result["terminal_fraction"] < 1
    assert result["current_eps"] == 4.
    first, third = result["horizons"]
    assert [first["months"], third["months"]] == [12, 36]
    assert first["weighted"]["house"] == pt.price_target
    assert first["constant_pe_price"] == close
    assert third["earnings_through"] == "2030-01-01"
    assert third["cases"]["base"]["eps"] == pytest.approx(pt.scenarios["base"]["dcf"]["ni_years"][3]/100)
    # At a fiscal boundary the steady-rate price equals the original investment
    # compounded to that date less every elapsed distribution compounded to then.
    for h in (first, third):
        day = date.fromisoformat(h["date"])
        compound = lambda when: (1+rates["unchanged"]) ** ((day-when).days/365.25)
        paid = sum(.8 * compound(_add_months(pt.as_of, i)) for i in range(3, h["months"]+1, 3))
        expected = close*compound(pt.as_of) - paid
        assert h["cases"]["base"]["prices"]["unchanged"] == round(expected, 2)
        assert h["flat_price_pe"] * h["cases"]["base"]["eps"] == pytest.approx(close)
        assert (h["break_even_rate"] > rates["unchanged"]) == (expected > close)
        for key in rates:
            expected = sum(c["weight"] * c["prices"][key] for c in h["cases"].values())
            assert h["weighted"][key] == pytest.approx(expected, abs=.011)
    for name, c in first["cases"].items():
        assert c["prices"]["house"] == pt.scenarios[name]["blended"]
        assert c["forward_pe"]["house"] == pytest.approx(c["prices"]["house"]/c["eps"], abs=.003)


def test_as_of_inside_quarter_and_extrapolated_earnings():
    pt = example(date(2027, 12, 17))
    result, saved = market_outlook(pt)
    assert result and calculate(deepcopy(saved)) == result
    h = result["horizons"][1]
    assert result["explicit_end"] == "2030-12-01"
    rows = pt.scenarios["base"]["dcf"]
    # The second fiscal year includes leap day 2032.
    expected = (rows["ni_years"][3] * 349/365 + rows["ni_years"][4] * 16/366) / 100
    assert h["cases"]["base"]["eps"] == pytest.approx(expected, abs=1e-6)
    assert saved["cases"]["bear"]["growth"] != saved["cases"]["base"]["growth"]


@pytest.mark.parametrize("issue", ["date", "future", "cash", "earnings", "weight", "horizon", "target",
                                   "blocked", "tail", "rate", "disagreement", "forecast", "price", "stale", "packet"])
def test_withhold_malformed_or_mismatched_inputs(issue):
    pt = example()
    base = pt.scenarios["base"]
    dcf = base["dcf"]
    if issue == "date":
        dcf["cash_flows"][4]["start"] = "2027-01-02"
    elif issue == "future":
        pt.method["price_date"] = "2026-01-02"
    elif issue == "cash":
        dcf["cash_flows"][0]["per_share"] = -1
    elif issue == "earnings":
        base["funded_quarters"][-1]["net_income"] = 0.
    elif issue == "weight":
        pt.probabilities["bear"] = float("nan")
    elif issue == "horizon":
        pt.horizon_months = 36
    elif issue == "target":
        pt.price_target += 1
    elif issue == "blocked":
        pt.method["reconciliation"]["findings"] = [{"level": "block"}]
    elif issue == "tail":
        dcf["ni_years"][3] *= 1.01
    elif issue == "rate":
        dcf["discount_rate"] = dcf["terminal_growth"]
    elif issue == "disagreement":
        pt.method["disagreement"] = {"reason": "unresolved"}
    elif issue == "forecast":
        pt.method["scenario_packet"]["forecast_id"] = 9
    elif issue == "packet":
        pt.method["scenario_packet"]["cases"]["bull"]["target"] += .01
    elif issue == "price":
        pt.price_at += 1
    elif issue == "stale":
        pt.method["price_date"] = "2025-12-24"
    assert market_outlook(pt) == (None, None)


def test_a_one_cent_difference_is_never_replaced_with_the_official_target():
    _, inputs = market_outlook(example())
    inputs["house_target"] += .01
    with pytest.raises(ValueError, match="12-month value"):
        calculate(inputs)


@pytest.mark.asyncio
async def test_capture_only_the_matching_new_publication(db, monkeypatch):
    db.add(Stock(ticker="ABC", name="Example"))
    await db.commit()
    run = await begin_run(db, "ABC", uuid4())
    pt = example(run.as_of)

    async def reviewed(*args, **kwargs):
        return Audit(measures=dict(weighted_target=pt.price_target))

    monkeypatch.setattr("app.reconciliation.service.house_checks", reviewed)
    decision = SimpleNamespace(ticker="ABC", date=run.as_of, reasoning="Reason", confidence="low",
                               risk_flags=[], final_signal="HOLD")
    target = snapshot(pt)
    old_run = await begin_run(db, "ABC", uuid4())
    await publish_decision(db, old_run.id, decision, target, {})
    await publish_decision(db, run.id, decision, target, {}, valuation_row=pt)
    await db.commit()
    first, = (await read_run(db, "ABC", old_run.id))["reports"]
    second, = (await read_run(db, "ABC", run.id))["reports"]
    assert "market_outlook" not in first["body"]
    body = second["body"]
    assert second["verdict"] == first["verdict"] == "HOLD"
    assert body["targets"] == first["body"]["targets"] == [dict(date=pt.method["target_date"], usd=pt.price_target)]
    evidence = (await db.get(ResearchEvidence, second["evidence_id"])).payload
    assert evidence["market_calculation"]["status"] == "recorded"
    assert calculate(evidence["market_calculation"]["inputs"]) == body["market_outlook"]
    for change in (dict(forecast_id=99), dict(price_date=None), dict(scenarios={}), dict(targets=[]),
                   dict(status="review_required"), dict(reconciliation={"findings": [{"level": "block"}]})):
        assert for_publication(pt, run, {**body, **change}, target)[0] is None
    pt.scenarios.clear()
    assert calculate(evidence["market_calculation"]["inputs"]) == body["market_outlook"]
