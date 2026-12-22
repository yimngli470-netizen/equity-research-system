from copy import deepcopy
from datetime import date
from types import SimpleNamespace

import pytest

from app.assessments.method_scores import score_methods
from app.assessments.performance import grade, summarize


DAY, ENTRY, DUE = date(2026, 12, 22), date(2026, 12, 23), date(2027, 12, 22)
SESSIONS = (DAY, ENTRY, DUE)
MODELS = {
    "MSFT": "msft-operating-1", "NOW": "now-cash-1", "NVDA": "nvda-operating-2",
    "AMZN": "amzn-segments-1", "GOOGL": "googl-operating-1",
}
BARS = {symbol: {DAY: (90, 90), ENTRY: (95, 95), DUE: (100, 100)} for symbol in MODELS}
BARS["SPY"] = {DAY: (500, 500), ENTRY: (510, 510), DUE: (540, 540)}


def _run(ticker="MSFT", key="run"):
    row = dict(key=key, ticker=ticker, day=DAY, legacy=False, author="house", status="published",
               target=104, target_day=DUE, reference=90, reference_day=DAY, rating="Hold")
    body = dict(status="ready", assignment=dict(profile="reinvestment", version=1, price_model=MODELS[ticker]),
                valuation_day=str(DAY), target_date=str(DUE), forecast_id=18,
                probabilities=dict(bear=.3, base=.5, bull=.2, source="judge"),
                scenarios={k: dict(multiple=v, blended=v, check_price=v+15, dcf=v-14, w_dcf=0)
                           for k, v in (("bear", 60), ("base", 100), ("bull", 180))},
                fundamental_value=dict(version="fundamental-1", status="ready", reconstructed=False,
                                       ticker=ticker, as_of=str(DAY), target_date=str(DUE), forecast_id=18, value=85))
    return row, body


def _scores(*runs, sessions=SESSIONS):
    return score_methods([r for r, _ in runs],
                         {r["key"]: (None, None, {"house": SimpleNamespace(body=b)}) for r, b in runs},
                         BARS, sessions)


@pytest.mark.parametrize("ticker", MODELS)
def test_separate_benchmark_shares_maturity_without_changing_the_official_score(ticker):
    row, body = _run(ticker)
    original = deepcopy(body)
    pending = _scores((row, body), sessions=SESSIONS[:2])
    assert row["fundamental_estimate"] == dict(method="Fundamental base", price=85, error=None, hit=None)
    assert all(s["graded"] == 0 for s in pending)

    row.update(grade(row, BARS[ticker], BARS["SPY"], SESSIONS, 12))
    official = summarize([row])
    scores = _scores((row, body))
    benchmark, = [s for s in scores if s.get("benchmark")]
    assert not (benchmark["weighted"] or benchmark["paired"] or benchmark["issued"])
    assert benchmark["method"] == "Fundamental base" and benchmark["vintage"] == "fundamental-1"
    assert benchmark["total"] == benchmark["graded"] == 1 and benchmark["hits"] == 0
    assert benchmark["mae"] == pytest.approx(.15)
    assert row["fundamental_estimate"]["error"] == pytest.approx(-.15)
    assert row["target"] == 104 and row["target_hit"] and body == original
    assert summarize([row]) == official
    if ticker in {"MSFT", "NOW", "NVDA"}:
        assert [s["weighted"] for s in scores if not s.get("benchmark")] == [True] * 3
        assert [m["price"] for m in row["method_estimates"]] == [104, 119, 90]
    else:
        assert "method_estimates" not in row
        assert [s["method"] for s in scores if s["paired"]] == ["DCF", "P/E"]


def test_no_backfill_or_carryover_across_runs_and_no_grading_with_changed_price_basis():
    old, archived = _run(key="old")
    archived.pop("fundamental_value")
    row, body = _run()
    row["reference"] = 45
    scores = _scores((old, archived), (row, body))
    benchmark, = [s for s in scores if s.get("benchmark")]
    assert benchmark["total"] == 1 and not benchmark["graded"]
    assert "fundamental_estimate" not in old
    assert row["fundamental_estimate"]["hit"] is None
    body["fundamental_value"]["reconstructed"] = True
    assert len(_scores((row, body))) == 3
    assert "fundamental_estimate" not in row


@pytest.mark.parametrize("changes", [
    {"status": "review_required"}, {"version": "unknown"}, {"ticker": "NOW"},
    {"reconstructed": None}, {"reconstructed": 0}, {"as_of": str(ENTRY)}, {"target_date": str(ENTRY)},
    {"forecast_id": 19}, {"forecast_id": None}, {"value": 0}, {"value": -10},
    {"value": None}, {"value": True}, {"value": float("nan")}, {"value": float("inf")},
])
def test_unusable_benchmark_does_not_affect_weighted_legs(changes):
    row, body = _run()
    body["fundamental_value"].update(changes)
    assert len(_scores((row, body))) == 3
    assert "fundamental_estimate" not in row


@pytest.mark.parametrize("changes", [
    {"status": "review_required"}, {"valuation_day": str(ENTRY)}, {"target_date": None},
    {"assignment": {"price_model": "googl-operating-1"}}, {"forecast_id": None},
    {"reconciliation": {"findings": [{"level": "block"}]}}, {"method_disagreement": True},
])
def test_exclude_missing_or_conflicting_publication(changes):
    row, body = _run("AMZN")
    body.update(changes)
    assert not any(s.get("benchmark") for s in _scores((row, body)))
    assert "fundamental_estimate" not in row


@pytest.mark.parametrize("changes", [
    {"deferred": True}, {"day": ENTRY}, {"target_day": None}, {"target": None},
    {"status": "failed"}, {"legacy": True}, {"author": "astra"},
])
def test_requires_same_day_published_house_target(changes):
    row, body = _run("GOOGL")
    row.update(changes)
    assert not any(s.get("benchmark") for s in _scores((row, body)))
    assert "fundamental_estimate" not in row
