"""Audit a quarterly comparison embedded in discussion of other metrics."""
from copy import deepcopy
import pytest
from app.measurement.adjusted_eps import IssuerEps, recheck_saved_judge, unsupported_claims

TABLE = ("Three Months Ended Nine Months Ended September 30, 2026 September 30, 2025 "
         "September 30, 2026 September 30, 2025 "
         "Non-GAAP net income per share - basic (2) $1.00 $0.96 $2.88 $2.59 "
         "Non-GAAP net income per share - diluted (2)(3) $1.00 $0.95 $2.87 $2.57")
FACTS = IssuerEps("issuer-exhibit", "2026-10-28", (TABLE,))
PAIR = "Non-GAAP diluted EPS grew to $1.00 from $0.95 on 20.5% revenue growth, with interest rising."
RATE = "Subscription gross margin dropped 300bp, adjusted EPS grew just 5.3% on 20.5% revenue growth."
EXPENSE = ("Q4 cRPO guidance eased, gross margin fell 300bp to 80%, and non-GAAP diluted EPS "
           "rose only to $1.00 from $0.95 because interest expense went from $6M to $81M.")


def test_require_same_filing_and_independent_proof_of_diluted_pair():
    original = dict(adjusted_eps_review_required=True, unsupported_adjusted_eps_claims=[RATE, EXPENSE, PAIR])
    before = deepcopy(original)
    assert recheck_saved_judge(original, dict(adjusted_eps="other"), FACTS) is original
    checked = recheck_saved_judge(original, dict(adjusted_eps=FACTS.marker()), FACTS)
    assert original == before and not checked["adjusted_eps_review_required"]
    assert [m["issuer_quote"] for m in checked["adjusted_eps_table_matches"]] == [TABLE]*3
    assert unsupported_claims([RATE], [], FACTS) == [RATE]
    assert unsupported_claims([PAIR], [], IssuerEps("issuer", "2025-10-28", (TABLE,))) == [PAIR]
    assert unsupported_claims([PAIR + " Adjusted EPS grew 60%"], [], FACTS) == ["Adjusted EPS grew 60%"]
    assert unsupported_claims([RATE, PAIR], [], IssuerEps("issuer", "2026-10-28", (
        TABLE, TABLE.replace("September", "June")))) == [RATE, PAIR]


@pytest.mark.parametrize("wrong", [
    RATE.replace("5.3%", "5.4%"), RATE.replace("5.3%", "20.5%"),
    PAIR.replace("0.95", "0.96"), PAIR.replace("1.00", "2.87").replace("0.95", "2.57"),
    "Q2 " + PAIR, "Annual " + PAIR, "Forecast " + PAIR,
    PAIR.replace("diluted", "basic"), PAIR.replace("grew", "fell"),
    PAIR.rstrip(".") + " and adjusted EPS grew 60%", PAIR.rstrip(".") + " excluding stock compensation.",
    EXPENSE.replace("0.95", "0.94"), EXPENSE.replace("from $0.95", "from $0.95 sequentially"),
])
def test_reject_wrong_or_ambiguous_basis(wrong):
    assert unsupported_claims([wrong, PAIR], [], FACTS) == [wrong]


async def test_scorecard_notes_same_day_confirmation_without_regrading():
    from datetime import datetime, timedelta
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from app.assessments.performance import _show_eps_rechecks

    at = datetime(2026, 12, 21, 13)
    day = at.date()
    report = SimpleNamespace(id="old", event_at=at, verdict="HOLD", body=dict(
        judge_leaning="neutral", valuation_day=str(day), status="ready",
        probabilities={"base":1.}, targets=[{"date":"2027-12-21", "usd":100}]))
    judge = dict(adjusted_eps_review_required=True, reviewed_scenarios={"forecast_id":1})
    decision = SimpleNamespace(date=day, created_at=at+timedelta(seconds=1), final_signal="HOLD",
                               judge_leaning="neutral", reasoning="Investment view (1–3 years). Wait.")
    pt = SimpleNamespace(as_of=day, method=dict(scenario_packet={"forecast_id":1},
                         status="ready", target_date="2027-12-21"), probabilities={"base":1.}, price_target=100)
    db = SimpleNamespace(execute=AsyncMock(return_value=[("old", judge, decision, pt)]))
    groups = {"run": (None, {}, {"house":report})}
    original = dict(key="run", house_view={"review":"adjusted_eps"}, target=100, deferred=True)
    row = deepcopy(original)
    await _show_eps_rechecks(db, [row], groups, decision.created_at)
    assert row == dict(original, eps_hold_confirmed=True)
    pt.price_target = 110
    row = deepcopy(original)
    await _show_eps_rechecks(db, [row], groups, decision.created_at)
    assert row == original
