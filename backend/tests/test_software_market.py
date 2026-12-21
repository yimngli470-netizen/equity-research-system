"""Dated issuer histories with synthetic prices and forward estimates."""
import csv
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.forecast.model import _add_months
from app.reconciliation.audit import Audit
from app.reconciliation.software_market import prices
from app.valuation_model import software_market as market


PERIOD = date(2026, 9, 30)
DAY = date(2026, 12, 30)


@pytest.fixture(params=["NOW", "MSFT"])
def inputs(request):
    ticker = request.param
    company = "servicenow" if ticker == "NOW" else "microsoft"
    with Path(market.__file__).with_name(company + "_filings.csv").open() as src:
        filings = [date.fromisoformat(r["filed"]) for r in csv.DictReader(src)]
    quotes = [(day + timedelta(days=1), 300 if i//4 % 2 else 100) for i, day in enumerate(filings)]
    forecast = SimpleNamespace(ticker=ticker, as_of=DAY, content_sha256="forecast")
    scenarios = {}
    for name, scale in (("bear", .8), ("base", 1.), ("bull", 1.2)):
        rows = [dict(end_approx=str(_add_months(PERIOD, i*3)), shares=2e9, gross_margin=.7,
                     revenue=scale*(10e9 if i <= 5 else 12e9), operating_income=scale*(1e9 if i <= 5 else 1.25e9),
                     operating_cash_margin=.5 if i <= 5 else .4, capex_margin=.15) for i in range(1, 13)]
        scenarios[name] = dict(funded_quarters=rows, dcf=dict(target_shares=2.1e9))
    return dict(prices=quotes + [(DAY, 100)], forecast=forecast, scenarios=scenarios,
                spot=100, day=DAY, at=DAY, period=PERIOD)


def test_software_anchors_and_coupled_tampering(inputs):
    model = market.calculate(**inputs)
    ticker = model["ticker"]
    version, primary, check = market.MODELS[ticker]
    route = dict(price_model=version, primary=primary, check=check, profile=market.PROFILES[ticker])
    method = dict(assignment=route, selected=primary, explicit_reinvestment=True,
                  financial_end=str(PERIOD), price_date=str(DAY))
    market.apply_prices(method, inputs["scenarios"], model)
    value = dict(method=method, price_at=100, horizon_months=12)
    cases = {k: dict(multiple=c["multiple_value"], check_price=c["check_price"], w_dcf=0,
                     multiple_pe=c["multiple_pe"]) for k, c in inputs["scenarios"].items()}
    base = cases["base"]
    equity, debt = 100*model["opening_shares"], model["opening_debt"]
    # Gross profit grows 20%. Only enterprise multiples use debt, and per-share
    # operating earnings already include the forecast share count.
    gross = round(((equity+debt)*1.2-debt)/2100, 2)
    if ticker == "MSFT":
        assert base["multiple_pe"] == pytest.approx(100/1.6)
        assert (base["multiple"], base["check_price"]) == (125, gross)
    else:
        assert base["multiple_pe"] is None
        assert (base["multiple"], base["check_price"]) == (gross, round(equity*.96/2100, 2))
    packet = dict(market_model=deepcopy(model), explicit_reinvestment=True)
    audit = Audit()
    prices(audit, value, cases, packet)
    assert not audit.findings and audit.measures["market_cases"] == 3
    model["gross_bounds"]["low"] /= 2
    with pytest.raises(ValueError):
        prices(audit, value, cases, packet)
    packet["market_model"] = deepcopy(model)
    prices(audit, value, cases, packet)
    assert {f["code"] for f in audit.findings} == {"market_anchor", "market_price"}


def test_software_rejects_stale_or_incomplete_evidence(inputs):
    with pytest.raises(ValueError):
        market.calculate(**dict(inputs, at=DAY+timedelta(days=8)))
    with pytest.raises(ValueError):
        market.calculate(**dict(inputs, prices=inputs["prices"][-17:]))
    inputs["scenarios"]["bear"]["forecast_adjustments"] = ["gross_margin_path: padded"]
    with pytest.raises(ValueError):
        market.calculate(**inputs)


def test_software_requires_close_strictly_after_filing_and_ignores_later_prices(inputs):
    filed = date(2026, 10, 28)
    inputs["forecast"].as_of = filed
    inputs.update(day=filed, at=filed, period=date(2026, 6, 30))
    inputs["prices"].append((filed, 100))
    model = market.calculate(**inputs)
    assert model["period"] == "2026-06-30"
    inputs["prices"] = [(d, p) for d, p in inputs["prices"] if d <= filed]
    assert market.calculate(**inputs) == model
    with pytest.raises(ValueError):
        market.calculate(**dict(inputs, period=PERIOD))


async def test_reconcile_against_frozen_assumptions(inputs, monkeypatch):
    from unittest.mock import AsyncMock
    from app.forecast import issuer_guidance
    from app.reconciliation import software_market as review
    from app.valuation_model import cash_budget, software_cash

    forecast = inputs["forecast"]
    model = market.calculate(**inputs)
    budget = {"history": []}
    packet = dict(market_model=model, assignment=dict(price_model=model["version"]),
                  reserve_tests={k: dict(software_cash.liquidity(), peak=0.) for k in market.CASES})
    method = dict(price_date=str(DAY), financial_end=str(PERIOD), market_model=model,
                  cash_budget=budget, scenario_packet=packet, reserve_tests=deepcopy(packet["reserve_tests"]))
    scenarios = inputs["scenarios"]
    forecast.projections, forecast.assumptions = {}, {"scenarios": {}}
    for name, case in scenarios.items():
        for row in case["funded_quarters"]:
            row["net_income"] = row["operating_income"]*.8
        case["valuation_inputs"] = dict(operating_cash_margin=[.5, .4, .4], capex_margin=[.15]*3)
        forecast.projections[name] = dict(quarters=deepcopy(case["funded_quarters"]))
        forecast.assumptions["scenarios"][name] = dict(
            gross_margin_path=[.7]*12, valuation_inputs=deepcopy(case["valuation_inputs"]))
    history = [SimpleNamespace(source="edgar", period_end_date=_add_months(PERIOD, -3*i),
                 filed_date=date(2026, 10, 28), shares_outstanding=model["opening_shares"]*1e6,
                 revenue=model["filed_sales"]*25e4, gross_profit=model["filed_gross"]*25e4,
                 operating_cash_flow=model["filed_cfo"]*25e4, operating_income=model["filed_operating"]*25e4)
               for i in range(4)]
    db = SimpleNamespace(get=AsyncMock(return_value=forecast),
                         scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: history)))
    monkeypatch.setattr(issuer_guidance, "guidance_sources", AsyncMock(return_value=[]))
    monkeypatch.setattr(cash_budget, "cash_inputs", lambda *_: deepcopy(budget))
    monkeypatch.setattr(software_cash, "prepare", lambda *_: None)
    monkeypatch.setattr(review, "load_market", AsyncMock(return_value=model))

    async def findings():
        audit = Audit()
        await review.inputs(audit, db, forecast.ticker, 1, dict(
            method=method, scenarios=scenarios, price_at=100), DAY)
        return audit.findings

    assert await findings() == []
    scenarios["base"]["valuation_inputs"]["capex_margin"][0] = .14
    assert "cash assumptions changed" in (await findings())[0]["detail"]
    scenarios["base"]["valuation_inputs"]["capex_margin"][0] = .15
    if forecast.ticker == "MSFT":
        method["reserve_tests"]["bear"]["limit"] *= 2
        assert "liquidity" in (await findings())[0]["detail"]
    else:
        scenarios["base"]["funded_quarters"][0]["net_income"] += 1
        assert "quarterly inputs changed" in (await findings())[0]["detail"]
