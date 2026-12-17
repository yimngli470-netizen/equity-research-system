from datetime import date
import json

import pytest

from app.forecast.model import _add_months
from app.measurement.adjusted_eps import IssuerEps, unsupported_claims
from app.reconciliation.audit import Audit
from app.reconciliation.valuation import cash_flows
from app.valuation_model import routes
from app.valuation_model.equity import equity_dcf
from app.valuation_model.hurdle import reverse_dcf
from app.valuation_model.economics import ValuationPolicy
from app.valuation_model.scale import scale_inputs
from app.valuation_model.target import compute_price_target
from tests.test_valuation_model import seed_model, quarters

TABLE = ("Non-GAAP(*) Quarterly Financial Results Q3'26 Q3'25 Y/Y Q2'26 Q/Q Revenue ($M) $13,377 "
         "$9,246 Up 45% $11,536 Up 16% Diluted earnings per share $2.09 $1.20 Up 74% $1.66 Up 26%")
PAIR = ("On the issuer's own comparable definition, non-GAAP diluted EPS was $2.09 versus $1.20, "
        "up 74%, for matched Q3 periods, with non-GAAP opex +29% against revenue +45%.")
RATE = ("In the Q3 FY2026 exhibit filed 2026-11-03 the company reported revenue $13.377B (+45% Y/Y), "
        "and the CFO stating non-GAAP EPS 'grew 74%' with a Q4 outlook that is improving.")


def fails(claim, evidence=TABLE):
    return unsupported_claims([claim], [], IssuerEps("https://issuer.example", "2026-11-03", (evidence,)))


def test_other_metrics_and_distinct_future_outlook_do_not_break_quarterly_match():
    proof = []
    assert not unsupported_claims([PAIR, RATE], [], IssuerEps("issuer","2026-11-03",(TABLE,)),table_matches=proof)
    assert [r["issuer_quote"] for r in proof] == [TABLE,TABLE]


@pytest.mark.parametrize("claim", [
    PAIR.replace("2.09", "2.10"), PAIR.replace("1.20", "1.66"), PAIR.replace("74%", "26%"),
    PAIR.replace("Q3", "Q2"), RATE.replace("FY2026", "FY2025"), RATE.replace("grew", "fell"),
    "Full year " + PAIR, PAIR.replace("matched", "sequential"), PAIR+" Adjusted EPS rose by 60%.",
    PAIR.replace("non-GAAP diluted","GAAP basic and adjusted diluted").replace("$2.09", "$2.33")
])
def test_ambiguous_or_incorrect_claims_stay_unverified(claim):
    assert fails(claim)


@pytest.mark.parametrize("table",[TABLE.replace("Q3'25","Q3'24"),TABLE.replace("Y/Y","Q/Q"),
                                  TABLE.replace("74%","84%"),TABLE.replace("Non-GAAP","GAAP")])
def test_cannot_borrow_wrong_period_or_basis(table):
    assert fails(PAIR,table)


def test_valuation_basis_and_drawdown_are_logged_without_an_eps_growth_veto():
    context = []
    lines = [
        "Profit growth of 42% versus 8% in the model, and the bull's $620 value and 25.8x multiple "
        "rest on a provider-unspecified non-GAAP FY2027 EPS that our GAAP path does not reach until later.",
        "On a mid-to-high-$20s normalized EPS the stock is roughly 20x — fair, not cheap — "
        "so I hold the stance from 2026-12-15 rather than buying the 31.8% drawdown.",
    ]
    assert unsupported_claims(lines, [], IssuerEps(), context_only=context) == []
    assert context == lines
    for bad in [lines[0].replace("that our", "versus $9 last year that our"),
                lines[0].replace("that our", "up 12% that our"),
                lines[0].replace("that our", "growth of 25% that our"),
                lines[1].replace("the stock", "up from $12, the stock"),
                "After a $5 normalized EPS the stock is 20x, but it fell 13%."]:
        assert fails(bad)


async def test_valuation_context_tracks_formula_and_compensation_changes(db, tmp_path, monkeypatch):
    from app.agents.valuation_agent import _regime, ValuationAgent
    from app.valuation_model import compensation
    from app.agents.base import compare_fingerprints

    route = {"profile":"structural"}
    assert _regime(route, "cyclical-commodity") == "secular-grower"
    assert _regime({"profile":"equipment"}, "secular-grower") == "cyclical-commodity"
    monkeypatch.setattr(compensation, "ROOT", tmp_path)
    monkeypatch.setattr("app.agents.valuation_agent.route_for", lambda ticker: route)
    agent = object.__new__(ValuationAgent)
    fp = await agent.compute_fingerprint(db, "CHIP")
    assert fp["multiples_policy"] == "earnings_yield_v1"
    assert "weighted median" not in agent.get_system_prompt()
    p = tmp_path/"CHIP.compensation.json"
    p.write_text("v1")
    updated = await agent.compute_fingerprint(db, "CHIP")
    assert not compare_fingerprints(fp, updated)
    p.write_text("v2")
    assert not compare_fingerprints(updated, await agent.compute_fingerprint(db, "CHIP"))
    assert compensation.evidence_marker("../CHIP") is None


