from datetime import date
from types import SimpleNamespace as Obj
import pytest

from app.forecast.assumptions import resolve_citations
from app.forecast.filed_quarter import match
from app.forecast.model import _add_months
from app.reconciliation.audit import Audit
from app.reconciliation.forecast import anchors
from app.reconciliation.valuation import cash_flows
from app.valuation_model.economics import ValuationPolicy, window_total
from app.valuation_model.equity import equity_dcf
from app.valuation_model.funding import funded_share_path
from app.valuation_model.review import check_review
from app.valuation_model.trials import Pair, Trial, trial_view

DAY = date(2026, 12, 14)
QUARTER = date(2026, 9, 30)
RELEASE = """CONSOLIDATED STATEMENTS OF OPERATIONS (In millions, except per share amounts)
(Unaudited) 4th Qtr. 3rd Qtr. 4th Qtr. Year Ended September 30, 2026 June 30, 2026
September 30, 2025 September 30, 2026 September 30, 2025 Revenue $ 1,000 $ 990 $ 900 $ 4,000 $ 3,600
Operating expenses 500 500 Net income $ 202 $ 190 $ 170 $ 700 $ 600
Earnings per share Basic $ 2.02 $ 1.90 $ 1.70 $ 7.00 $ 6.00 Diluted 2.00 1.88 1.68 6.93 5.94
Number of shares used in per share calculations Basic 100 100 100 100 100 Diluted 101 101 101 101 101"""


def source(text=RELEASE, original=100e6):
    row = Obj(source="edgar", filed_date=date(2026, 10, 29), period_end_date=QUARTER,
              net_income=202e6, revenue=1e9, shares_outstanding=original, period="Q4 FY2026", eps=None)
    doc = Obj(content=text, date=date(2026, 10, 23), source_url="https://www.sec.gov/Archives/edgar/data/1/q4.htm")
    return match(row, doc, DAY)


def test_only_matched_diluted_quarter_can_raise_share_floor():
    bridge = source()
    assert bridge["eps"] == 2.0 and bridge["shares"] == 101e6
    assert source(original=103e6)["shares"] == 103e6
    alternate = RELEASE.replace("4th Qtr. 3rd Qtr. 4th Qtr. Year Ended", "").replace(
        "OPERATIONS", "OPERATIONS Three Months Ended Twelve Months Ended").replace(
        "Number of shares used in per share calculations", "Weighted average number of shares:").replace(
        "Diluted 2.00", "Diluted $ 2.00")
    assert source(alternate)["diluted"] == 101e6
    assert source(RELEASE + " " + RELEASE) is None
    rows = [dict(period_end_date=QUARTER, revenue=1e9, net_income=202e6, shares_outstanding=100e6)]
    history = [dict(end=str(_add_months(QUARTER, -3*i)), revenue=1e9, eps=2., shares=101e6) for i in (3,2,1,0)]
    audit = Audit()
    anchors(audit, history, rows, DAY, bridge)
    assert not audit.findings and audit.measures["filed_quarter"] == bridge
    for change in ({"released": "invalid"}, {"filed": None}, {"eps": None},
                   {"original_shares": 99e6}, {"shares": 100e6}):
        invalid = Audit()
        anchors(invalid, history, rows, DAY, bridge | change)
        assert any(item["level"] == "block" for item in invalid.findings)
    history[-1]["shares"] = 100e6
    anchors(audit, history, rows, DAY, bridge)
    assert audit.findings[0]["level"] == "block"


@pytest.mark.parametrize("old,new", [("September 30, 2026", "September 29, 2026"), ("In millions", "In thousands"),
                                     ("4th Qtr.", "Year"), ("1,000", "1,001"), ("202 $", "203 $"),
                                     ("Diluted 2.00", "Diluted 2.05"), ("Diluted 101", "Diluted 104"),
                                     ("Net income", "Non-GAAP Net income")])
def test_bad_source_not_used(old, new):
    assert source(RELEASE.replace(old, new)) is None


