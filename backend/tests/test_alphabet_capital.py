"""Conditional dilution must be visible in every downstream share count."""
from datetime import date

import pytest

from app.decision.engine import entry_support
from app.forecast.model import _add_months
from app.valuation_model import alphabet_cash
from app.valuation_model.economics import ValuationPolicy
from app.valuation_model.equity import equity_dcf
from app.valuation_model.funding import funded_share_path
from app.valuation_model.stress import stress_cash


def path():
    # One opening deficit. Two subsequent operating surpluses fund the next trough.
    return [dict(revenue=200e9, operating_cash_margin=cfo, capex_margin=.30,
                 shares=10e9, net_income=40e9, eps=4.,
                 end_approx=str(_add_months(date(2026, 9, 30), 3*(i+1))))
            for i, cfo in enumerate([.05, .39, .38, .15] + [.41]*8)]


def test_new_capital_is_conditional_dilutive_and_cannot_be_double_counted():
    rows = path()
    settings = dict(conversion=.5, reference_price=200., stock_comp_ratio=.02, prefund=True)
    reserve = alphabet_cash.available_assets()
    price = alphabet_cash.conditional_price(rows, 200., reserve)
    assert price == 140.
    for args in ({}, {"issue_price": 140., "reserve_limit": 10e9}, {"issue_price": 280.}):
        with pytest.raises(ValueError):
            funded_share_path(rows, 10e9, **settings, **args)
    funded, _ = funded_share_path(rows, 10e9, **settings, issue_price=price)
    assert sum(q["new_capital"] for q in funded) == pytest.approx(50e9)
    assert funded[0]["shares"] == pytest.approx(10e9 + 50e9/140 + 4e9/200)
    assert funded[0]["eps"] == pytest.approx(40e9/funded[0]["shares"])
    assert funded[3]["set_aside"] == pytest.approx(-30e9)
    assert funded[3]["new_capital"] == pytest.approx(0.)
    assert "issue_shares" not in rows[0]
    at, due = date(2026, 12, 26), date(2027, 12, 26)
    policy = ValuationPolicy(8, .02, 0., "test")
    def dcf(qs, px):
        return equity_dcf(qs, .5, .10, policy, at, due, 10e9, reference_price=200.,
                          stock_comp_ratio=.02, issue_price=px)
    result = dcf(funded, price)
    first = result["cash_flows"][0]
    assert first["reported_fcf"] == pytest.approx(-50e9)
    assert first["value"] == pytest.approx(0., abs=.01) and first["repurchase_cash"] <= .01
    assert result["target_shares"] > 10e9 + 50e9/price
    stress = stress_cash(rows, .5, .10, policy, at, due, 10e9, 200., .02, None, 0.,
                         result, [], prefund=True, issue_price=price)
    results = {r["test"]: r["target"] for r in stress["tests"]}
    assert results["Issue at the quote"] > results["base"] > results["Issue at half the quote"]
    for update in (dict(shares=10e9), dict(new_capital=51e9), dict(issue_shares=1.), dict(reserve_change=1.)):
        with pytest.raises(ValueError):
            dcf([dict(funded[0], **update)] + funded[1:], price)
    with pytest.raises(ValueError):
        dcf(funded, None)
    with pytest.raises(ValueError):
        funded_share_path(funded, 10e9, **settings, issue_price=price)


def test_temporary_draw_does_not_imply_equity_but_an_unresolved_draw_does():
    reserve = alphabet_cash.available_assets()
    rows = path()
    rows[0]["operating_cash_margin"] = .27
    assert alphabet_cash.conditional_price(rows, 200., reserve) is None
    for q in rows[1:8]:
        q["operating_cash_margin"] = .30
    assert alphabet_cash.conditional_price(rows, 200., reserve) == 140.
    method = dict(status="ready", market_model=dict(external_equity=True),
                  reconciliation=dict(measures=dict(market_cases=3, fair_value=350., weighted_target=360.)))
    target = dict(price_at=300., price_target=360., upside=.2, fair_value=350., method=method)
    assert entry_support(target) is False
    method["market_model"]["external_equity"] = False
    assert entry_support(target) is True
