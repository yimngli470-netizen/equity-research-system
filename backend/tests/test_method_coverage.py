from datetime import date, datetime, timezone, timedelta
from types import SimpleNamespace

import pytest

from app.forecast.model import _add_months
from app.kill_signals.service import list_signals, format_for_agent
from app.models.kill_signal import KillSignalEvaluation as Evaluation, TickerKillSignal as Signal
from app.portfolio.alerts import thesis_alerts
from app.pipeline.technical_coverage import selection
from app.valuation_model.economics import ValuationPolicy
from app.valuation_model.equity import equity_dcf
from app.valuation_model.funding import funded_share_path
from app.valuation_model.stress import conversion_history, stress_cash
from app.valuation_model.review import scenario_packet

AT = date(2026, 1, 1)
DUE = _add_months(AT, 12)
POLICY = ValuationPolicy(5, .025, .5, "test")


def test_separate_rotation_excludes_held_stale_and_special_and_limits_by_age():
    names = list("ABCDEFGH")
    dates = {s:(AT,AT,None) for s in names}
    dates.update(B=(AT,AT,AT), C=(AT,None,None), G=(AT,AT,AT-timedelta(days=28)), F=(None,AT,None))
    profiles = {s:"cycle" for s in names}
    profiles["D"]="bank"
    q, blocked = selection(names,{"A"},dates,profiles,AT)
    assert q == ["E","H","G"]
    assert set(blocked) == {"C","D","F"}


@pytest.mark.asyncio
async def test_only_an_ai_trigger_already_seen_at_creation_is_a_baseline(db):
    when = datetime(2026,1,2,tzinfo=timezone.utc)
    for i, ticker in enumerate(["INIT","AFTER"]):
        s = Signal(ticker=ticker, signal="Future quarters", source="judge", status="tripped",
                   created_at=when, tripped_on=AT)
        db.add(s)
        await db.flush()
        db.add(Evaluation(signal_id=s.id,ticker=ticker,period_end_date=AT, verdict="tripped",
                          as_of=when.date()+timedelta(days=i)))
    await db.flush()
    assert (await thesis_alerts(db,["INIT","AFTER"]))["tripped"] == ["AFTER"]
    active = (await list_signals(db,"INIT"))[0]
    assert active["status"] == "active" and active["tripped_on"] is None
    assert active["evaluation"]["verdict"] == "undetermined"
    assert "tripped/" not in (await format_for_agent(db,"INIT")).lower()
    assert (await list_signals(db,"AFTER"))[0]["status"] == "tripped"


@pytest.mark.parametrize("explicit", [False, True])
def test_dcf_tests_refund_repurchases_and_reject_failed_replication(explicit):
    q = [dict(q=i+1,end_approx=str(_add_months(AT,3*(i+1))),revenue=1000.,net_income=100.,
              operating_income=125., shares=100.,eps=1.) for i in range(12)]
    if explicit:
        for r in q:
            r.update(operating_cash_margin=.25,capex_margin=.15)
    funded,_=funded_share_path(q,100.,conversion=1.,reference_price=10.,stock_comp_ratio=.095)
    base=equity_dcf(funded,1.,.10,POLICY,AT,DUE,100.,reference_price=10.,stock_comp_ratio=.095)
    def go(anchor):
        return stress_cash(q,1.,.10,POLICY,AT,DUE,100.,10.,.095,None,0.,anchor,[])
    before = [r.copy() for r in q]
    table = go(base)
    a,b,c,d,e = table["tests"]
    assert b["target"] > a["target"] > c["target"]
    lo,hi = (e,d) if explicit else (d,e)
    assert lo["constrained_quarters"] and lo["end_shares"] > hi["end_shares"]
    assert q == before
    with pytest.raises(ValueError,match="replay"):
        go(dict(base, price_at_horizon=-1))
    assert "cash_stress" not in scenario_packet({}, {}, 10., 1)
    assert scenario_packet(dict(cash_stress=table),{},10.,1)["cash_stress"] == table


def test_cash_history_includes_losses_and_rejects_discontinuous_periods():
    rows=[SimpleNamespace(period_end_date=_add_months(AT,-3*i),net_income=10.,free_cash_flow=8.) for i in range(8)]
    rows[0].free_cash_flow = -4.
    rows[5].period_end_date = rows[4].period_end_date
    history=conversion_history(rows)
    assert len(history)==1 and history[0]["conversion"]==.50


def test_replay_from_saved_path_uses_opening_shares_and_never_overwrites_archive():
    from app.valuation_model.stress import saved_cash_test
    from copy import deepcopy
    q = [dict(q=i+1, end_approx=str(_add_months(AT,3*(i+1))),revenue=1000.,net_income=100.,
              operating_income=125., shares=99.-i,eps=1.) for i in range(12)]
    funded,_=funded_share_path(q,100.,conversion=1.,reference_price=10.,stock_comp_ratio=.095)
    base=equity_dcf(funded,1.,.10,POLICY,AT,DUE,100.,reference_price=10.,stock_comp_ratio=.095)
    case = dict(dcf=base, funded_quarters=funded, policy=POLICY.to_dict())
    pt = SimpleNamespace(price_at=10., as_of=AT, scenarios={"base":case})
    before = deepcopy(case)
    test = saved_cash_test(pt, {"target_date":str(DUE)})
    assert test["retrospective"] and case==before
    assert test["tests"][0]["target"]==base["price_at_horizon"]
    case["dcf"]["price_at_horizon"]+=.1
    assert saved_cash_test(pt, {"target_date":str(DUE)}) is None


def test_technical_projection_refuses_unverified_or_mixed_dates(tmp_path):
    import json
    from app.assessments.technical_studies import checked_snapshot, digest
    path = tmp_path/"dashboard.json"
    (tmp_path/"manifest.json").write_text("{}")
    anchor = dict(equity=100000)
    raw = dict(study="technical-011",head=digest({}), behind=False, verified="now",
               through="2026-12-11",control_review="2026-12-14",last=None,
               reviews=[],plain=anchor, methods=anchor, delta=0.)
    paper = dict(verified="now",through=raw["through"],forward=dict(ai=anchor),
                 reviews=[dict(review=raw["control_review"])])
    path.write_text(json.dumps(raw))
    assert checked_snapshot(tmp_path, paper,"technical-011") == raw
    for change in [dict(verified=None),dict(behind=True),dict(delta=1),dict(methods=dict(equity=1)),
                   dict(through="2026-12-10"),dict(head="different")]:
        path.write_text(json.dumps(dict(raw,**change)))
        with pytest.raises(ValueError):
            checked_snapshot(tmp_path,paper,"technical-011")


def test_exposure_and_cost_mismatch():
    from app.assessments.technical_studies import matches_balance
    account = dict(history=[dict(session="day",equity=95000,gross_fraction=.2)],
                   fees=2.,slippage=3.,positions={"A":{}},pending=[],trades=[])
    book = dict(equity=95000,curve=[["day",95000]],fees=2.,modeled_slippage=3.,
                pending=[],trades=[],holdings=["A"],closed_trades=0,max_drawdown=.05,mean_close_exposure=.2)
    assert matches_balance(book,account)
    for edit in [dict(max_drawdown=0),dict(mean_close_exposure=.21),dict(fees=0),dict(modeled_slippage=4)]:
        assert not matches_balance(dict(book,**edit),account)
