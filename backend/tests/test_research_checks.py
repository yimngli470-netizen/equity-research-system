import json
from datetime import date

import pytest

from app.valuation_model.research_checks import CHECK, read_check


def example(kind, **inputs):
    return dict(ticker="XYZ", period="2025-12-31", observed="2026-02-19",
                price_day="2026-02-18", close=200., kind=kind,
                sources=["https://www.sec.gov/Archives/edgar/data/123/000000012326000001/report.htm"],
                **inputs)


def calc(d):
    return CHECK.validate_json(json.dumps(d)).calculate()["metrics"]


def test_bank_reverse_residual_income_uses_common_book():
    x = example("bank", total_equity=1100, preferred=100, common_equity=1000,
                common_shares=10, reported_book=100, quarterly_roe_annualized=.19, growth=.03)
    values = calc(x)
    assert values["price_book"] == 2
    for k, roe in zip((.09,.10,.11), values["required_roe"]):
        assert 100 + (roe-k)*100/(k-.03) == pytest.approx(200.)
    for bad in ({"preferred": 0}, {"reported_book": 105.}, {"growth": .09}):
        with pytest.raises(ValueError):
            calc(x | bad)


def test_property_normalizes_gains_and_reinstates_cost_once():
    x = example("property", affo=120, dispositions_net_of_tax=10, compensation_addback=10,
                common_shares_and_units=10)
    v = calc(x)
    assert v["cash_per_unit"] == 10
    for k,g in zip((.08,.09,.10), v["required_growth"]):
        assert 10*(1+g)/(k-g) == pytest.approx(200.)
    with pytest.raises(ValueError):
        calc(x | {"affo": 20})


def test_regulated_value_uses_equity_after_growth_and_leaves_a_residual():
    x = example("utility", regulated_eps=1.8, other_eps=.2, adjusted_eps=2.,
                allowed_roe=.09, regulatory_growth=.07)
    # If allowed ROE = discount rate, value is the inferred equity base
    # even if all income is reinvested, or new funding is required.
    for g in (.05,.09,.12):
        v = calc(x | {"regulatory_growth":g})
        assert v["regulated_value"] == pytest.approx(20)
        assert v["residual"] == pytest.approx(180)
    with pytest.raises(ValueError):
        calc(x | {"other_eps":.7})


def test_financing_is_an_upper_bound_and_does_not_wipe_out_operating_draw():
    x = example("liquidity", forecast_day="2026-02-17", cash_budget=2, securities=5,
                net_proceeds=3, proceeds_cost=1, cashflows=[-7.,1.,-4.,2.]*3)
    v = calc(x)
    assert v == dict(peak=26, ending_draw=24, funding_gaps=[17,18,22])
    with pytest.raises(ValueError):
        calc(x | {"cashflows":[1.]*11})


def test_treasury_inventory_is_not_an_expense_proxy():
    x = example("treasury", issued_start=100, issued_end=100, treasury_start=10,
                treasury_end=13, purchases=5)
    assert calc(x) == dict(net_treasury=3, releases=2)
    with pytest.raises(ValueError):
        calc(x | {"issued_end":110})


def test_local_examples_are_optional_dated_and_cannot_issue_a_rating(tmp_path):
    today = date(2026,2,20)
    path = tmp_path/"XYZ.check.json"
    assert read_check("XYZ", today, tmp_path) is None
    x = example("treasury", issued_start=100, issued_end=100, treasury_start=10,
                treasury_end=13, purchases=5)
    path.write_text(json.dumps(x))
    out = read_check("XYZ", today, tmp_path)
    assert out["role"] == "sensitivity_only"
    assert not {"price_target","rating","probabilities","entry"} & out.keys()
    assert read_check("XYZ",date(2026,2,18),tmp_path) is None
    assert read_check("../XYZ",today,tmp_path) is None
    for bad in ({"ticker":"ZYX"}, {"sources":["https://example.org"]}, {"rating":"buy"},
                {"price_day":"2026-02-10"}, {"close":float("nan")}):
        path.write_text(json.dumps(x | bad))
        assert read_check("XYZ",today,tmp_path) is None
