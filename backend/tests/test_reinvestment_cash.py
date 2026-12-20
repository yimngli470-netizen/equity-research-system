"""Dated synthetic cash plans. No issuer data, subscription calls or network."""
from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace as NS

import pytest

from app.forecast.model import _add_months
from app.reconciliation.audit import Audit
from app.reconciliation.capital import earnings_check
from app.reconciliation.valuation import cash_flows
from app.valuation_model.cash_budget import allocate, annual_guide, cash_inputs, earnings_reference
from app.valuation_model.economics import ValuationPolicy, window_total
from app.valuation_model.equity import equity_dcf
from app.valuation_model.financing import POLICY
from app.valuation_model.funding import funded_share_path
from app.valuation_model.notice import valuation_notice
from app.valuation_model.review import scenario_packet
from app.valuation_model.stress import stress_cash

END, AT, DUE = date(2024, 9, 30), date(2024, 12, 17), date(2025, 12, 17)
CASH = dict(operating_cash_margin=[.20]*3, capex_margin=[.23, .23, .19])
CASES = ("bear", "base", "bull")
POL = ValuationPolicy(6, .025, 1., "test")


def statements():
    rows = []
    for i in range(12):
        day = _add_months(END, -3*i)
        quarter = day.month//3
        ocf = [11, 15, 17, 25][quarter-1]*1e9
        capex = [44.203, 54.208, 77.259, 40][quarter-1]*1e9
        rows.append(NS(period=f"Q{quarter} FY{day.year}", period_end_date=day, source="edgar",
                       filed_date=day+timedelta(days=30), revenue=100e9,
                       operating_cash_flow=ocf, free_cash_flow=ocf-capex))
    return rows


def source(quote, day="2024-10-30"):
    return dict(date=day, source="https://www.sec.gov/Archives/edgar/data/1/1/release.htm",
                excerpt=quote)


def quarters(scale=1.):
    return [dict(end_approx=str(_add_months(END, 3*i)), revenue=100.*scale, net_income=20.*scale,
                 shares=10.*scale, eps=2.) for i in range(1, 13)]


