"""The display test must reconstruct prices from a single dated case."""
from copy import deepcopy
from datetime import date
from types import SimpleNamespace

import pytest

from app.valuation_model.price_sensitivity import pricing_test


def receipt():
    quarters = [{"end_approx": f"{y}-{s}", "eps": e}
                for y, e in ((2026, 1.), (2027, 2.))
                for s in ("03-31", "06-30", "09-30", "12-31")]
    peers = [dict(ticker=t, price=40, eps=e, pe=40/e, weight=.5, revenue_growth=.05,
                  operating_margin=.2, price_date="2025-12-30") for t, e in (("A", 3), ("B", 1))]
    anchor = dict(aggregation="earnings_yield_v1", earnings_start="2025-12-31",
                  earnings_end="2026-12-31", constituents=peers, pe=20)
    method = dict(status="ready", price_date="2025-12-30", valuation_date="2025-12-31",
                  target_date="2026-12-31", earnings_start="2026-12-31",
                  earnings_end="2027-12-31", earnings_basis="GAAP", comparable_anchor=anchor)
    cases = {k: dict(w_dcf=1, blended=v, dcf=dict(price_at_horizon=v))
             for k, v in zip(("bear", "base", "bull"), (40., 80., 120.))}
    cases["base"].update(funded_quarters=quarters, eps_at_horizon=8., multiple_type="P/E",
                         multiple_eps=8., multiple_pe=20., multiple_adjustment=1., multiple_value=160.)
    return SimpleNamespace(ticker="X", as_of=date(2025, 12, 31), method=method, price_at=100.,
                           horizon_months=12, price_target=84., scenarios=cases,
                           probabilities={"bear": .2, "base": .5, "bull": .3})


def test_same_case_separates_intrinsic_value_from_market_pricing():
    p = receipt()
    original = deepcopy(p)
    v = pricing_test(p)
    assert p == original
    assert (v["first_eps"], v["next_eps"], v["same_pe_price"]) == (4, 8, 200)
    assert (v["current_pe"], v["flat_price_pe"], v["base_dcf_pe"]) == (25, 12.5, 10)
    assert v["peer"] == dict(count=2, largest="A", yield_share=pytest.approx(.75))
    assert v["role"] == "sensitivity_only"


@pytest.mark.parametrize("field,wrong", [("pe", 22), ("earnings_end", "2025-12-31"),
                                         ("constituents", []), ("constituents", [None, None])])
def test_unverified_peer_signal_is_omitted(field, wrong):
    p = receipt()
    p.method["comparable_anchor"][field] = wrong
    assert pricing_test(p)["peer"] is None


@pytest.mark.parametrize("field,wrong", [("status", "refresh_required"), ("status", "review_required"),
    ("earnings_basis", "normalized"), ("price_date", "2026-01-02"), ("earnings_start", "2026-11-30"),
    ("reconciliation", {"findings": [{"level": "block"}]})])
def test_invalid_method_has_no_price_test(field, wrong):
    p = receipt()
    p.method[field] = wrong
    assert pricing_test(p) is None


def test_malformed_cases_do_not_create_a_second_target():
    for patch in [dict(w_dcf=0), dict(funded_quarters=[]), dict(eps_at_horizon=5),
                  dict(blended=77), dict(dcf={}), dict(w_dcf=True)]:
        p = receipt()
        p.scenarios["base"].update(patch)
        assert pricing_test(p) is None
    p = receipt()
    p.price_target = 77
    assert pricing_test(p) is None
    p = receipt()
    p.scenarios["base"]["funded_quarters"][0]["eps"] = float("nan")
    assert pricing_test(p) is None