def test_commentary_has_no_citation_authority():
    packet = {"G1": {"source":"issuer","date":"2026-01-01","passages":{"P1":"outlook"}}}
    row = dict(source_id="G1", passage_ids=["P1"], application="No margin guidance")
    note = dict(row, passage_ids=[], application="Additional comment")
    verified, extra = resolve_citations([note, row], packet)
    assert verified[0]["quotes"] == ["outlook"] and extra == ["Additional comment"]
    for rows in [[note], [row,dict(note,source_id="G2")], [row,dict(note,passage_ids=["P2"])]]:
        with pytest.raises(ValueError):
            resolve_citations(rows, packet)


def budget(limit=100., recover=True):
    raw = [dict(end_approx=str(_add_months(QUARTER, 3*i)), net_income=100., revenue=1000.,
                eps=1., shares=100., operating_cash_margin=.25, capex_margin=.27 if i <= 4 or not recover else .15)
           for i in range(1,13)]
    return funded_share_path(raw,100.,conversion=1.,reference_price=20.,stock_comp_ratio=.01,reserve_limit=limit)


def test_restricted_liquidity_bridge_no_buybacks_from_draw_and_replayed():
    funded, changes = budget()
    assert funded[3]["reserve_drawn"] == pytest.approx(80.)
    assert funded[4]["reserve_change"] == pytest.approx(-80.)
    assert all(x["funded_repurchase"] < .0001 for x in changes[:4])
    due = _add_months(DAY,12)
    dcf = equity_dcf(funded,1.,.10,ValuationPolicy(6,.025,1.,"fixture"),DAY,due,100.,
                     reference_price=20., stock_comp_ratio=.01)
    case = dict(funded_quarters=funded, dcf=dcf, eps_at_horizon=window_total(funded,due,_add_months(due,12),"eps"),
                valuation_inputs=dict(operating_cash_margin=[.25]*3,capex_margin=[.27,.15,.15]),
                operating_reserve=dict(period=str(QUARTER),filed="2026-10-25",limit=100.,cash=1000.,peak=80.))
    cases = {k:case for k in ("bear","base","bull")}
    audit = Audit()
    cash_flows(audit,cases,DAY,due)
    assert not audit.findings
    funded[1]["reserve_change"] += 1
    cash_flows(audit,cases,DAY,due)
    assert any(f["code"]=="reserve" and f["level"]=="block" for f in audit.findings)
    assert "cash" in check_review({},dict(cases=cases,reserve_tests={"bear":1}))
    with pytest.raises(ValueError,match="funding gap"):
        budget(limit=30.)
    with pytest.raises(ValueError,match="final cash"):
        budget(limit=1000.,recover=False)
    assert "ordered" in check_review({},dict(cases={k:{"target":i} for k,i in zip(cases,[2,1,3])}))


def test_trials_expire_and_do_not_allow_changed_earnings():
    t = Trial(ticker="XYZ",profile="cycle",calculated=DAY,statement=QUARTER,close_day=DAY,
              close=30.,due=_add_months(DAY,12),reserve_peak=0.,audit_digest="a"*64,
              cases={k:Pair(dcf=i,pe=i*10.,multiple=10.,eps=i,duration=5,margins=[.2])
                     for k,i in zip(["bear","base","bull"],[1,2,3])})
    assert trial_view(t,DAY,QUARTER,QUARTER)["role"] == "sensitivity_only"
    assert trial_view(t,DAY,DAY,QUARTER) is None
    assert trial_view(t,DAY,QUARTER,DAY) is None
    import hashlib
    import json
    from app.valuation_model.trials import backed_by_calculation
    raw = json.dumps(dict(price_at=t.close, price_target=None, method=dict(
        status="review_required", assignment={"profile":t.profile}, price_date=str(DAY),
        financial_end=str(QUARTER), target_date=str(t.due),
        reconciliation=dict(measures=dict(dcf_paths=3), findings=[])), scenarios={
            k:dict(valuation_inputs={"sustainable_net_margin":.2}, dcf=dict(price_at_horizon=v.dcf,
            maturity_year=v.duration), multiple_value=v.pe, multiple_eps=v.eps, multiple_pe=v.multiple)
            for k,v in t.cases.items()})).encode()
    t.audit_digest = hashlib.sha256(raw).hexdigest()
    assert backed_by_calculation(t, raw)
    assert not backed_by_calculation(t, raw + b" ")
    t.cases["base"].dcf = 1.7
    assert not backed_by_calculation(t, raw)
    t.cases["base"].eps = 8
    assert trial_view(t,DAY,QUARTER,QUARTER) is None
