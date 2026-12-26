from copy import deepcopy
from datetime import date
from types import SimpleNamespace

import pytest

from app.forecast.model import _add_months
from app.valuation_model import ceg_cash as ceg, issuer_claims
from app.valuation_model.funding import funded_share_path
from app.valuation_model.notice import valuation_notice
from app.valuation_model.review import check_review


AT = date(2026, 12, 26)
DAY = date(2026, 12, 24)


@pytest.fixture
def inputs():
    latest = SimpleNamespace(ticker="CEG", source="edgar", source_url=ceg.SOURCE,
                             filed_date=date.fromisoformat(ceg.FILED), cash_and_equivalents=603e6,
                             period_end_date=date.fromisoformat(ceg.PERIOD))
    evidence = dict(policy=issuer_claims.POLICY, sha256=issuer_claims.DIGEST,
                    source=ceg.SOURCE, end=ceg.PERIOD, captured=str(AT))
    projections = [dict(revenue=8e9, net_income=750e6, shares=354e6,
                        end_approx=str(_add_months(latest.period_end_date, 3 * i)),
                        operating_cash_margin=.155 if i == 1 else .18, capex_margin=.16)
                   for i in range(1, 13)]
    quarters, _ = funded_share_path(projections, 354e6, conversion=.3, reference_price=280.,
                                    stock_comp_ratio=.0072, reserve_limit=60.3e6)
    reserve = dict(period=ceg.PERIOD, filed=ceg.FILED, cash=603e6, limit=60.3e6,
                   peak=max(q.get("reserve_drawn", 0) for q in quarters))
    return reserve, quarters, latest, DAY, AT, evidence


def test_liquidity_is_conditional_and_does_not_reprice(inputs):
    reserve, quarters, *_ = inputs
    original = deepcopy(quarters)
    warning = ceg.certify(*inputs)
    assert quarters == original
    assert reserve["limit"] == .10 * reserve["cash"] == 60.3e6
    assert reserve["cash"] + reserve["excluded_restricted"] == 1009e6
    assert reserve["peak"] == pytest.approx(40e6)
    assert reserve["after_10pct_haircut"] == pytest.approx(395.039e6)
    assert reserve["remaining_at_15pct"] == pytest.approx(62.039e6)
    assert reserve["gap_at_20pct"] == pytest.approx(230.961e6)
    assert reserve["if_cdhi_in_current"] - reserve["after_15pct_haircut"] == 269e6
    assert "20% haircut" in warning
    assert quarters[1]["reserve_change"] == -reserve["peak"]


def test_cash_authorization_is_bound_to_filing_and_close(inputs):
    for key, changed in [("ticker", "OTHER"), ("source_url", "elsewhere"), ("source", "unverified"),
                         ("filed_date", DAY), ("period_end_date", AT), ("cash_and_equivalents", 1009e6)]:
        args = deepcopy(inputs)
        setattr(args[2], key, changed)
        assert ceg.certify(*args) is None
    reserve, q, latest, _, _, evidence = inputs
    for day, at in [(date(2026, 11, 25), AT), (DAY, DAY), (date(2027, 2, 16), date(2027, 2, 17))]:
        assert ceg.certify(reserve, q, latest, day, at, evidence) is None
    assert ceg.certify(reserve, q, latest, DAY, AT, dict(evidence, sha256="other")) is None


def test_no_repeated_draw_or_delayed_restoration(inputs):
    for index, field, changed in [(0, "end_approx", "2027-01-31"), (1, "reserve_change", 0),
                                  (1, "operating_cash_margin", .16), (4, "reserve_drawn", 1.)]:
        args = deepcopy(inputs)
        args[1][index][field] = changed
        assert ceg.certify(*args) is None
    with pytest.raises(ValueError):
        ceg._receipt(dict(end="2026-12-30", capex=200e6, operating=130e6),
                     dict(end="2027-03-30", capex=100e6, operating=200e6), AT, 70e6)


def test_receipt_matches_packet_and_still_requires_judge(inputs):
    reserve, quarters, _, _, _, evidence = inputs
    assert ceg.certify(*inputs)
    cases = dict(bear=dict(target=100., reserve_restoration=ceg.restoration(quarters, str(AT))),
                 base=dict(target=120.), bull=dict(target=150.))
    firsts = dict(bear=ceg._quarter(quarters[0]), base=ceg._quarter(quarters[1]), bull=ceg._quarter(quarters[1]))
    packet = dict(reserve_tests={"bear": reserve}, price_date=str(DAY), explicit_reinvestment=True,
                  cases=cases, cash_plan={"first_quarters": firsts}, assignment={"profile": "reinvestment"},
                  compensation_evidence=evidence)
    method = dict(scenario_packet=packet, status="review_required", reserve_tests=packet["reserve_tests"])
    assert ceg.reviewed_liquidity(packet)
    assert check_review({}, packet) == "Scenario review missing."
    assert valuation_notice(method)["title"] == "Target withheld"
    for key in ("cash", "excluded_restricted", "closing_source", "peak", "limit", "min_realization"):
        changed = deepcopy(packet)
        changed["reserve_tests"]["bear"][key] = 0
        assert not ceg.reviewed_liquidity(changed)
    assert not ceg.reviewed_liquidity(dict(packet, financing={"line": 1}))
    assert not ceg.reviewed_liquidity(dict(packet, assignment={"profile": "bank"}))
    packet["cases"]["bear"]["reserve_restoration"]["operating"] += 1000
    assert "Verify liquidity" in check_review({}, packet)
    assert valuation_notice(method)["title"] == "Liquidity check needed"
