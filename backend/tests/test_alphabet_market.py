"""Alphabet market price, issuer cash constraints and historical comparison."""
import copy
import csv
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.reconciliation.audit import Audit
from app.reconciliation.alphabet_market import prices
from app.valuation_model import alphabet_cash as source, alphabet_market as house
from app.valuation_model.funding import funded_share_path
from app.valuation_model.market import pricing_route
from app.valuation_model.model_replay import Quotes, alphabet_panel, evaluate
from app.valuation_model.review import check_review
from app.valuation_model.target import scenario_summary

AT, DAY, PERIOD = date(2026, 12, 20), date(2026, 12, 18), date(2026, 9, 30)


def history():
    with Path(house.__file__).with_name("alphabet_filings.csv").open() as src:
        return [(date.fromisoformat(r["filed"]) + timedelta(days=1), 38 * 1.045**i * (1 + (i%7 - 3)*.1))
                for i, r in enumerate(csv.DictReader(src))]


def test_filing_bridge_and_no_leakage():
    quotes = Quotes(history())
    p = alphabet_panel(quotes)
    assert len(p) == 44
    assert all(12000 < q["shares"] < 14000 for q in p)
    assert p[-1]["netdebt"] == -119730
    assert p[-1]["cfo"] == 179551 and p[-1]["fcf"] == 19747
    assert p[-1]["url"] == source.SOURCE
    assert p[-1]["operating"] == pytest.approx(156976*.79)
    first = evaluate(p, quotes, 8)
    assert len(first) == 36
    assert first[0]["date"] == p[8]["date"]
    altered = copy.deepcopy(p)
    for r in altered[8:]:
        r["price"] *= 3
    later = evaluate(altered, quotes, 8)
    for key in ("ocf", "ebitda", "operatingPE", "dcf30"):
        assert first[0]["models"][key] == later[0]["models"][key]


def test_issuer_capex_and_liquid_bonds_expire():
    row = SimpleNamespace(period_end_date=PERIOD, filed_date=date(2026,10,29),
                          cash_and_equivalents=56334e6, source="edgar")
    budget = dict(history=[dict(end=str(PERIOD), capex_margin=x*1e6)
                           for x in (51355, 44924, 35674, 27851)], guidance={})
    source.qualify(budget, row, DAY, AT)
    assert budget["guidance"]["capex_margin"]["remaining"] == 68047e6
    reserve = source.liquidity()
    assert reserve["limit"] == pytest.approx(56334e5+68629e6*.8-1016e6-21900e6-4*.22*12294e6-.0625*19250e6)
    assert not source.verified(dict(reserve, government=208764e6))
    with pytest.raises(ValueError):
        source.qualify(budget, row, DAY, date(2027,3,1))
    budget["history"][0]["capex_margin"] = 0
    with pytest.raises(ValueError):
        source.qualify(budget, row, DAY, AT)


def test_buffer_is_spent_once_and_shortfalls_still_block():
    rows = [dict(revenue=100., shares=100., net_income=12., operating_cash_margin=.4,
                 capex_margin=cap, end_approx=f"{2027+i//4}-{(i%4+1)*3:02d}-28")
            for i,cap in enumerate([.5,.12,.5,.42]+[.2]*8)]
    kw = dict(shares_now=100., conversion=1., reference_price=10., stock_comp_ratio=.03,
              prefund=True, reserve_limit=11.)
    path,_ = funded_share_path(rows, **kw)
    assert path[0]["reserve_drawn"] == pytest.approx(10)
    assert path[1]["earmarked"] == pytest.approx(12)
    assert path[2]["earmarked"] == pytest.approx(2)
    assert path[3]["earmarked"] == pytest.approx(0)
    assert sum(q["set_aside"] for q in path) == pytest.approx(0)
    assert "set_aside" not in rows[0]
    with pytest.raises(ValueError):
        funded_share_path(rows, **dict(kw, reserve_limit=9.))
    with pytest.raises(ValueError):
        funded_share_path(path, **kw)


