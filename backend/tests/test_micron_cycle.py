from datetime import date, timedelta
import json
from types import SimpleNamespace

import pytest

from app.forecast.model import _add_months
from app.models.document import Document
from app.models.financial import Financial
from app.models.price import DailyPrice
from app.reconciliation.audit import Audit
from app.reconciliation.valuation import cash_flows, pricing
from app.valuation_model import routes
from app.valuation_model.micron_cycle import MODEL, LEGACY_MODEL, earning_power, matched_history, assign_role
from app.valuation_model.target import compute_price_target, scenario_summary
from tests.test_valuation_model import seed_model


def history(cutoff):
    end = _add_months(cutoff, -1)
    rows = [SimpleNamespace(period_end_date=_add_months(end, -3*i), net_income=240e6, revenue=1e9,
                            shares_outstanding=100e6, filed_date=_add_months(end, -3*i)+timedelta(days=15))
            for i in range(40)]
    closes = {r.filed_date + timedelta(days=1): 96. for r in rows}
    return rows, closes


def test_mature_windows_only_keep_loss_quarters_and_exclude_current_price():
    day = date(2026, 12, 24)
    rows, closes = history(day)
    h = matched_history(rows, closes, day)
    assert h["multiple"] == pytest.approx(10.)
    assert h["samples"][-1]["end"] == str(rows[8].period_end_date)
    rows[0].net_income *= -1
    closes[day] = 1e9
    changed = matched_history(rows, closes, day)
    assert changed["samples"][-1]["annual_eps"] == pytest.approx(8.)
    assert changed["samples"][-1]["ratio"] == pytest.approx(12.)
    rows[0].filed_date = day + timedelta(days=1)
    assert matched_history(rows, closes, day)["samples"] == h["samples"][:-1]
    assert matched_history(rows[4:], closes, day)["multiple"] is None  # stale
    assert matched_history(rows[:19], closes, day)["multiple"] is None  # short
    assert matched_history(rows, {day: 10.}, day)["multiple"] is None
    rows[8].shares_outstanding *= 2
    assert all(r["end"] < str(rows[16].period_end_date) for r in matched_history(rows, closes, day)["samples"])


def test_matched_eps_uses_funded_net_income_and_each_share_count_once():
    rows = [dict(revenue=100., shares=10., net_income=20.) for _ in range(12)]
    rows[-1].update(shares=20., net_income=-10.)
    assert earning_power(rows)["eps"] == pytest.approx((11*2 - .5) / 3)
    rows[-1]["revenue"] = 50.
    power = earning_power(rows)
    assert power["eps"] == pytest.approx((11*2 - .5) / 3)
    assert power["annual_net_margins"] == pytest.approx([.2, .2, 50 / 350])
    assert power["aggregate_net_margin"] == pytest.approx(210 / 1150)
    with pytest.raises(ValueError):
        earning_power(rows[1:])
    rows[0]["net_income"] = None
    with pytest.raises(ValueError):
        earning_power(rows)


def test_one_outside_margin_quarantines_all_prices_and_keeps_both_sensitivities():
    cutoff = date(2026,12,24)
    rows, closes = history(cutoff)
    for row in rows[8:12]:
        closes[row.filed_date + timedelta(days=1)] *= 2
    anchor = matched_history(rows, closes, cutoff)
    method = {"warnings": []}
    cases = {name: dict(cycle_earnings={"eps": 10, "aggregate_net_margin": margin}, multiple_value=100.)
             for name, margin in [("bear", .24), ("base", .24), ("bull", .70)]}
    assign_role(method, cases, anchor)
    info = method["cycle_diagnostic"]
    assert not info["eligible"] and info["cases"]["base"]["in_range"]
    assert info["cases"]["base"]["sensitivities"] == pytest.approx(
        dict(full=100., recent_four=200., excluding_recent_four=100.))
    assert all(case["multiple_value"] is None for case in cases.values())
    assert "diagnostic only" in method["warnings"][0]


