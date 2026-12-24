"""No private assessments, credentials, database connection or live requests."""
from copy import deepcopy
from datetime import date
from decimal import Decimal as D, ROUND_DOWN, localcontext
from pathlib import Path

import pytest

from app.valuation_model.pilot import now_comparison as review, receipts, study, value
from app.valuation_model.pilot.issuers.now_facts import M
from app.valuation_model.pilot.issuers.now_independent import evidence, policy, project
from app.valuation_model.pilot.now_fundamental import calculate, run_case
from tests.test_pilot_now_analysts import reports  # noqa: F401 (shared synthetic fixture)
from tests.test_valuation_pilot_now import DAY, forecast


def test_evidence_and_quarterly_waterfalls():
    result = calculate()
    assert result["history"]["trailing_proxy"] == 2427*M
    assert result["common"]["rate_inputs"]["treasury"] == D(".0502")
    for c in result["cases"].values():
        qs = c["quarters"]
        assert len(qs) == 13
        assert qs[0]["end"] == "2026-12-31" and qs[-1]["end"] == "2029-12-31"
        assert c["guidance"]["subscription"] == 15786*M
        assert c["guidance"]["guided_crpo"] == D("15227.25")*M
        assert qs[0]["contract"]["subscription"] == 4250*M
        assert qs[0]["operating_income"] == qs[0]["revenue"]*D(".12")
        assert qs[0]["capex"]+346*M == c["guidance"]["sales"]*D(".03")
        assert qs[-1]["funding"]["closing_debt"] == 4750*M
        for i, q in enumerate(qs):
            assert q["funding"]["status"] == "ready"
            assert q["ledger"]["residual"] == 0
            assert q["proxy"] + q["ledger"]["after_tax_interest"] == q["pre_deal"]
            assert q["fcff"] == q["pre_deal"] - q["purchases"]
            if not i:
                continue
            x = q["contract"]
            assert x["opening"]-x["lost"] == x["retained"]
            assert x["subscription"] == sum(x[k] for k in ("retained", "core", "ai", "new", "acquired"))
            assert x["subscription"]+x["services"] == q["revenue"]
            assert q["operating_income"] == (q["normalized_gross"]-q["normalized_opex"]
                                              -q["stock"]-q["amortization"]-q["integration"])
            assert not x["acquired"] if i == 1 else x["acquired"] > 0
        assert c["years"][-1]["revenue"] == sum(q["revenue"] for q in qs[-4:])
        assert c["annual"][-1]["year"] == 2036
        for date, v in zip(("2026-12-21", "2027-12-21", "2029-12-21"), c["values"].values(), strict=True):
            assert v["as_of"] == date
            assert all(f["date"] > date for f in v["flows"])
            assert v["debt"] == 0 and v["pv_dated"] < 0
            assert abs(v["equity"] - v["operating_pv"] - v["net_claims"]) < D(".01")
            assert abs(v["equity"] - v["surplus"] - v["pv_terminal"]
                       - sum(x["cash"]*x["discount"] for x in v["flows"])) < D(".01")
        tail = c["terminal"]
        assert abs(tail["value"]*(tail["rate"]-tail["growth"])-tail["cash"]) < D(".01")
        assert abs(tail["next_nopat"] - tail["cash"] - tail["investment"]) < D(".01")


def test_deal_revenue_and_guidance_are_not_plugs():
    history = evidence()
    base = run_case(history, "base")
    q = base["quarters"]
    shift = base["guidance"]["cfo_gap"]
    assert shift > 300*M
    fast = run_case(history, "base", accelerate=shift)
    assert fast["guidance"]["cfo_gap"] == 0
    assert q[1]["funding"]["closing_cash"] == fast["quarters"][1]["funding"]["closing_cash"]
    assert q[4]["receivables"] == fast["quarters"][4]["receivables"]
    assert q[-1]["fcff"] == fast["quarters"][-1]["fcff"]
    path = policy("base")
    path["purchases"] = [D(0)]*3
    none = project(history, path)
    assert all(x["new_amortization"] == x["purchases"] == 0 for x in none)
    assert all(x["contract"]["acquired"] == 0 for x in none[1:])
    assert none[1]["revenue"] == q[1]["revenue"] and none[2]["revenue"] < q[2]["revenue"]


