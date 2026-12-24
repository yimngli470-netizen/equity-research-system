"""Synthetic forecast on public Q3 FY26 NOW evidence. No private research inputs."""
from copy import deepcopy
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from app.forecast.model import _add_months
from app.valuation_model.pilot import receipts
from app.valuation_model.pilot.value import valuate
from app.valuation_model.pilot.compare import compare, solve
from app.valuation_model.pilot.issuers.now import CASES, prepare, reprice, run_case
from app.valuation_model.pilot.issuers.now_facts import M, filings, historical, payments
from app.valuation_model.pilot.study import calculate, run

DAY = date(2026, 12, 21)


def forecast():
    projections, scenarios = {}, {}
    for case, g in zip(CASES, (.14, .226, .25)):
        revenue = [int(D(r["q_sales"])*M) for r in filings(DAY)[-4:]]
        rows = []
        for i in range(12):
            sales = round(revenue[i]*(1+g))
            revenue.append(sales)
            rows.append(dict(q=i+1, end_approx=str(_add_months(date(2026, 12, 30), 3*i)),
                             revenue=sales, operating_income=round(sales*.12), gross_margin=.71,
                             revenue_yoy=g, operating_margin=.12))
        projections[case] = {"quarters": rows}
        scenarios[case] = dict(revenue_yoy_path=[g]*12, gross_margin_path=[.71]*12,
                               operating_margin_path=[.12]*12, valuation_inputs={
                                   "capex_margin": [.034]*3, "operating_cash_margin": [.36]*3,
                                   "maturity_year": 10})
    return dict(ticker="NOW", as_of=str(DAY), horizon_quarters=12, content_sha256="test",
                evidence_id="test", id=1, projections=projections, assumptions=dict(scenarios=scenarios),
                inputs={"drivers": [{"end": "2026-09-30"}]})


def test_historical_statements_reconcile():
    h = historical(filings(DAY))
    assert h["trailing_proxy"] == 2427*M
    assert round(h["trailing_margin"]*100, 2) == D("15.73")
    assert h["q3"]["residual"] == 0
    assert sum(h["cash_statement"].values()) == 839*M
    assert h["q3"]["reported_fcf"] == 748*M
    assert sum(p for _, p, _ in payments()) == 7600*M


def test_all_36_and_the_first_mature_year():
    f = forecast()
    study = calculate(f, DAY)
    for name, case in study["cases"].items():
        qs, value = case["quarters"], case["value"]
        assert len(qs) == 12
        assert all(q["funding"]["status"] == "ready" and not q["ledger"]["residual"] for q in qs)
        assert all(q["revenue"] == q["house_sales"] and q["operating_income"] == q["house_ebit"]
                   and q["gross_profit"]-q["research"]-q["sales_marketing"]-q["administration"]
                   == q["operating_income"] for q in qs)
        assert sum(q["ledger"]["inputs"]["net_borrowing"] for q in qs) == -2850*M
        assert qs[-1]["funding"]["closing_debt"] == 4750*M
        assert qs[-1]["end"] == "2029-09-30"
        assert value["mature"]["cash_margin"] == case["options"]["mature_margin"]
        assert value["month_12"]["as_of"] == "2027-12-21"
        assert abs(value["month_12"]["surplus"]-value["today"]["surplus"]-value["pre_horizon_cash"]) < D(".01")
        for key in ("today", "month_12"):
            assert not any(t["date"] <= value[key]["as_of"] for t in value[key]["flows"])
            assert value[key]["debt"] == 0
        assert (qs[0]["implied_collection_shift"] != 0) == (name == "base")
    q = study["cases"]["base"]["quarters"][0]
    assert q["ledger"]["inputs"]["cfo"]+3096*M == D(".37")*(11863*M+q["revenue"])
    assert q["ledger"]["inputs"]["capex"]+346*M == D(".03")*(11863*M+q["revenue"])


def test_price_and_forecast_independence():
    f = forecast()
    study = calculate(f, DAY)
    f.update(quote=991, analyst_rating="Buy")
    f["assumptions"]["scenarios"]["base"]["valuation_inputs"]["price"] = 1
    assert calculate(f, DAY) == study
    issuer = dict(forecast=f, quote=dict(ticker="NOW", date=str(DAY), currency="USD", close=70))
    check = deepcopy(study)
    one = compare(issuer, study)
    issuer["quote"]["close"] = 80
    two = compare(issuer, study)
    assert one["reverse"]["margin"]["required"] < two["reverse"]["margin"]["required"]
    assert study == check
    issuer["quote"]["date"] = "2026-12-18"
    assert compare(issuer, study)["market_status"] == "unavailable"
    f["assumptions"]["scenarios"]["base"]["operating_margin_path"][-1] = .13
    q = f["projections"]["base"]["quarters"][-1]
    q.update(operating_margin=.13, operating_income=round(q["revenue"]*.13))
    assert calculate(f, DAY)["cases"]["base"]["value"]["today"]["per_share"] > (
        study["cases"]["base"]["value"]["today"]["per_share"])