def test_pricing_and_review_guards():
    original = dict(profile="reinvestment", primary="DCF")
    assert pricing_route("AAPL", original) == original
    assert pricing_route("MSFT", original)["primary"] == "Forward operating P/E"
    assert pricing_route("AMZN", original)["primary"] == "Segment sales"
    assignment = pricing_route("GOOGL", original)
    assert assignment["primary"] == house.PRIMARY and original["primary"] == "DCF"
    qs = [dict(revenue=145e9, operating_income=47e9, end_approx=str(i), operating_cash_margin=.39,
               capex_margin=.38, shares=12.4e9) for i in range(12)]
    flows = [dict(start=str(PERIOD), end=str(i), shares=12.4e9, reported_fcf=1.45e9) for i in range(12)]
    cases = {n:dict(dcf=dict(cash_flows=flows), funded_quarters=qs, w_dcf=0.)
             for n in ("base","bear","bull")}
    f = SimpleNamespace(content_sha256="digest", as_of=AT, projections={n:dict(quarters=qs) for n in cases})
    quotes = history()+[(DAY,280.)]
    model = house.calculate(quotes, f, cases, 280., DAY, AT, PERIOD)
    assert model["cases"]["base"]["primary"] == pytest.approx(.39*580/12.4*model["cash"]["median"], abs=.0051)
    method = dict(assignment=assignment, selected=house.PRIMARY, financial_end=str(PERIOD), price_date=str(DAY))
    house.apply_prices(method, cases, model)
    packet = dict(cases=cases, assignment=assignment, market_model=copy.deepcopy(model),
                  cash_plan=dict(guidance=dict(capex_margin=source.guidance())),
                  reserve_tests={n:dict(source.liquidity(), peak=0.) for n in cases})
    assert source.reviewed_liquidity(packet)
    stressed = copy.deepcopy(packet)
    bear = stressed["market_model"]["cases"]["bear"]
    bear.update(capex=212_000., purchase_buffer=1_400.)
    assert source.reviewed_liquidity(stressed)
    bear["reserve_peak"] = 25_000.
    stressed["reserve_tests"]["bear"]["peak"] = 25e9
    assert not source.reviewed_liquidity(stressed)
    packet["reserve_tests"]["bear"]["limit"] *= 2
    assert check_review({}, packet).startswith("A stress case")
    audit = Audit()
    val = dict(method=method, horizon_months=12, price_at=280.)
    prices(audit, val, scenario_summary(cases), packet)
    assert not audit.findings
    model["cases"]["base"]["operating_cash"] *= 1.5
    with pytest.raises(ValueError):
        prices(audit, val, scenario_summary(cases), packet)
    with pytest.raises(ValueError):
        house.calculate(quotes[:-3]+quotes[-1:], f, cases, 280., DAY, AT, PERIOD)
    with pytest.raises(ValueError):
        house.calculate(quotes, f, cases, 281., DAY, AT, PERIOD)
    with pytest.raises(ValueError):
        house.calculate(quotes, f, cases, 280., DAY, AT, date(2026,12,31))
    qs[0]["operating_cash_margin"] += .02
    with pytest.raises(ValueError):
        house.calculate(quotes, f, cases, 280., DAY, AT, PERIOD)

def test_market_price_cannot_clear_a_cash_or_guidance_conflict():
    from app.decision.engine import entry_support
    model = dict(version=house.MODEL, capital_conflict=True)
    audit = dict(measures=dict(market_cases=3, fair_value=350., weighted_target=360.))
    target = dict(price_at=300., price_target=360., upside=.2, fair_value=350.,
                  method=dict(status="ready", market_model=model, reconciliation=audit))
    assert entry_support(target) is False
    model["capital_conflict"] = False
    assert entry_support(target) is True
    target["fair_value"] = audit["measures"]["fair_value"] = 180.
    assert entry_support(target) is False
    target["method"]["disagreement"] = dict(reference=360., challenger=240.)
    assert entry_support(target) is None


def test_issuer_spending_belongs_in_the_forecast_and_is_date_limited():
    from app.valuation_model.routes import forecast_directions
    from app.valuation_model.cash_budget import allocate
    route = dict(profile="reinvestment", primary="Reinvestment DCF", check="Own trailing P/E", driver="test")
    text = forecast_directions("GOOGL", route, PERIOD, AT)
    assert text == forecast_directions("GOOGL", route, str(PERIOD), AT)
    assert house.PRIMARY in text and house.CHECK in text and source.CALL in text
    assert "significant FY2027 increase" in text and "fy2027_capex_usd" in text
    assert "Own trailing P/E" not in text
    for t, period, at in [("OTHER", PERIOD, AT), ("GOOGL", "2026-12-31", AT),
                          ("GOOGL", PERIOD, date(2027, 2, 16))]:
        assert source.CALL not in forecast_directions(t, route, period, at)
    rows = [dict(revenue=130e9, end_approx=f"{2026+(i+3)//4}-{((i+3)%4+1)*3:02d}-30") for i in range(12)]
    terms = dict(operating_cash_margin=[.37]*3, capex_margin=[.32]*3, fy2027_capex_usd=230e9)
    budget = dict(next_quarter=4, guidance=dict(capex_margin=source.guidance()), weights={})
    allocated = allocate(rows, terms, budget)
    spending = [q["revenue"] * q["capex_margin"] for q in allocated]
    assert spending[0] == pytest.approx(68.047e9)
    assert sum(spending[1:5]) == pytest.approx(230e9)
    assert spending[5:] == pytest.approx([.32*130e9]*7)
    assert all(q["operating_cash_margin"] == pytest.approx(.37) for q in allocated)
    assert not any("capex_margin" in q for q in rows)
    for mistake in (230, True, None, 1e15):
        with pytest.raises(ValueError):
            allocate(rows, dict(terms, fy2027_capex_usd=mistake), budget)
    with pytest.raises(ValueError):
        allocate(rows, terms, dict(budget, guidance={}))