def test_price_sensitivity_and_independent_inputs_are_repeatable():
    first = calculate()
    cases = first["cases"]
    base = cases["base"]["values"]["today"]["per_share"]
    assert round(base, 2) == D("57.86")
    assert cases["bear"]["values"]["today"]["per_share"] < base < cases["bull"]["values"]["today"]["per_share"]
    assert first["grid"][1]["today"] > base == first["grid"][4]["today"] > first["grid"][7]["today"]
    assert first["stresses"]["No incremental AI expansion"]["today"] < base
    assert first["stresses"]["Stock pay +1 point"]["today"] < base
    first["history"]["guide"]["operating"] = D(".19")
    first["history"]["q3_millions"]["services"] = 0
    first["common"]["rate_inputs"]["treasury"] = D(".09")
    again = calculate()
    assert again["history"]["q3_millions"]["services"] == 118
    assert again["common"]["rate_inputs"]["treasury"] == D(".0502")
    assert again["cases"] == cases


def test_reject_invalid_inputs_and_funding():
    history = evidence()
    thin = policy("bear")
    thin["capex"] = [D(".10")]*3
    assert run_case(history, "bear", path=thin)["values"]["month_36"]["equity"] > 0
    with pytest.raises(ValueError, match="maturity"):
        run_case(history, "base", growth=D(".11"))
    with pytest.raises(ValueError, match="range"):
        project(history, policy("base") | {"renewal": [D("1.1")]*3})
    with pytest.raises(ValueError, match="three fiscal"):
        project(history, policy("base") | {"purchases": [D(0)]})
    history["trailing"]["liquid"] = 2200*M
    with pytest.raises(ValueError, match="funding"):
        project(history, policy("base"))


def _baseline(reports):
    f = forecast() | dict(id=112, content_sha256=review._FORECAST)
    house = dict(report_id="test", body=dict(forecast_id=112, targets=[{"date": "2027-12-21"}]),
                 valuation=dict(as_of="2026-12-21", horizon_months=12, price_target=52, fair_value=44,
                                probabilities={}, scenarios=dict(base=dict(dcf_today=42, dcf=45)),
                                method=dict(status="ready", market_model=dict(forecast=review._FORECAST))))
    quote = dict(date="2026-12-21", ticker="NOW", currency="USD", close=40)
    return dict(mode="reconstructed", as_of="2026-12-21",
                issuers=dict(NOW=dict(ticker="NOW", reports=reports, quote=quote, forecast=f, house=house)))


def test_standalone_then_comparison_and_report_replay(reports, tmp_path):
    solo, first, missing = review.run(tmp_path, report=True)
    assert missing is None and "comparison" not in solo
    receipt = receipts.read(tmp_path, solo["independent"], kind="now-independent")
    assert not set(receipt).intersection({"forecast_id", "baseline_id", "quote", "reports"})
    baseline = _baseline(reports)
    key = receipts.seal(tmp_path, "baseline", baseline)
    ids, result, c = review.run(tmp_path, key, report=True)
    assert result == first and ids["independent"] == solo["independent"]
    assert ids == review.run(tmp_path, key, report=True)[0]
    report = Path(ids["review"]).read_text()
    assert "Astra" in report and "Opus" in report and "FY2029" in report
    assert receipts.read(tmp_path, ids["comparison"])["independent_id"] == solo["independent"]
    for author in ("opus", "astra"):
        g = c["gaps"][author]
        assert g["steps"][-1]["price"] == c["reports"][author]["month_36"]["published"]
        assert abs(g["weighted_gap"]-sum(r["change"] for r in g["steps"])) < D(".00001")
    before = deepcopy(result)
    n = baseline["issuers"]["NOW"]
    n["quote"]["close"] = 45
    assert review.compare(result, baseline)["gaps"]["opus"]["required_driver"] > c["gaps"]["opus"]["required_driver"]
    assert result == before
    n["forecast"]["id"] = 113
    with pytest.raises(ValueError, match="frozen House"):
        review.compare(result, baseline)
    n["reports"]["astra"]["body"]["report_markdown"] += "changed"
    with pytest.raises(ValueError, match="changed"):
        review.run(tmp_path, receipts.seal(tmp_path, "baseline", baseline))
    assert receipts.read(tmp_path, solo["independent"]) == receipt


def test_discount_cache_cannot_change_receipts_by_execution_order(tmp_path):
    value._discount.cache_clear()
    independent = study.json_safe(calculate())
    after_independent = study.json_safe(study.calculate(forecast(), DAY))
    value._discount.cache_clear()
    first = study.json_safe(study.calculate(forecast(), DAY))
    after_replay = study.json_safe(calculate())
    assert after_independent == first
    assert independent == after_replay
    assert receipts.seal(tmp_path, "now-independent", independent) == receipts.seal(
        tmp_path, "now-independent", after_replay)


def test_discount_factor_has_fixed_precision_and_rounding():
    args = (DAY, date(2026, 12, 31), D(".11"))
    value._discount.cache_clear()
    with localcontext(prec=12, rounding=ROUND_DOWN):
        factor = value._discount(*args)
    assert factor == D("0.997144905056018280030959054897525251")
    value._discount.cache_clear()
    assert value._discount(*args) == factor