@pytest.mark.parametrize("outside", [False, True])
async def test_mu_pricing_judge_and_financial_reconciliation(db, monkeypatch, tmp_path, pinned_treasury, outside):
    config = tmp_path / "routes.json"
    config.write_text(json.dumps({"MU": {"profile": "cycle", "driver": "Supply and demand"}}))
    monkeypatch.setattr(routes, "CONFIG", config)
    assert "price/sales" not in routes.directions(routes.route_for("MU"))
    at = date.today()
    f = await seed_model(db, "MU", at, margin=.7 if outside else .3, archetype="cyclical-commodity")
    db.add(Document(ticker="MU", doc_type="earnings_release", date=at-timedelta(days=1),
                    source_url="https://www.sec.gov/Archives/edgar/data/723125/test",
                    title="Synthetic earnings release", content="declared a quarterly dividend of $0.15 per share"))
    f.assumptions = {"scenarios": {
        name: {"valuation_inputs": dict(sustainable_net_margin=margin, maturity_year=8, basis="Memory supply")}
        for name, margin in (("bear", .1), ("base", .2), ("bull", .3))}}
    rows, closes = history(at)
    for i, row in enumerate(rows[8:], 8):
        db.add(Financial(ticker="MU", period=f"Q{4-i%4} FY{at.year-i//4}", period_end_date=row.period_end_date,
                         filed_date=row.filed_date, revenue=1.1e9 if i < 25 else .9e9, operating_income=300e6, net_income=row.net_income,
                         eps=2.4, free_cash_flow=240e6, shares_outstanding=row.shares_outstanding,
                         total_debt=1e9, cash_and_equivalents=1e9, stock_based_comp=0))
    for day, close in closes.items():
        db.add(DailyPrice(ticker="MU", date=day, open=close, high=close, low=close, close=close,
                          adj_close=close, volume=1000))
    await db.commit()
    pt = await compute_price_target(db, "MU", None, persist=False)
    m = pt.method
    assert m["status"] == "ready", m["issues"]
    assert m["assignment"]["cycle_model"] == MODEL
    assert m["selected"] == ("Cycle DCF plus retained cash" if outside else m["assignment"]["primary"])
    case = pt.scenarios["base"]
    packet = m["scenario_packet"]
    assert case["cycle_earnings"] == packet["cases"]["base"]["cycle_earnings"]
    assert case["normalized_pe"] is None
    assert packet["cycle_diagnostic"]["eligible"] is (not outside)
    if outside:
        assert "disagreement" not in m and case["w_dcf"] == 1 and case["multiple_pe"] is None
        assert all(c["multiple_value"] is None for c in pt.scenarios.values())
        for name, c in pt.scenarios.items():
            shown = packet["cases"][name]
            assert shown["dcf_target"] == c["dcf"]["price_at_horizon"]
            assert shown["retention"]["assumed_annual_dividend"] == .60
            assert shown["target"] == c["retention"]["price"] == c["blended"]
            assert shown["target"] > shown["dcf_target"]
    else:
        assert case["w_dcf"] == 0 and case["multiple_pe"] == pytest.approx(10.)
        assert case["blended"] == round(case["cycle_earnings"]["eps"] * case["multiple_pe"], 2)
    audit = Audit()
    cash_flows(audit, pt.scenarios, at, _add_months(at, 12))
    assert not audit.findings
    # Run the published arithmetic audit without simulating judge approval.
    def replay():
        check = Audit()
        pricing(check, dict(method=dict(m, status="review_required"), scenarios=scenario_summary(pt.scenarios),
                            price_at=pt.price_at, price_target=None, as_of=str(at)), {})
        return check.findings
    assert not replay()
    if not outside:
        legacy_cases = {}
        for name, s in pt.scenarios.items():
            rows = s["funded_quarters"]
            margin = s["valuation_inputs"]["sustainable_net_margin"]
            sps = sum(r["revenue"] / r["shares"] for r in rows) / 3
            legacy_cases[name] = dict(s, multiple_eps=sps*margin, multiple_value=round(sps*margin*10, 2),
                cycle_earnings=dict(model=LEGACY_MODEL, eps=sps*margin, sustainable_net_margin=margin,
                    annual_sales=s["cycle_earnings"]["annual_sales"], average_sales_per_share=sps,
                    average_sales=sum(r["revenue"] for r in rows)/3))
        old_audit = Audit()
        cash_flows(old_audit, legacy_cases, at, _add_months(at, 12))
        assert not old_audit.findings
    m["comparable_anchor"]["samples"][0]["last_filing"] = str(at + timedelta(days=1))
    assert replay()
    case["cycle_earnings"]["eps"] *= 2
    cash_flows(audit, pt.scenarios, at, _add_months(at, 12))
    assert any(issue["code"] == "cycle_basis" for issue in audit.findings)
