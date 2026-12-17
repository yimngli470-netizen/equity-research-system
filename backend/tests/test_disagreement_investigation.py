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


def test_explicit_notes_can_precede_only_one_complete_independent_answer():
    import json
    from app.assessments.research import decode_answer

    original = dict(stance="Buy", report_markdown="# X\n\nAn assessment.", target_usd=None,
        sources=["https://example.org"], quote_usd=100,
        outlook_12m={"target_usd":120, "stance":"Hold", "driver":"Operating cash growth"})
    preface = "## Research notes\n\n- The de-rating and internal Q4 target.\n\n---\n\n"
    encoded = json.dumps(original)
    assert decode_answer(preface+encoded, require_outlook=True) == original
    for bad in ("## Research notes\nRating: Sell\n---\n"+encoded,
                "## Research notes\nA prior answer.\n"+encoded, preface+encoded+encoded,
                preface+encoded+"\nSell", preface+encoded[:-1], preface+'{"stance":"Hold",'+encoded[1:],
                preface+json.dumps(dict(original, outlook_12m={})),
                preface+json.dumps({k:v for k,v in original.items() if k!="report_markdown"})):
        with pytest.raises(ValueError):
            decode_answer(bad, require_outlook=True)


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


def test_display_only_duplicate_does_not_hide_an_exact_judge_explanation(monkeypatch):
    from tests.test_valuation_presentation import target
    from app.valuation_model import presentation

    pt = target()
    gap = dict(dcf=100, multiple=150)
    check = {"role": "sensitivity_only", "price": 153}
    packet = dict(disagreement=gap, forecast_id=3, multiple_check=check)
    pt.method.update(disagreement=gap, scenario_packet=packet)
    monkeypatch.setattr(presentation, "explain_gap", lambda *a, **kw: check)
    displayed = presentation.price_target_payload(pt)["method"]
    assert displayed["disagreement"]["check"] == check
    assert "check" not in displayed["scenario_packet"]["disagreement"]
    b = dict(method_disagreement=gap, scenarios={"base":gap})
    older = {**packet, "disagreement":{**gap, "check":check}}
    evidence = {"valuation":{"method":{"scenario_packet":older}},
        "judge":{"reviewed_scenarios":packet, "scenario_review":{
            "gap_driver":"A temporary shortage.", "resolution_test":"Watch Q2 pricing."}}}
    assert house_gap(b,evidence)["driver"] == "A temporary shortage."
    assert house_gap(b,evidence)["test"] == "Watch Q2 pricing."
    older["disagreement"]["check"] = {"price":172}
    assert not house_gap(b,evidence)["driver"]
    older["disagreement"]["check"] = check
    older["forecast_id"] = 4
    assert not house_gap(b,evidence)["test"]


def test_reconciliation_requires_exact_match_for_duplicated_sensitivity():
    from app.reconciliation.valuation import pricing
    from app.reconciliation.audit import Audit

    gap = {"dcf":100,"multiple":190}
    check = {"eps":10,"recent_value":212}
    cases = {k:dict(dcf=n,blended=n,w_dcf=1,multiple=190,eps_at_horizon=10,
                    implied_forward_pe=n/10) for k,n in zip(("bear","base","bull"),(80,100,145))}
    packet = dict(selected="DCF", multiple_check=check, disagreement=gap,
        cases={k:dict(dcf_target=c["dcf"],multiple_target=190,target=c["blended"],
                      implied_forward_pe=c["implied_forward_pe"]) for k,c in cases.items()})
    display = {**gap, "check":check.copy()}
    method = dict(status="review_required",selected="DCF",disagreement=display,scenario_packet=packet)

    def violations():
        audit = Audit()
        pricing(audit,dict(method=method,scenarios=cases,price_at=120), {})
        return {f["code"] for f in audit.snapshot()["findings"]}

    assert not violations()
    from app.assessments.investigation import _verified_display_gap
    from copy import deepcopy
    gap["message"] = display["message"] = "Base valuation gap"
    packet["forecast_id"] = 6
    body = dict(method_disagreement=display, scenarios=cases,price_at=120,forecast_id=6)
    ev = dict(decision=deepcopy(body), valuation=dict(method=method,scenarios=cases,price_at=120),
              judge=dict(reviewed_scenarios=deepcopy(packet)))
    assert _verified_display_gap(body,ev)
    assert not _verified_display_gap(dict(body,forecast_id=8),ev)
    assert not _verified_display_gap(body,dict(ev,judge={}))
    display["check"]["eps"] = 11
    assert not _verified_display_gap(body,ev)
    assert "method_review" in violations()
    display["check"]["eps"] = 10
    display["dcf"] = 99
    assert "method_review" in violations()


def test_independent_weighted_upside_and_downside_require_exact_price_and_valid_means():
    def item(lower, higher):
        cases = [{"price_usd":p, "probability_pct":50, "name":str(p)} for p in (lower, higher)]
        target = (lower+higher)/2
        return {"value":target, "body":{"quote_usd":100, "quote_date":"2026-10-23",
            "scenario_calculation":dict(status="calculated", basis="weighted",
                                         cases=cases, weighted_usd=target)}}
    pair = dict(opus=item(80,200), astra=item(50,150))
    why = comparison(36,pair,False)["detail"]
    assert "+$25.00" in why[0] and "+$15.00" in why[0]
    assert "Opus +$50.00" in why[1] and "Astra +$25.00" in why[1]
    assert not comparison(12,pair,False)["detail"]
    assert not comparison(36,pair,True)["detail"]
    pair["astra"]["body"]["quote_date"] = "2026-10-22"
    assert not comparison(36,pair,False)["detail"]
    pair["astra"] = item(50,150)
    pair["astra"]["value"] = 101
    assert not comparison(36,pair,False)["detail"]
    pair["astra"] = item(50,150)
    pair["astra"]["body"]["scenario_calculation"]["basis"] = "discretionary"
    assert not comparison(36,pair,False)["detail"]


def test_margin_matched_multiple_explains_sales_and_omits_unverified_coordinates():
    from app.valuation_model.bridge import explain_gap

    samples = [dict(end=f"{year}-06-30", filed=f"{year}-07-31", date=f"{year}-08-01",
                    close=20, denominator=1e9, shares=1e9, ratio=20) for year in range(2019,2027)]
    method = dict(comparable_anchor=dict(samples=samples, multiple=20,
        source="Own post-filing closes at the historical mid-cycle margin"),
        price_date="2026-10-01", financial_end="2026-06-30", disagreement={"multiple":40,"dcf":10})
    norm = dict(sales=20e9, historical_margin=.1, applied_margin=.1)
    case = dict(multiple_type="P/E", multiple_eps=2, multiple_value=40, multiple_pe=20,
                cycle_income=1e9, normalized_pe=norm, dcf=dict(target_shares=1e9))
    check = explain_gap(method, {"base":case}, 30)
    assert check["sales_test"] == dict(equivalent_ps=2, last_sales=10e9, target_sales=20e9,
                                        flat_sales_value=20, flat_price_sales=15e9)
    gap = dict(dcf=10, multiple=40, check=check)
    result = house_gap(dict(scenarios={"base":gap}, method_disagreement=gap), {})
    assert "2.00× sales" in result["lead"] and "$15.00B" in result["detail"][0]
    method["financial_end"]="2026-09-30"
    assert "last_sales" not in explain_gap(method, {"base":case}, 30)["sales_test"]
    norm["applied_margin"]=.12
    assert "sales_test" not in explain_gap(method, {"base":case}, 30)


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