def test_cash_stresses_and_reverse():
    data = prepare(forecast(), DAY)
    c = run_case(data, "base")
    q = c["quarters"][0]
    pay = run_case(data, "base", pay_shift=D(".01"))["quarters"][0]
    assert pay["receivables"] == q["receivables"]
    assert q["owner_cash"]-pay["owner_cash"] == q["revenue"]*D(".0076")
    delayed = run_case(data, "base", collection_delay=300*M)
    assert delayed["quarters"][0]["owner_cash"] == q["owner_cash"]-300*M
    assert delayed["quarters"][1]["owner_cash"] == c["quarters"][1]["owner_cash"]+300*M
    no_deal = run_case(data, "base", no_deals=True)
    assert no_deal["quarters"][1]["revenue"] < c["quarters"][1]["revenue"]
    assert all(not r["ledger"]["inputs"]["acquisitions"] for r in no_deal["quarters"])
    assert reprice(c, rate=".11")["today"]["per_share"] < c["value"]["today"]["per_share"]
    assert solve(c, "extension_growth", 10000)["status"] == "unavailable"
    reverse = solve(c, "mature_margin", c["value"]["today"]["per_share"])
    assert abs(reverse["required"]-D(".16")) < D("1e-10")
    with pytest.raises(ValueError, match="Unfunded"):
        run_case(data, "base", reserve=6000*M)


def test_extension_withholds_when_service_breaches_reserve_before_cash_runs_out():
    f = forecast()
    terms = f["assumptions"]["scenarios"]["bear"]
    terms["valuation_inputs"]["capex_margin"] = [.12]*3
    terms["operating_margin_path"] = [.02]*12
    for q in f["projections"]["bear"]["quarters"]:
        q.update(operating_margin=.02, operating_income=round(q["revenue"]*.02))
    # Synthetic case. The Sep 1 principal payment breaches the reserve
    # while cash remains positive and before the annual period closes.
    with pytest.raises(ValueError, match=r"Unfunded NOW reserve on 2030-09-01: cash \$322,192,969.66"):
        calculate(f, DAY)


def test_extension_checks_payment_dates_and_debt_after_terminal_without_changing_pv():
    case = run_case(prepare(forecast(), DAY), "base")
    result = case["value"]
    direct = valuate(case["quarters"], **case["options"])
    assert result["today"] == direct["today"] and result["month_12"] == direct["month_12"]
    assert round(result["today"]["per_share"], 2) == D("94.10")
    opening = case["quarters"][-1]["funding"]["closing_cash"]
    reserve = case["assumptions"]["reserve"]
    annual = result["years"][3:]
    checks = result["extension_funding"]
    assert checks[0] == {"date": "2029-09-30", "cash": opening}
    assert checks[-1]["date"] == "2056-05-15"
    debt = sum(p["amount"] for p in case["options"]["post_year3_cash"])
    assert abs(opening+sum(y["cash"] for y in annual)+debt-checks[-1]["cash"]) < D(".01")

    # Same bill before and after enough operating cash has accrued.
    amount = opening-reserve+annual[0]["cash"]/2
    with pytest.raises(ValueError, match="Unfunded NOW reserve on 2029-10-01"):
        reprice(case, post_year3_cash=[dict(date="2029-10-01", amount=-amount)])
    later = reprice(case, post_year3_cash=[dict(date="2030-09-01", amount=-amount)])
    assert later["extension_funding"][1]["cash"] > reserve

    # No funding from capitalizing the terminal business.
    excess = opening+sum(y["cash"] for y in annual)-reserve
    with pytest.raises(ValueError, match="Unfunded NOW reserve on 2056-05-15"):
        reprice(case, post_year3_cash=[dict(date="2056-05-15", amount=-excess-1)])


def test_pay_shift_expires_after_twelve_quarters():
    data = prepare(forecast(), DAY)
    base = run_case(data, "base")
    pay = run_case(data, "base", pay_shift=D(".01"))
    for q, stressed in zip(base["quarters"], pay["quarters"], strict=True):
        assert stressed["ledger"]["inputs"]["sbc"] > q["ledger"]["inputs"]["sbc"]
        assert q["owner_cash"]-stressed["owner_cash"] == q["revenue"]*D(".0076")
        assert stressed["extension_cash"] == q["extension_cash"]
    for y, stressed in zip(base["value"]["years"][3:], pay["value"]["years"][3:], strict=True):
        assert stressed["cash_margin"] == y["cash_margin"]
        assert stressed["cash"] == y["cash"]
    assert round(pay["value"]["today"]["per_share"], 2) == D("93.65")


