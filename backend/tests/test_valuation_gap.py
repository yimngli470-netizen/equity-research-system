from copy import deepcopy
from datetime import date, timedelta

import pytest

from app.valuation_model.bridge import explain_gap
from app.valuation_model.review import scenario_packet


def example():
    rows = []
    for i in range(10):
        end = date(2023, 1, 1) + timedelta(days=91*i)
        rows.append(dict(end=str(end), filed=str(end + timedelta(days=35)), date=str(end + timedelta(days=36)),
                         ratio=11+i, shares=100, denominator=100, close=11+i))
    anchor = dict(samples=rows, source="Own post-filing closes × reported shares / trailing GAAP net income",
                  multiple=15.5)
    method = dict(comparable_anchor=anchor, disagreement=dict(dcf=40, multiple=155),
                  price_date="2026-01-01", financial_end=rows[-1]["end"], explicit_reinvestment=True)
    scenarios = dict(base=dict(multiple_type="P/E", multiple_pe=15.5, multiple_eps=10, multiple_value=155,
        eps_at_horizon=20, blended=40, w_dcf=1, dcf={"price_at_horizon":40}, revenue_growth=.2, operating_margin=.3,
        valuation_inputs=dict(capex_margin=[.4,.2], operating_cash_margin=[.55,.6])))
    return method, scenarios


def test_median_and_cash_budgets_are_audited_without_changing_targets():
    m, s = example()
    before = deepcopy((m, s))
    packet = scenario_packet(m, s, 100, 2)
    x = packet["multiple_check"]
    assert (x["price_implied_pe"], x["excluding_recent_value"], x["recent_value"]) == (10, 135, 185)
    assert x["cash_after_capex_margins"] == pytest.approx([.15,.4])
    assert packet["cases"]["base"]["implied_forward_pe"] == 2
    assert before == (m, s)


def test_interim_cash_reconciles_the_horizon_price_including_partial_quarters():
    m, s = example()
    m.update(valuation_date="2025-01-01", target_date="2026-01-01")
    streams = [dict(start="2024-12-01", end="2025-06-01", per_share=3.),
               dict(start="2025-06-01", end="2026-02-01", per_share=9.)]
    cash = 3 * 151/182 * 1.1**(214/365.25) + 9 * 214/245 * 1.1**(-31/365.25)
    fair = (40+cash) / 1.1**(365/365.25)
    s["base"]["dcf"].update(discount_rate=.1, fair_value_per_share=round(fair,2), cash_flows=streams)
    check = scenario_packet(m,s,100,2)["multiple_check"]
    assert check["dcf_timing"]["interim_cash_at_horizon"] == round(cash, 2)
    assert check["dcf_timing"]["price_at_horizon"] == 40
    streams[1]["per_share"] += 1.
    assert "dcf_timing" not in explain_gap(m, s, 100)


def test_change_in_margin_is_a_separate_sensitivity():
    m, s = example()
    m["comparable_anchor"]["source"] = "Own post-filing closes at the historical mid-cycle margin"
    s["base"].update(cycle_income=200, valuation_inputs={"sustainable_net_margin":.3})
    x = explain_gap(m, s, 100)
    assert x["same_margin_value"] == 77.5 and x["historical_margin"] == .15
    assert x["price_implied_margin"] == pytest.approx(.3 * 100 / 155)
    m["financial_end"] = "2025-01-01"
    assert "historical_margin" not in explain_gap(m,s,100)


@pytest.mark.parametrize("field,bad", [("ratio",1),("date","2027-01-01"),("filed","2026-01-01"),
                                       ("shares",0),("denominator",float("nan"))])
def test_malformed_history_is_not_explained(field, bad):
    m, s = example()
    m["comparable_anchor"]["samples"][-1][field] = bad
    assert explain_gap(m, s, 100) is None


def test_avoid_attributing_a_different_multiple_or_an_unmatched_price():
    m, s = example()
    s["base"]["multiple_type"] = "P/S"
    assert explain_gap(m, s, 100) is None
    m,s = example()
    m["disagreement"]["multiple"] = 156
    assert explain_gap(m, s, 100) is None
