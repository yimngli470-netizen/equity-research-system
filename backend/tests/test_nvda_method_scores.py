from copy import deepcopy
from datetime import date
from types import SimpleNamespace

import pytest

from app.assessments.method_scores import score_methods


DAY = date(2026, 12, 21)
ENTRY = date(2026, 12, 22)
DUE = date(2027, 12, 21)
BARS = {ticker: {DAY: (90, 90), ENTRY: (95, 95), DUE: (100, 100)} for ticker in ("NVDA", "NOW", "MSFT", "GOOGL", "ETN", "AMAT")}
BARS["SPY"] = {DAY: (500, 500), ENTRY: (510, 510), DUE: (540, 540)}


def _run(key="r"):
    row = dict(key=key, ticker="NVDA", author="house", status="published", day=DAY,
               target=104, target_day=DUE, reference=90, reference_day=DAY)
    body = dict(status="ready", assignment=dict(profile="structural", version=2, price_model="nvda-operating-2"),
                probabilities=dict(bear=.3, base=.5, bull=.2, source="judge"), target_date=DUE.isoformat(),
                scenarios={name: dict(w_dcf=0, multiple=value, blended=value, check_price=value+15, dcf=value-14)
                           for name, value in (("bear", 60), ("base", 100), ("bull", 180))})
    return row, body


def _score(*runs, sessions=(DAY, ENTRY, DUE)):
    return score_methods([r for r, _ in runs], {r["key"]: (None, None, {"house": SimpleNamespace(body=b)})
                                               for r, b in runs}, BARS, sessions)


@pytest.mark.parametrize("ticker,model,primary,check", [
    ("NVDA", "nvda-operating-2", "Operating P/E", "EV / gross profit"),
    ("ETN", "etn-cycle-2", "Price / operating cash flow", "EV / gross profit"),
    ("ETN", "etn-cash-1", "Price / operating cash flow", "EV / gross profit"),
    ("AMAT", "amat-equipment-1", "Equipment price / sales", "Equipment EV / operating income"),
    ("GOOGL", "googl-operating-1", "Price / operating cash flow", "EV / EBITDA"),
    ("MSFT", "msft-operating-1", "Operating P/E", "EV / gross profit"),
    ("NOW", "now-cash-1", "EV / gross profit", "P / operating cash flow"),
])
def test_frozen_prices_scored_once_at_the_original_maturity(ticker, model, primary, check):
    row, body = _run()
    row["ticker"] = ticker
    body["assignment"]["price_model"] = model
    if ticker == "GOOGL":
        body["assignment"]["cash_policy"] = "2026q3-calendar-v2"
    original = deepcopy(body)
    pending = _score((row, body), sessions=(DAY, ENTRY))
    assert [s["method"] for s in pending] == [primary, check, "DCF"]
    assert all(s["vintage"] == model for s in pending)
    assert all(s["total"] == 1 and not s["graded"] and s["weighted"] for s in pending)
    assert [e["method"] for e in row["method_estimates"]] == [primary, check, "DCF"]
    assert [e["price"] for e in row["method_estimates"]] == [104, 119, 90]
    assert all(e["error"] is None and e["hit"] is None for e in row["method_estimates"])
    settled = {s["method"]: s for s in _score((row, body))}
    for k, error, hits in ((primary, .04, 1), (check, .19, 0), ("DCF", .10, 1)):
        assert settled[k]["mae"] == pytest.approx(error)
        assert settled[k]["hits"] == hits and settled[k]["graded"] == 1
    assert row["method_estimates"][2]["error"] == pytest.approx(-.1)
    assert body == original and row["target"] == 104
    row["reference"] = 40
    assert all(not s["graded"] for s in _score((row, body)))


def test_model_must_belong_to_issuer_and_older_runs_keep_base_legs():
    row, body = _run()
    row["ticker"] = "NOW"
    body["assignment"] = dict(profile="subscription", version=1, price_model="msft-operating-1")
    assert not _score((row, body)) and "method_estimates" not in row
    del body["assignment"]["price_model"]
    body["scenarios"] = {"base": dict(dcf=81, multiple_ps=3, multiple=125)}
    scores = _score((row, body))
    assert [s["method"] for s in scores] == ["DCF", "P/S"]
    assert all(not s["weighted"] for s in scores) and "method_estimates" not in row


def test_exclude_incomplete_or_unreconciled_cases():
    for defect in ["weight", "missing", "blend", "target", "review", "block", "different_date"]:
        row, body = _run()
        if defect == "weight":
            body["probabilities"]["base"] = .4
        elif defect == "missing":
            body["scenarios"]["bear"].pop("check_price")
        elif defect == "blend":
            body["scenarios"]["base"]["w_dcf"] = .5
        elif defect == "target":
            row["target"] += 1
        elif defect == "review":
            body["status"] = "review_required"
        elif defect == "block":
            body["reconciliation"] = {"findings": [{"level": "block"}]}
        else:
            row["target_day"] = ENTRY
        assert not _score((row, body)) and "method_estimates" not in row


def test_prior_version_and_same_day_rerun_stay_separate():
    old, body = _run("previous")
    body["assignment"] = dict(profile="structural", version=2, check_policy="nvda-forward-operating-v1")
    body["scenarios"] = {"base": dict(dcf=81, multiple=125)}
    row, fresh = _run()
    row["deferred"] = True
    rows = _score((row, fresh), (old, body))
    assert len(rows) == 5
    assert all(s["total"] == 1 for s in rows)
    assert {s["vintage"] for s in rows} == {"nvda-forward-operating-v1", "nvda-operating-2"}
    assert all(not s["issued"] for s in rows if s["weighted"])
    assert "method_estimates" not in old and len(row["method_estimates"]) == 3