def test_adjusted_and_constant_currency_changes_are_separate_columns():
    from tests.test_eps_evidence_scope import filing, BRIDGE
    from app.measurement.adjusted_eps import unsupported_claims
    valid = [
        "Do not add at $400: strong on the issuer's own basis (adjusted diluted EPS $4.89 versus $4.13, +18%, "
        "+19% constant currency) yet cash conversion fell to 48.9%.",
        "The 2026-10-28 exhibit: as-adjusted diluted EPS of $4.89 versus $4.13, +18% "
        "(+19% constant currency) for the three months ended September 30, 2026, with operating cash up.",
        "Adjusted EPS grew 18% (19% constant currency) and operating income grew 21% (22% CC).",
    ]
    matches = []
    assert not unsupported_claims(valid, [], filing(), table_matches=matches)
    assert len(matches)==3 and all(m["issuer_quote"]==BRIDGE for m in matches)
    with_adj = valid[1].replace("with operating cash up.", "with the item impact removed from both periods.")
    assert not unsupported_claims([with_adj], [], filing())
    assert unsupported_claims([with_adj], [], filing(BRIDGE.replace("from item", "from other", 1))) == [with_adj]
    for bad in (with_adj.replace("item impact","stock compensation impact"),
                with_adj.rstrip(".") + " — but fell 22% last year."):
        assert unsupported_claims([bad], [], filing()) == [bad]
    for bad in [valid[0].replace("4.13","4.12"), valid[1].replace("September","June"),
                valid[0].replace("18%","19%"), valid[1].replace("19%","18%"),
                "Annual "+valid[2], "Q2 "+valid[2], "Basic "+valid[2], "Forecast "+valid[2],
                valid[2].replace("constant currency","YoY")]:
        assert unsupported_claims([bad], [], filing())==[bad]
    assert unsupported_claims(valid, [], filing(BRIDGE.replace("18% 19%", "19% 18%")))==valid


def test_gaap_numbers_after_an_adjusted_disclaimer_are_context():
    from app.measurement.adjusted_eps import unsupported_claims, IssuerEps
    text = ("Company publishes no adjusted EPS, so adjusted growth is formally unknown and all EPS "
            "comparisons here are GAAP diluted ($1.89 vs $1.95, -3%).")
    context = []
    assert not unsupported_claims([text], [], IssuerEps(), context_only=context)
    assert context == [text]
    for bad in [text.replace("GAAP diluted","non-GAAP diluted"),
                text.replace("-3%","-3% but core EPS +10%"), text.replace("unknown","up 4%")]:
        assert unsupported_claims([bad], [], IssuerEps()) == [bad]


def test_reverse_reproduces_constant_profit_case_and_fails_closed():
    at=date(2026,1,1)
    q=quarters(at,growth=0)
    policy=ValuationPolicy(8,.02,1,"test")
    p=scale_inputs(q,{"sustainable_net_margin":.24,"post_forecast_sales_growth":0},"structural",None)
    def calculate(price):
        return equity_dcf(q,.8,.10,policy,at,_add_months(at,12),1e8,reference_price=price,stock_comp_ratio=0,sales_path=p)
    price=calculate(40)["fair_value_per_share"]
    d=calculate(price)
    s=dict(dcf=d,funded_quarters=q)
    result=reverse_dcf(s,at,price)
    assert abs(result["required_growth"]) < .0001 and result["flat_value"]==price
    assert reverse_dcf(s,at,price+1) is None
    d["cash_flows"][-1]["per_share"]+=1
    assert reverse_dcf(s,at,price) is None


@pytest.mark.parametrize("profile", ["structural","equipment","cycle"])
async def test_new_routes_use_forecast_scale(db, tmp_path, monkeypatch, profile):
    config=tmp_path/"routes.json"
    config.write_text(json.dumps({"CHIP":{"profile":profile,"driver":"Segment sales"}}))
    monkeypatch.setattr(routes,"CONFIG",config)
    today=date.today()
    monkeypatch.setattr("app.valuation_model.wacc._fetch_risk_free",lambda:{today:.04})
    f=await seed_model(db,"CHIP",today)
    terms=dict(sustainable_net_margin=.2,maturity_year=8,basis="Segment demand")
    if profile=="structural":
        terms["post_forecast_sales_growth"]=.10
    f.assumptions={"scenarios":{k:{"valuation_inputs":terms} for k in ("bear","base","bull")}}
    await db.commit()
    pt=await compute_price_target(db,"CHIP",None,persist=False)
    assert pt.method["status"]=="ready",pt.method["issues"]
    assert "reverse_dcf" in pt.method["scenario_packet"]
    b=pt.scenarios["base"]
    path=b["dcf"]["sales_path"]
    assert path["sales"]>4e9
    if profile=="structural":
        assert path["sales"]==pytest.approx(path["annual_sales"][-1]*1.10**5)
    else:
        assert b["normalized_pe"]["historical_margin"]==b["normalized_pe"]["applied_margin"]
    assert b["dcf"]["ni_years"][-1]==pytest.approx(path["sales"]*.2)
    assert pt.method["cash_stress"]["tests"][0]["target"]==b["dcf"]["price_at_horizon"]
    def validate():
        audit=Audit()
        cash_flows(audit,pt.scenarios,today,_add_months(today,12))
        return audit.findings
    assert not validate()
    if profile=="structural":
        path["sales"]*=1.5
    else:
        b["normalized_pe"]["applied_margin"]*=2
    assert validate()


async def test_new_unassigned_cyclical_also_preserves_the_forecast_sales_scale(db, monkeypatch):
    at=date.today()
    monkeypatch.setattr("app.valuation_model.wacc._fetch_risk_free",lambda:{at:.04})
    await seed_model(db,"UNASSIGNED",at,archetype="cyclical-commodity")
    pt=await compute_price_target(db,"UNASSIGNED",None,persist=False)
    assert pt.method["status"]=="ready",pt.method["issues"]
    case=pt.scenarios["base"]
    assert pt.method["scale_version"]==2
    assert case["dcf"]["sales_path"]["basis"]=="through_cycle"
    assert case["normalized_pe"]["historical_margin"]==case["normalized_pe"]["applied_margin"]
