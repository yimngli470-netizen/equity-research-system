from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.assessments.entry_study import classification, compare, FIRST

BOUNDARY = datetime(2026, 12, 14, 5, tzinfo=timezone.utc)  # midnight in New York
NIGHT = BOUNDARY - timedelta(seconds=1)


def prior(**kwargs):
    values = dict(run_created=NIGHT, run_recorded=NIGHT, event_at=NIGHT, recorded_at=NIGHT,
                  as_of=date(2026,12,11), ticker="ABC", status="published", verdict="BUY", run_id="r", id="1",
                  body={"price_at":50, "valuation_day":"2026-12-11", "price_date":"2026-12-10",
                        "status":"ready","targets":[{"usd":70,"date":"2027-12-11"}],
                        "reconciliation":{"measures":{"weighted_target":70},"findings":[]},
                        "judge_leaning":"bull","report_markdown":"Investment view (1–3 years). Example"})
    return SimpleNamespace(**{**values,**kwargs})


def test_before_midnight_only_and_no_success_substitution():
    assert classification([prior()],FIRST,"ABC")["group"] == "kept"
    for field in ["run_recorded","recorded_at","event_at","run_created"]:
        assert classification([prior(**{field:BOUNDARY})],FIRST,"ABC")["group"] == "missing"
    assert classification([prior()],FIRST,"OTHER")["group"] == "missing"
    assert classification([prior(),prior(id="2",status="failed")],FIRST,"ABC")["group"] == "missing"
    assert classification([prior(as_of=date(2026,11,8))],FIRST,"ABC")["group"] == "missing"
    assert classification([prior(verdict="HOLD")],FIRST,"ABC")["group"] == "skipped"
    for edit in [{"targets":[]},{"method_disagreement":True},{"status":"review_required"},
                 {"reconciliation":{"measures":{"weighted_target":69}}},
                 {"reconciliation":{"measures":{"weighted_target":70},"findings":[{"level":"block"}]}}]:
        r = prior()
        r.body.update(edit)
        assert classification([r],FIRST,"ABC")["group"] == "missing"


def test_exact_net_cost_comparison_separates_uncovered_open_and_unfilled_calls():
    paper = dict(verified="2026-12-16", first=str(FIRST), through="2026-12-15",
                 reviews=[dict(review=str(FIRST),session="2026-12-11",status="accepted",
                               decisions=[dict(symbol=t,action="buy") for t in ["ABC","B","C","OPEN"]])],
                 forward={"ai":dict(closed_trades=3,realized_pnl=-1.5,
                         trades=[dict(symbol=t,entry_session=str(FIRST),exit_session="2026-12-15",
                                      signal_session="2026-12-11",net_pnl=net)
                                 for t,net in zip(["ABC","B","C"],[2,-5,1.5])])})
    before = deepcopy(paper)
    study = compare(paper,[prior(),prior(ticker="B",verdict="HOLD")])
    assert study["closed"] == 3 and study["filtered"] == 2 and study["difference"] == 3.5
    assert study["groups"]["missing"] == dict(n=1,net=1.5,wins=1)
    assert len(study["calls"]) == 4 and "pnl" not in study["calls"][-1]
    assert paper == before
    paper["forward"]["ai"]["realized_pnl"] = 0.
    with pytest.raises(ValueError,match="reconcile"):
        compare(paper,[])
    paper["reviews"][0]["status"] = "rejected"
    with pytest.raises(ValueError, match="Unmatched"):
        compare(paper,[])


def test_coverage_uses_cutoff_and_deferrals_are_uncovered():
    from app.assessments.entry_study import coverage
    from app.decision.presentation import EPS_DEFERRAL
    waiting = prior(ticker="DEF", verdict="HOLD")
    waiting.body["report_markdown"] = EPS_DEFERRAL
    assert classification([waiting], FIRST, "DEF")["group"] == "missing"
    conflict = prior()
    conflict.body["judge_leaning"] = "bear"
    assert classification([conflict], FIRST, "ABC")["group"] == "missing"
    reviews = [prior(), prior(ticker="B", verdict="HOLD"), waiting, prior(ticker="C", recorded_at=BOUNDARY)]
    observed = coverage({"reviews":[]}, reviews, {"ABC","B","C","DEF","E"})
    assert observed == dict(day=str(FIRST), universe=5, supported=2, kept=1)
    assert coverage({"reviews":[{"review":"2026-12-15"}]}, reviews, {"C"})["kept"] == 1


def test_newer_incomplete_review_cannot_resurrect_a_buy():
    from datetime import timedelta
    t = BOUNDARY - timedelta(seconds=1)
    for issued in (None, BOUNDARY):
        pending = prior(run_created=t,run_recorded=t,run_id="recent", event_at=issued, recorded_at=issued)
        result = classification([prior(run_created=t-timedelta(seconds=5)), pending], FIRST, "ABC")
        assert result["group"] == "missing" and "incomplete" in result["reason"]
