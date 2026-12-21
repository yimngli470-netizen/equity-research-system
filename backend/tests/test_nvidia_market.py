from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.forecast.model import _add_months
from app.valuation_model import nvidia_market as nv
from app.valuation_model.market import pricing_route
from app.reconciliation.audit import Audit
from app.reconciliation.nvidia_market import prices
from app.decision.engine import entry_support

DAY = date(2026, 12, 21)
PERIOD = date(2026, 10, 25)


def inputs(monkeypatch):
    # Thirty-six dated quarterly observations. Use prices independent of the forecast.
    panel = []
    for i in range(36):
        end = _add_months(PERIOD, 3*(i-35))
        panel.append(dict(period=end, date=end+timedelta(days=46), filed=end+timedelta(days=45),
                          price=150 if (i//4)%2 else 100, netdebt=-50, gross=200, operating=100,
                          shares=10, url="filed"))
    monkeypatch.setattr(nv, "nvidia_panel", lambda quotes: panel)
    cases = {}
    for name, scale in zip(nv.NAMES, (.75, 1., 1.3)):
        cases[name] = dict(dcf=dict(target_shares=10e6),
           funded_quarters=[dict(end_approx=str(_add_months(DAY, 3*i)),
                                 operating_income=25e6*(1 if i<=4 else scale if i<=8 else scale**2),
                                 revenue=120e6, gross_margin=.6, shares=10e6)
                            for i in range(1,13)])
    f = SimpleNamespace(ticker="NVDA", content_sha256="hash", as_of=DAY)
    return ([(DAY,100.)], f, cases, 100., DAY, DAY, PERIOD)


def test_reprice_only_growth_after_the_target_earnings_and_use_net_cash(monkeypatch):
    args = inputs(monkeypatch)
    model = nv.calculate(*args)
    cases = model["cases"]
    assert model["pe"] == pytest.approx(100/8.3)
    assert model["gross_multiple"] == pytest.approx(950/288)
    assert cases["base"]["primary"] == cases["base"]["check"] == 100
    assert cases["bear"]["unchanged_pe_price"] == 75
    assert cases["bear"]["primary"] == 56.25
    assert cases["bull"]["primary"] == 169
    assert cases["bear"]["check"] < 100 < cases["bull"]["check"]
    assert 1 < cases["bull"]["gross_multiple"]/model["gross_multiple"] < model["median_gross_multiple"]/model["trailing_gross_multiple"]
    args[2]["base"]["dcf"]["target_shares"] = 12e6
    changed = nv.calculate(*args)["cases"]["base"]
    assert changed["check"] == 83.33 and changed["primary"] == 100


def test_missing_margin_or_mismatched_data_blocks_pricing(monkeypatch):
    args = inputs(monkeypatch)
    with pytest.raises(ValueError):
        nv.calculate(*args[:-1], DAY)
    with pytest.raises(ValueError):
        nv.calculate(*args[:4], DAY-timedelta(days=8), DAY, PERIOD)
    args[2]["bull"]["funded_quarters"][3]["gross_margin"] = None
    with pytest.raises(ValueError):
        nv.calculate(*args)


@pytest.mark.parametrize("path", [[.72], [.72] * 11 + [1.1], [.72] * 13])
def test_generic_forecast_repairs_cannot_supply_gross_profit_prices(monkeypatch, path):
    from app.forecast.model import ScenarioPath
    args = inputs(monkeypatch)
    compiled = ScenarioPath.from_llm({"gross_margin_path": path}, {})
    args[2]["base"]["forecast_adjustments"] = compiled.adjustments
    with pytest.raises(ValueError, match="12 explicit gross margins"):
        nv.calculate(*args)


def test_bind_marks_and_keep_cash_gate(monkeypatch):
    args = inputs(monkeypatch)
    m = nv.calculate(*args)
    route = pricing_route("NVDA", dict(profile="structural"))
    method = dict(assignment=route,selected=nv.PRIMARY,market_model=m,financial_end=str(PERIOD),
                  price_date=str(DAY),status="ready")
    value = dict(method=method,price_at=100.,horizon_months=12,price_target=130.,upside=.3,fair_value=95.)
    packet = dict(market_model=deepcopy(m))
    cases = {k:dict(multiple=r["primary"],multiple_pe=r["pe"],check_price=r["check"],w_dcf=0)
             for k,r in m["cases"].items()}
    audit = Audit()
    prices(audit,value,cases,packet)
    assert not audit.findings and audit.measures["market_cases"] == 3
    audit.measures.update(weighted_target=130.,fair_value=95.)
    method["reconciliation"] = audit.snapshot()
    assert entry_support(value) is False
    method["reconciliation"]["measures"]["fair_value"] = value["fair_value"] = 105.
    assert entry_support(value) is True
    method["disagreement"] = {"message":"check"}
    assert entry_support(value) is None
    cases["bear"]["check_price"] += 1
    with pytest.raises(ValueError):
        prices(audit,value,cases,packet)
    cases["bear"]["check_price"] -= 1
    packet["market_model"]["cases"]["bull"]["eps"] = 0
    with pytest.raises(ValueError):
        prices(audit,value,cases,packet)
