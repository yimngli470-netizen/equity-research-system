from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.assessments.entry_explanations import coverage_preview, readiness
from app.assessments.entry_study import classification
from app.models.stock import Stock
from app.assessments.history import begin_run
from uuid import uuid4

NOW = datetime(2026,12,18,2,tzinfo=timezone.utc)  # 9 p.m. on the 17th in NY
DAY = date(2026,12,17)


def report(ticker, **updates):
    fields = dict(ticker=ticker, id=ticker, run_id=ticker, as_of=DAY, run_created=NOW,
                  run_recorded=NOW, event_at=NOW, recorded_at=NOW, status="published", verdict="BUY",
                  body=dict(judge_leaning="bull", status="ready", valuation_day=str(DAY),
                            price_date=str(DAY), price_at=30, targets=[dict(usd=47, date="2027-12-17")],
                            reconciliation={"measures":{"weighted_target":47}},
                            report_markdown="Investment view (1–3 years). Example"))
    return SimpleNamespace(**dict(fields, **updates))


def test_only_eligible_reports_are_counted_once_without_backdating():
    rows = [report("BUY"),report("WAIT",verdict="HOLD"),
            report("GAP",body={"method_disagreement":{"message":"disagree"}}),
            report("FAIL",status="failed",body={"error":"No data"}),
            report("CAP",body={"issues":["Operating funding gap through 2027"]}),
            report("SBC",body={"issues":["At least four quarters of stock-compensation required"]}),
            report("OLD",as_of=date(2026,12,1),event_at=None,recorded_at=None)]
    names = [r.ticker for r in rows]+["ABSENT","SPEC"]
    assert all(classification(rows,DAY,s)["group"]=="missing" for s in names)
    result=readiness(rows,names,NOW,{"SPEC"})
    assert result["cutoff"]=="2026-12-18"
    assert (result["eligible"],result["qualified"],result["total"])==(1,2,9)
    assert result["groups"]==dict(buy=["BUY"], **{"pass":["WAIT"]}, failed=["FAIL"],
        uncovered=["ABSENT","OLD"], specialist=["SPEC"], methods=["GAP"], funding=["CAP"],compensation=["SBC"])
    assert all(classification(rows,DAY,s)["group"]=="missing" for s in names)


@pytest.mark.parametrize("dcf,check,expected", [(20,45,"split"),(40,60,"above"),(10,20,"below"),
                                               (30,50,None),(None,50,None)])
def test_direction_is_context_only_and_needs_matching_dated_base_prices(dcf, check, expected):
    r = report("ABC")
    base = dict(dcf=dcf, multiple=check)
    r.body.update(method_disagreement=dict(base), scenarios={"base":base}, target_date="2027-12-17")

    def sides():
        p = readiness([r], ["ABC"], NOW)
        assert p["groups"] == {"methods":["ABC"]}
        assert p["qualified"] == p["eligible"] == 0
        return p["relative_to_quote"]

    assert sides() == ({expected:["ABC"]} if expected else {})
    r.body["price_date"] = "2026-12-03"
    assert sides() == {}
    r.body["price_date"] = str(DAY)
    r.body["target_date"] = "2029-12-17"
    assert sides() == {}
    r.body["target_date"] = "2027-12-17"
    r.body["method_disagreement"]["multiple"] = 999
    assert sides() == {}


def test_unknown_newer_report_does_not_resurrect_earlier_buy():
    t=NOW-timedelta(minutes=2)
    old=report("A", run_created=t, run_recorded=t, event_at=t,recorded_at=t)
    later=report("A",run_id="new",recorded_at=NOW+timedelta(seconds=3))
    assert readiness([old,later],["A"],NOW)["groups"]=={"pending":["A"]}
    later.run_created=NOW+timedelta(seconds=1)
    assert readiness([old,later],["A"],NOW)["groups"]=={"buy":["A"]}
    with pytest.raises(ValueError):
        readiness([old],["A"],NOW.replace(tzinfo=None))


@pytest.mark.asyncio
async def test_pending_run_in_db_kept_without_creating_any_report(db, monkeypatch):
    from app.assessments import entry_explanations
    monkeypatch.setattr(entry_explanations, "LINKED_HOUSE_SINCE", date(2000,1,1))
    db.add(Stock(ticker="XYZ",name="Example"))
    await db.commit()
    await begin_run(db,"XYZ",uuid4())
    await db.commit()
    result=await coverage_preview(db,{"XYZ":{}, "OTHER":{}})
    assert result["qualified"]==0 and result["total"]==2
    assert "OTHER" in result["groups"]["uncovered"]
    assert result["groups"]["pending"] == ["XYZ"]
