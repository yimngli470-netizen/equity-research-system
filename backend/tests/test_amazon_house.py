"""The House target prices market scenarios. Cash still constrains entry."""
import copy
import csv
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.decision.engine import investment_view
from app.reconciliation.audit import Audit
from app.reconciliation.valuation import pricing
from app.valuation_model import amazon_house as house
from app.valuation_model.review import check_review, scenario_packet
from app.valuation_model.target import scenario_summary

AT, DAY, PERIOD = date(2026, 12, 20), date(2026, 12, 18), date(2026, 9, 30)


def inputs():
    with Path(house.__file__).with_name("amazon_filings.csv").open() as src:
        closes = [(date.fromisoformat(r["filed"]) + timedelta(days=1), 25 * 1.06**i * (1 + (i%7 - 3)*.10))
                  for i, r in enumerate(csv.DictReader(src))]
    closes.append((DAY, 264.38))
    qs = [dict(revenue=230e9, operating_income=32e9, end_approx=str(i)) for i in range(12)]
    f = SimpleNamespace(as_of=AT-timedelta(days=1), content_sha256="digest",
                        projections={n: dict(quarters=qs) for n in house.MIX})
    cash = [dict(value=0, shares=11e9, reported_fcf=-5e9, repurchase_cash=0,
                 start=str(PERIOD), end=str(i)) for i in range(12)]
    bridge = [dict(note_coupon=0, interest=0, day=str(i)) for i in range(12)]
    terms = dict(forecast="digest", period=str(PERIOD), terms=dict(face=13e9),
                 net_proceeds=12.96e9, proceeds_cost=1.385e9)
    dcf = dict(cash_flows=cash, financing=dict(inputs=terms, explicit=dict(gap=0, quarters=bridge)),
               price_at_horizon=95., fair_value_per_share=85.)
    cases = {n: dict(dcf=dcf, eps_at_horizon=10., operating_margin=.14, revenue_growth=.15, w_dcf=0.)
             for n in house.MIX}
    return closes, f, cases


def compute(closes, f, cases):
    return house.calculate(closes, f, cases, 264.38, DAY, AT, PERIOD)


def test_repricing_calibration_is_dated_and_forecast_linked():
    closes, f, cases = inputs()
    result = compute(closes, f, cases)
    assert result == compute(closes+[(AT, 1e6)], f, cases)
    assert len(result["anchors"]) == 8
    for k in ("sales", "earnings"):
        factors = result[k]["factors"]
        assert 0 < factors["bear"] < factors["base"] == 1 < factors["bull"]
    base = result["cases"]["base"]
    assert base["net_debt"] == pytest.approx(66106 + 20_000 + 1425)
    assert base["required_margins"]["12"] > base["required_margins"]["8"]
    with pytest.raises(ValueError, match="eight consecutive"):
        compute(closes[:-4]+closes[-2:], f, cases)
    with pytest.raises(ValueError, match="segment"):
        house.calculate(closes, f, cases, 264.38, DAY, AT, date(2026,12,31))
    f.content_sha256 = "changed"
    with pytest.raises(ValueError, match="Unmatched"):
        compute(closes, f, cases)


def test_scoped_to_amazon_price_only():
    original = dict(profile="reinvestment", primary="Reinvestment DCF", check="Own trailing P/E")
    assert house.pricing_route("GOOGL", original) == original
    assert house.pricing_route("AMZN", original)["primary"] == "Segment sales"
    assert original["primary"] == "Reinvestment DCF"
    assert house.pricing_route("AMZN", None) is None


def market_target():
    closes, f, cases = inputs()
    model = compute(closes, f, cases)
    method = dict(assignment=house.pricing_route("AMZN", dict(profile="reinvestment")),
                  status="ready", financial_end=str(PERIOD), price_date=str(DAY),
                  target_date="2027-12-20", selected=house.PRIMARY)
    house.apply_prices(method, cases, model)
    for c in cases.values():
        c["blended"] = c["multiple_value"]
    from app.assessments.differences import disagreement
    base = model["cases"]["base"]
    if disagreement(base["primary"], base["check"], 264.38):
        method["disagreement"] = {"reference":base["primary"], "challenger":base["check"]}
    packet = scenario_packet(method, cases, 264.38, 1)
    method["scenario_packet"] = packet
    probabilities = dict(bear=.30, base=.55, bull=.15)
    judge = dict(leaning="neutral", scenario_probabilities=probabilities, reviewed_scenarios=copy.deepcopy(packet),
                 scenario_review=dict(status="accepted", reconciliation="conditional on mix", cases={
                     n: dict(target=c["target"], implied_forward_pe=c["implied_forward_pe"], reason="mix")
                     for n,c in packet["cases"].items()}))
    pt = sum(probabilities[n]*c["blended"] for n,c in cases.items())
    return dict(method=method, scenarios=scenario_summary(cases), price_target=round(pt,2),
                price_at=264.38, fair_value=85., upside=round(pt/264.38-1,4),
                horizon_months=12, as_of=str(AT), probabilities=probabilities), judge


def test_weight_only_primary_and_preserve_judge_veto():
    value, judge = market_target()
    a = Audit()
    pricing(a, value, judge)
    assert not a.findings, a.findings
    assert a.measures["market_cases"] == 3
    assert a.measures["weighted_target"] == value["price_target"]
    for c in value["scenarios"].values():
        assert c["blended"] == c["multiple"] and c["multiple_pe"] is None
    judge["scenario_review"]["status"] = "challenged"
    assert check_review(judge, value["method"]["scenario_packet"]).startswith("Judge challenged")
    a = Audit()
    pricing(a, value, judge)
    assert any(x["level"] == "block" for x in a.findings)


@pytest.mark.parametrize("key", ["shares", "net_debt", "primary", "check", "required_margins"])
def test_block_tampered_market_bridge_even_if_review_copied(key):
    value, judge = market_target()
    row = value["method"]["market_model"]["cases"]["base"]
    if key == "required_margins":
        row[key]["12"] += .01
    else:
        row[key] *= 1.2
    judge["reviewed_scenarios"] = copy.deepcopy(value["method"]["scenario_packet"])
    a = Audit()
    pricing(a, value, judge)
    assert any(x["level"] == "block" for x in a.findings)


def test_cash_sensitivity_limits_entry_without_producing_a_sell():
    target = dict(price_at=100., price_target=120., upside=.2, fair_value=60.,
                  method=dict(status="ready", market_model={"version":house.MODEL},
                              reconciliation=dict(measures=dict(weighted_target=120., market_cases=3, fair_value=60.))))
    judge = dict(leaning="bull", conviction=.8, investment_action=dict(entry="eligible"))
    signal, _, reason = investment_view("BUY", [], judge, "moderate", target)
    assert signal == "HOLD" and "cash after reinvestment" in reason
    target["fair_value"] = target["method"]["reconciliation"]["measures"]["fair_value"] = 110.
    assert investment_view("BUY", [], judge, "moderate", target)[0] == "BUY"
    target["method"]["disagreement"] = dict(reference=120.)
    assert "disagree" in investment_view("BUY", [], judge, "moderate", target)[2]
