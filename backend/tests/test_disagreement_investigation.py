from datetime import date
from types import SimpleNamespace

import pytest

from app.assessments.differences import differences
from app.assessments.investigation import comparison, house_gap
from app.assessments.method_scores import score_methods


def offer(author, near, far, date_36="2029-12-15"):
    return dict(author=author, attempt=1, status="published", verdict="Hold", body={
        "report_markdown":"**Key assumption — ** Adoption reaches 40%.\nWhat would change my view — A 2027 delay.",
        "outlook_12m":{"date":"2027-12-15","driver":"Enterprise renewal","target_usd":near,"stance":"Hold"},
        "quote_usd":100,"required_return_pct":10, "targets":[{"date":date_36,"usd":far}]})


def test_disagreements_use_only_the_same_horizon_and_verified_reports():
    reports = [offer("astra",90,111),offer("opus",150,210)]
    splits = {}
    notes = differences(reports, 100, splits=splits)
    assert len(notes) == 2
    near = comparison(12,splits[12],False)
    assert all(x["driver"]=="Enterprise renewal" and "test" not in x for x in near["analysts"])
    long = comparison(36,splits[36],False)
    assert "$133.10" in long["test"]
    assert all(x["driver"]=="Adoption reaches 40%." and x["test"]=="A 2027 delay." for x in long["analysts"])
    assert "$99.00" in long["lead"]
    # An ambiguous price per existing share vs per distributed share is never a return comparison.
    dist = comparison(36,splits[36],True)
    assert all("annual" not in x and not x["driver"] for x in dist["analysts"])
    assert "distribution" in dist["lead"] and "$99" not in dist["lead"]
    reports[0]["body"]["targets"][0]["date"] = "2029-10-18"
    assert len(differences(reports)) == 1
    reports[1]["body"]["reconciliation"] = {"findings":[{"level":"block"}]}
    assert not differences(reports)


def test_house_provenance_and_no_cross_run_replacement():
    b = dict(valuation_day="2026-12-15", forecast_id=7, price_at=80,
             scenarios={"base":{"dcf":100,"multiple":150,"eps_at_horizon":5}},
             method_disagreement={"dcf":100,"multiple":150})
    pt = SimpleNamespace(as_of=date(2026,12,16),price_at=90,method={"scenario_packet":{}},scenarios={})
    ev = {"valuation":{"method":{"scenario_packet":{"forecast_id":7}}},
          "judge":{"reviewed_scenarios":{"forecast_id":6}, "investment_action":{"review_trigger":"Other case"}}}
    insight = house_gap(b,ev,pt)
    assert not insight["test"] and insight["hurdle"] is None
    assert "20.0×" in insight["lead"] and "30.0×" in insight["lead"]
    b["method_disagreement"]["multiple"]=140
    assert house_gap(b,ev,pt) is None


def test_method_pairs_wait_for_their_own_close_and_keep_deferrals():
    start, entry, due = date(2025,1,2),date(2025,1,3),date(2026,1,2)
    bars = {"X":{start:(75,75), entry:(80,80), due:(100,100)},
            "SPY":{start:(100,100),entry:(100,100),due:(100,100)}}
    row = dict(ticker="X",key="r",author="house",status="published",day=start,reference_day=start,
               reference=75,target_day=due,deferred=True)
    case = dict(multiple=120,multiple_ps=3,dcf=105)
    body = dict(status="review_required",scenarios={"base":case},
                assignment={"profile":"subscription","version":1})
    groups = {"r":(None,None,{"house":SimpleNamespace(body=body)})}

    def scores(sessions=(start,entry,due)):
        return score_methods([row],groups,bars,sessions)

    assert all(not x["graded"] for x in scores([start,entry]))
    dcf,sales=scores()
    assert dcf["hits"]==1 and dcf["method"]=="DCF" and dcf["mae"]==pytest.approx(.05)
    assert sales["method"]=="P/S" and sales["hits"]==0 and sales["mae"]==pytest.approx(.20)
    assert all(item["paired"] and not item["issued"] for item in scores())
    row["distribution_review"]=True
    assert all(not r["graded"] for r in scores())
    row["distribution_review"]=False
    row["reference"]=20
    assert all(not r["graded"] for r in scores())
    case["multiple"]=None
    assert len(scores())==1 and not scores()[0]["paired"]
    body["reconciliation"]={"findings":[{"level":"block"}]}
    assert not scores()


def test_close_peer_weights_do_not_flip_the_full_multiple():
    from app.valuation_model.economics import peer_basket
    from app.assessments.investigation import _peer_bridge
    from app.reconciliation.audit import Audit
    from app.reconciliation.valuation import peer_check

    def peers(w):
        return [dict(ticker=t, weight=weight, price=price, eps=10, pe=price/10,
                     operating_margin=.2, revenue_growth=.1)
                for t,weight,price in (("X",w,100),("Y",1-w,300))]

    p=peers(.5)
    anchor=peer_basket(p)
    assert anchor["pe"] == pytest.approx(15)
    assert abs(peer_basket(peers(.501))["pe"]-peer_basket(peers(.499))["pe"]) < .04
    assert peer_basket(list(reversed(p)))==anchor
    with pytest.raises(ValueError):
        peer_basket([p[0],p[0]])
    case=dict(eps_at_horizon=5,multiple_pe=15,multiple=75,operating_margin=.2,revenue_growth=.1)
    method=dict(comparable_anchor=dict(anchor,constituents=p),peer_aggregation="earnings_yield_v1")
    packet=dict(peer_basket=dict(basis="earnings_yield_v1",pe=15,inputs=p))
    audit=Audit()
    peer_check(audit,method,{"base":case},packet)
    assert not audit.findings
    lead,detail=_peer_bridge(method,case,75)
    assert "15.0×" in lead and "$50.00" in detail and "$150.00" in detail
    packet["peer_basket"]["pe"]=30
    peer_check(audit,method,{"base":case},packet)
    assert audit.findings[0]["level"]=="block"
    method["comparable_anchor"]=dict(pe=10,constituents=p,source="weighted median")
    assert "old weighted median" in _peer_bridge(method,case,75)[0]
    p[0]["price"]=99
    assert _peer_bridge(method,case,75) is None