def test_guided_fiscal_remainder_and_seasonal_totals():
    guide = source("Other outlook. • We continue to expect 2024 cash capital expenditures to be "
                   "approximately $220 billion. • Other assumptions.")
    budget = cash_inputs(statements(), [guide], AT)
    raw = quarters(1e9)
    path = allocate(raw, CASH, budget)
    assert "capex_margin" not in raw[0]
    assert budget["guidance"]["capex_margin"]["ytd"] == pytest.approx(175.67e9)
    assert path[0]["capex_margin"]*path[0]["revenue"] == pytest.approx(44.33e9)
    assert path[0]["operating_cash_margin"] > path[1]["operating_cash_margin"]
    for k in CASH:
        for i in (0,4,8):
            if k == "capex_margin" and i == 0:
                continue
            assert sum(row[k]*row["revenue"] for row in path[i:i+4]) == pytest.approx(CASH[k][i//4]*400e9)


def test_fiscal_year_ranges_scope_and_bad_history():
    quote = "We expect FY2024 operating cash flow of $60 to $70 billion."
    rows = statements()
    rows[5].filed_date = AT+timedelta(days=2)
    budget = cash_inputs(rows, [source(quote)], AT)
    assert not budget["weights"]
    assert budget["guidance"]["operating_cash_margin"]["remaining"] == pytest.approx(22e9)
    assert not annual_guide([source(quote)], 2025, AT)
    assert not annual_guide([source(quote, "2024-12-18")], 2024, AT)
    for text in ("We expect fourth quarter 2024 cash capex of $100 billion.",
                 "We expect FY2024 cash capex of $220 billion net of incentives.",
                 "We expect 2024 cash capex of $100 billion for this segment."):
        assert not annual_guide([source(text)], 2024, AT)
    with pytest.raises(ValueError, match="exceeds"):
        cash_inputs(rows, [source("We expect FY2024 cash capex of $120 billion.")], AT)
    rows[1].operating_cash_flow = None
    with pytest.raises(ValueError, match="Incomplete"):
        cash_inputs(rows, [source(quote)], AT)


def plan():
    return dict(period=str(END), cash_budget=10., securities=10., net_proceeds=9., proceeds_cost=1.,
                policy=dict(POLICY), terms=dict(
                    opening_cash=100., face=10., coupon=.05, conversion=10., cap=150.,
                    issued="2024-12-15", observed=str(AT), review_by="2025-01-04",
                    first_coupon="2025-06-15", matures="2027-12-15",
                    first_draw="2025-01-01", last_draw="2026-09-30", facility=100.,
                    debt=[0]*4, leases=[0]*4, fiscal_first="2024-12-30"))


def value(inputs=None):
    budget = cash_inputs([], [], AT)
    path = allocate(quarters(), CASH, budget)
    qs, _ = funded_share_path(path, 10., conversion=.05, stock_comp_ratio=.005,
                              reference_price=200., retain_cash=True)
    dcf = equity_dcf(qs, .05, .10, POL, AT, DUE, 10., reference_price=200.,
                     stock_comp_ratio=.005, financing=inputs or plan())
    return dict(dcf=dcf, valuation_inputs=CASH, funded_quarters=qs, cash_budget=budget,
                eps_at_horizon=window_total(qs, DUE, _add_months(DUE,12), "eps"))


def test_repayment_dilution_and_clean_perpetuity():
    case = value()
    dcf = case["dcf"]
    fin = dcf["financing"]
    assert all(row["value"] == row["repurchase_cash"] == 0 for row in dcf["cash_flows"][:12])
    assert fin["explicit"]["planned_extra"]["drawn"] > 0
    assert fin["principal_paid"] == pytest.approx(fin["explicit"]["drawn"]+10)
    assert fin["interest_and_coupons"] > 1
    assert fin["ending_pool"] == pytest.approx(fin["opening_pool"])
    assert fin["debt_remaining"] < .01
    assert dcf["terminal_shares"] == pytest.approx(10 + 12*.5/200 + .025)
    assert dcf["cash_flows"][-1]["value"] == pytest.approx(dcf["cash_flows"][-1]["before_service"])
    from app.valuation_model.review import cash_phases
    phases = cash_phases(case, dcf, str(DUE))
    assert phases["explicit_forecast"][-1]["fraction_of_sales"] == pytest.approx(.01)
    assert phases["after_forecast"][-1]["cash_as_fraction_of_income"] == pytest.approx(1-.025/.15)
    assert 0 < phases["terminal_component_per_share_at_target"] < dcf["price_at_horizon"]
    audit = Audit()
    cash_flows(audit, {k:case for k in CASES}, AT, DUE)
    assert not audit.findings
    stresses = stress_cash(allocate(quarters(), CASH, case["cash_budget"]), .05, .10, POL, AT, DUE,
                           10., 200., .005, None, 0., dcf, [], financing=plan())
    assert next(t for t in stresses["tests"] if t["test"]=="no equipment facility")["blocked"]


@pytest.mark.parametrize("field", ["principal", "interest", "cash", "shares", "repurchase"])
def test_reject_tampered_ledger(field):
    case = value()
    dcf = case["dcf"]
    if field=="cash":
        case["funded_quarters"][0]["operating_cash_margin"] += .01
    elif field=="shares":
        dcf["cash_flows"][-1]["shares"] += 2
    elif field=="repurchase":
        dcf["cash_flows"][0]["repurchase_cash"] = 1
    else:
        dcf["financing"]["payments"][0][field] += 1
    audit = Audit()
    cash_flows(audit, {k:case for k in CASES}, AT, DUE)
    assert any(x["level"]=="block" for x in audit.findings)


def test_funding_limit_keeps_separate_earnings_evidence_without_a_target():
    terms = plan()
    terms["terms"]["facility"] = .1
    with pytest.raises(ValueError, match="funding gap"):
        value(terms)
    projections = {k:dict(quarters=quarters()) for k in CASES}
    ref = earnings_reference(projections, 10., 200., .005, 20., DUE)
    assert ref["cases"]["base"]["shares"] > 10
    assert ref["cases"]["base"]["price"] == round(20.*ref["cases"]["base"]["eps"], 2)
    method = dict(status="unavailable", earnings_reference=ref, target_date=str(DUE),
                  issues=["Operating funding gap"], comparable_anchor=dict(multiple=20.))
    method["scenario_packet"] = deepcopy(scenario_packet(method, {}, 200., 1))
    assert not method["scenario_packet"]["cases"]
    assert valuation_notice(method)["earnings"]["base"] == ref["cases"]["base"]["price"]
    audit = Audit()
    earnings_check(audit, method)
    assert not audit.findings
    ref["cases"]["base"]["price"] += 1
    earnings_check(audit, method)
    assert audit.findings
    assert "earnings" not in valuation_notice(method)
    assert earnings_reference(projections, 10., 200., .005, None, DUE) is None


def test_reinvestment_bridge_uses_reconciled_cash_and_can_carry_zero_distribution():
    from tests.test_valuation_gap import example
    from app.valuation_model.bridge import explain_gap
    method, scenarios = example()
    base = scenarios["base"]
    path = allocate(quarters(1e9), CASH, cash_inputs(statements(), [
        source("We expect 2024 cash capex of $220 billion.")], AT))
    base.update(cash_budget={"guidance": True}, funded_quarters=path, valuation_inputs=CASH)
    base["dcf"].update(financing={"note": True}, fair_value_per_share=36.37, discount_rate=.10,
                       cash_flows=[dict(start="2025-01-01", end="2026-01-01", per_share=0.)])
    method.update(valuation_date="2025-01-01", target_date="2026-01-01")
    info = explain_gap(method, scenarios, 100)
    assert info["initial_cash_margins"][0] == pytest.approx(-.03)
    revised = sum(r["operating_cash_margin"] - r["capex_margin"] for r in path[:4])/4
    assert revised != pytest.approx(-.03)
    assert info["cash_after_capex_margins"][0] == pytest.approx(revised)
    assert info["dcf_timing"]["interim_cash_at_horizon"] == 0


async def test_official_calculator_keeps_pe_after_financing_fails(db, monkeypatch, tmp_path, pinned_treasury):
    import json
    from app.models.financial import Financial
    from app.models.price import DailyPrice
    from app.valuation_model import routes
    from app.valuation_model.target import compute_price_target
    from tests.test_valuation_model import seed_model

    config = tmp_path / "routes.json"
    config.write_text(json.dumps(dict(ISSUER=dict(profile="reinvestment", driver="Inspect growth capex."))))
    monkeypatch.setattr(routes, "CONFIG", config)
    today = date.today()
    f = await seed_model(db, "ISSUER", today)
    terms = dict(CASH, maturity_year=8, basis="Quarterly reinvestment forecast.")
    f.assumptions = dict(scenarios={k: dict(valuation_inputs=terms) for k in CASES})
    for i in range(16):
        end = _add_months(_add_months(today, -1), -3*i)
        if i >= 8:
            db.add(Financial(ticker="ISSUER", period="prior", period_end_date=end,
                             filed_date=end+timedelta(days=15), revenue=1e9, operating_income=.3e9,
                             shares_outstanding=1e8, net_income=.24e9))
        db.add(DailyPrice(ticker="ISSUER", date=end+timedelta(days=16), open=25, high=25,
                          low=25, close=25, adj_close=25, volume=100))
    await db.commit()
    pt = await compute_price_target(db, "ISSUER", None, persist=False)
    assert pt.price_target is None and not pt.scenarios
    assert "funding gap" in pt.method["issues"][0]
    ref = pt.method["earnings_reference"]
    assert ref == pt.method["scenario_packet"]["earnings_reference"]
    assert valuation_notice(pt.method)["earnings"]["base"] == ref["cases"]["base"]["price"]


def test_missing_ytd_and_withdrawal_prevent_automatic_bridge():
    rows = statements()
    rows[0].source = "unverified"
    with pytest.raises(ValueError, match="Incomplete fiscal"):
        cash_inputs(rows, [source("We expect 2024 cash capex of $220 billion.")], AT)
    with pytest.raises(ValueError, match="withdrawal"):
        cash_inputs(statements(), [source("We expect 2024 cash capex of $220 billion."),
                    source("We withdraw our cash capex outlook.", "2024-12-10")], AT)
