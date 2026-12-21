from datetime import date
from types import SimpleNamespace

import pytest

from app.forecast.model import _add_months
from app.reconciliation.audit import Audit
from app.reconciliation.nvidia import check
from app.valuation_model import nvidia
from app.valuation_model.market import pricing_route
from app.valuation_model.routes import forecast_directions


START = date(2026, 10, 25)
DUE = _add_months(START, 12)
ROUTE = dict(profile="structural", primary="Multi-stage growth DCF",
             check="Comparable forward P/E", driver="Check competitive erosion.")


def scenarios():
    result = {}
    for k, scale in (("base", 1.5), ("bear", .75), ("bull", 2)):
        qs = [dict(end_approx=str(_add_months(START, 3*i)), operating_income=100 if i <= 4 else 100*scale,
                   shares=10 if i <= 4 else 12, net_income=9999) for i in range(1, 13)]
        result[k] = dict(funded_quarters=qs, dcf=dict(price_at_horizon=95, fcf_conversion=.9),
                         w_dcf=1, blended=95)
    return result


def test_own_forward_basis_preserves_dcf_and_shares_one_multiple():
    cases, m = scenarios(), {}
    nvidia.apply_check(m, cases, 100, START, DUE)
    assert [cases[k]["multiple_value"] for k in ("bear", "base", "bull")] == [62.5, 125., 166.67]
    assert m["operating_check"]["first_eps"] == pytest.approx(33.2)
    assert all(c["blended"] == 95 and c["w_dcf"] == 1 for c in cases.values())
    assert len({c["multiple_pe"] for c in cases.values()}) == 1
    cases["bear"]["funded_quarters"][4]["shares"] = 0
    with pytest.raises(ValueError):
        nvidia.apply_check({}, cases, 100, START, DUE)
    with pytest.raises(ValueError):
        nvidia.apply_check({}, scenarios(), 100, START, _add_months(START, 6))


def test_no_evidence_leakage_or_persistent_one_quarter_guide():
    for ticker in ["AMD", "AVGO"]:
        assert pricing_route(ticker, ROUTE) == ROUTE
        assert "NVIDIA" not in forecast_directions(ticker, ROUTE, START, date(2026, 12, 20))
    from app.valuation_model import nvidia_market
    assert pricing_route("NVDA", ROUTE)["check"] == nvidia_market.CHECK
    assert "75%" in forecast_directions("NVDA", ROUTE, START, date(2026, 12, 20))
    assert not nvidia.guidance(START, date(2026, 12, 8))
    assert not nvidia.guidance(DUE, date(2026, 12, 20))
    assert not nvidia.guidance(START, date(2027, 3, 1))


def test_excludes_equity_gains_and_checks_funded_values():
    rows = [SimpleNamespace(period_end_date=_add_months(START, -3*i), filed_date=date(2026, 12, 9),
                            free_cash_flow=74.7, net_income=999, operating_income=100, source="edgar")
            for i in range(8)]
    at = date(2026, 12, 20)
    ratio, meta = nvidia.conversion(rows, at)
    assert ratio == pytest.approx(.9)
    with pytest.raises(ValueError):
        nvidia.conversion(rows, START)
    with pytest.raises(ValueError):
        nvidia.conversion(rows[:-1], at)
    cases = scenarios()
    m = dict(assignment=dict(ROUTE, check=nvidia.CHECK, check_policy=nvidia.VERSION),
             selected=ROUTE["primary"], cash_conversion=meta)
    nvidia.apply_check(m, cases, 100, START, DUE)
    m["scenario_packet"] = dict(operating_check=m["operating_check"])
    audit = Audit()
    value = dict(scenarios=cases, method=m, price_at=100)
    check(audit, [vars(r) for r in rows], value, START)
    assert not audit.findings
    cases["base"]["funded_quarters"][5]["shares"] = 20
    check(audit, [vars(r) for r in rows], value, START)
    assert any(x["level"] == "block" for x in audit.findings)