def test_conditional_band_requires_an_actual_hold_and_the_matching_checked_cases():
    from app.assessments.briefing import challenged_prices
    cases = {n:dict(primary=x, check=x+1, fy2027_capex=190000) for n,x in zip(("bear","base","bull"), (200,300,400))}
    market = dict(version=house.MODEL, cases=cases, spot=288, quote_date=str(DAY), capital_conflict=True)
    judge = dict(scenario_review=dict(status="challenged"), reviewed_scenarios=dict(forecast_id=7, market_model=market))
    view = dict(label="Hold", entry="Wait", review=None)
    report = dict(status="review_required", targets=[], issues=["Judge challenged the scenario range. Test"],
                  assignment=dict(price_model=house.MODEL), forecast_id=7, price_at=288, price_date=str(DAY),
                  scenarios={n:dict(blended=c["primary"], check_price=c["check"], dcf=165) for n,c in cases.items()},
                  reconciliation=dict(measures=dict(market_cases=3), findings=[dict(level="existing",code="withheld")]))
    assert challenged_prices(report, judge, view) == dict(low=200, base=300, high=400, check=301,
                                                           dcf=165, spending=190, conflict=True)
    assert report["targets"] == []
    conditional = copy.deepcopy(judge)
    reviewed = conditional["reviewed_scenarios"]["market_model"]
    reviewed.update(external_equity=True, window="to_target")
    assert challenged_prices(report, conditional, view) is None
    reviewed["cases"]["base"].update(after_capex=-45000., new_capital=68000., new_shares=330.)
    assert challenged_prices(report, conditional, view)["funding"] == dict(shortfall=45., equity=68., shares=330.)
    assert report["targets"] == []
    for key, change in (("forecast_id", 8), ("price_at", 290), ("targets", [123]), ("status", "ready")):
        assert challenged_prices(dict(report, **{key:change}), judge, view) is None
    assert challenged_prices(report, judge, dict(view,review="valuation")) is None
    assert challenged_prices(report, judge, dict(view,label="Buy")) is None
    report["reconciliation"]["findings"].append(dict(level="block", code="bad_cash"))
    assert challenged_prices(report, judge, view) is None


def test_calendar_spending_does_not_reset_at_q4_or_change_old_plans():
    from app.valuation_model.cash_budget import allocate
    rows = [dict(revenue=(120+i*4)*1e9, end_approx=f"{2026+(i+3)//4}-{((i+3)%4+1)*3:02d}-30")
            for i in range(12)]
    terms = dict(operating_cash_margin=[.37]*3, capex_margin=[.42, .22, .18], fy2027_capex_usd=230e9)
    budget = dict(next_quarter=4, guidance=dict(capex_margin=source.guidance()),
                  weights={"capex_margin": [1., 2., 3., 1.]})
    legacy = allocate(rows, terms, budget)
    current = allocate(rows, terms, dict(budget, calendar_capex="fy27-sales-weighted-v1"))
    assert current[0] == legacy[0] and current[5:] == legacy[5:]
    assert len({r["capex_margin"] for r in current[1:5]}) == 1
    assert current[4]["capex_margin"] != legacy[4]["capex_margin"]
    for path in (legacy, current):
        assert sum(q["capex_margin"]*q["revenue"] for q in path[1:5]) == pytest.approx(230e9)
    with pytest.raises(ValueError):
        allocate(rows, terms, dict(budget, calendar_capex="typo"))


def test_corporate_bond_tier_is_independent_of_price_and_cannot_enable_entry():
    from app.decision.engine import entry_support
    assets = source.available_assets()
    assert source.verified(assets) and source.verified(source.liquidity())
    assert assets["limit"] - source.liquidity()["limit"] == 27054e6 / 2
    assert not source.verified(dict(assets, corporate_fraction=.7))
    assert not source.verified(dict(source.liquidity(), corporate_bonds=1e9))
    m = dict(version=house.MODEL, needs_corporate_bonds=True)
    target = dict(price_at=300., price_target=360., upside=.2, fair_value=350.,
                  method=dict(status="ready", market_model=m, reconciliation=dict(
                      measures=dict(market_cases=3, fair_value=350., weighted_target=360.))))
    assert entry_support(target) is False
    m["needs_corporate_bonds"] = False
    assert entry_support(target) is True