def test_bad_inputs_withheld():
    f = forecast()
    with pytest.raises(ValueError):
        prepare(f, date(2027, 1, 12))
    f["assumptions"]["scenarios"]["bear"]["gross_margin_path"].pop()
    with pytest.raises(ValueError):
        prepare(f, DAY)
    f = forecast()
    f["projections"]["bull"]["quarters"].pop()
    with pytest.raises(ValueError):
        prepare(f, DAY)
    f = forecast()
    f["assumptions"]["scenarios"]["base"]["valuation_inputs"]["capex_margin"].pop()
    with pytest.raises(ValueError):
        run_case(prepare(f, DAY), "base")


def test_replay_private_receipts(tmp_path: Path):
    f = forecast()
    issuer = dict(forecast=f, shares={"weighted_average": {"diluted": 1_043_011_000}},
                  financials=[dict(period_end_date="2026-09-30", shares_outstanding=1_043_011_000,
                                   revenue=4106000000, operating_cash_flow=839000000,
                                   stock_based_comp=630000000, free_cash_flow=748000000)])
    b = dict(issuers={"NOW": issuer}, mode="reconstructed", as_of=str(DAY))
    key = receipts.seal(tmp_path, "baseline", b)
    ids, _, study, comp = run(tmp_path, key)
    assert ids == run(tmp_path, key)[0]
    assert comp["market_status"] == "unavailable" and study["status"] == "research_only"
    assert "registration" not in ids and len(list(tmp_path.iterdir())) == 3
    issuer["shares"]["weighted_average"]["diluted"] *= 5
    bad = receipts.seal(tmp_path, "baseline", b)
    with pytest.raises(ValueError, match="share"):
        run(tmp_path, bad)
    assert len(list(tmp_path.iterdir())) == 5


def test_comparisons_are_downstream_and_window_aligned(tmp_path):
    from app.valuation_model.pilot.report import write_report

    f = forecast()
    study = calculate(f, DAY)
    target = dict(as_of=str(DAY), horizon_months=12, price_at=50,
                  probabilities=dict(source="judge", bear=.2, base=.6, bull=.2),
                  scenarios={k: dict(dcf_today=41, dcf=44, blended=51, check_price=60) for k in CASES},
                  price_target=51, fair_value=41, wacc=dict(cost_of_equity=.12),
                  sensitivity=dict(discount_basis="cost_of_equity", rates=[.11, .12, .13]),
                  method=dict(status="ready",
                              market_model=dict(ticker="NOW", forecast="test", quote_date="2026-12-18",
                                                primary_label="EV / GP", check_label="P / CFO"),
                              scenario_packet=dict(forecast_id=1, target_date="2027-12-21")))
    g = dict(status="ready", target_date="2027-12-21", forecast_hash="test", first_cash=500,
             second_sales=22000, first_sales=19000, sales_to_capital=2, history_margin=.12,
             reconstructed=True, version="test", value=33)
    issuer = dict(forecast=f, financials=[], issues=[], fundamental=g,
                  house=dict(body=dict(forecast_id=1, targets=[dict(usd=51)]), valuation=target, report_id=2),
                  quote=dict(date=str(DAY), ticker="NOW", currency="USD", close=60))
    c = compare(issuer, study)
    assert c["house"]["weighted"]["blended"] == 51
    assert c["house"]["matched_rate"]["today"] < study["cases"]["base"]["value"]["today"]["per_share"]
    bridge = c["cash_difference"]
    assert abs(bridge["fcff"]-sum(bridge[k] for k in ("generic", "implied_investment",
               "nopat_change", "da", "wc", "capex", "acquisition"))) < D(".01")
    b = dict(issuers={"NOW": issuer}, cutoff="2026-12-21T23:59:59Z")
    ids = {"comparison": "c"*64}
    report = write_report(tmp_path, ids, b, study, c)
    assert report == write_report(tmp_path, ids, b, study, c)
    assert "Reconstructed test" in report.read_text()
    target["price_target"] = 99
    with pytest.raises(ValueError, match="weights"):
        compare(issuer, study)
    target["method"]["scenario_packet"]["forecast_id"] = 2
    assert compare(issuer, study)["house"]["status"] == "unavailable"


def test_stresses_cover_customer_funding_and_infrastructure():
    data = prepare(forecast(), DAY)
    base = run_case(data, "base")
    no_growth = run_case(data, "base", flat_advances=True)
    assert no_growth["quarters"][4]["deferred_revenue"] == no_growth["quarters"][0]["deferred_revenue"]
    assert no_growth["value"]["today"]["per_share"] < base["value"]["today"]["per_share"]
    cloud = run_case(data, "base", extra_compute=D(".01"))
    assert cloud["quarters"][0]["receivables"] == base["quarters"][0]["receivables"]
    assert cloud["options"]["mature_margin"] < base["options"]["mature_margin"]
