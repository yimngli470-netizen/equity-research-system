"""Pinned-evidence replay for legacy EPS deferrals. No new research or publication."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.assessments.eps_recheck import _proof, _replay, review_hold
from app.decision.presentation import EPS_DEFERRAL
from app.measurement.adjusted_eps import IssuerEps, extract_issuer_eps

STAMP = datetime(2026, 12, 16, 17, tzinfo=timezone.utc)
DAY = STAMP.date()
TABLE = ("Three Months Ended Nine Months Ended September 30, 2026 June 30, 2026 "
         "September 30, 2025 September 30, 2026 September 30, 2025 "
         "Non-GAAP net income per share - diluted $ 3.00 $ 2.80 $ 2.40 $ 8.30 $ 6.40")
URL = "https://example.com/release"
FACTS = IssuerEps(URL, "2026-11-02", (TABLE,), extract_issuer_eps(TABLE, URL, "2026-11-02").facts)
CLAIM = "Non-GAAP diluted EPS of $2.40 (Q3 2025) versus $3.00 (Q3 2026), growth of 25%."
BASIS = ("Beginning this year our non-GAAP measures no longer exclude share-based compensation. "
         "The historical non-GAAP financial information has been updated to include stock-based compensation. "
         "Full Year Fiscal 2027 Guidance GAAP Non-GAAP FY27 Change FY27 Change "
         "Diluted Earnings Per Share $7.00 to $8.00 7% to 9% $9.00 to $9.50 12% to 18%")
RECAST = ("FY26's $12.50 non-GAAP EPS is not comparable to the FY27 $9.00-$9.50 guide "
          "because compensation is now included.")


def legacy(claim=CLAIM):
    return dict(adjusted_eps_review_required=True, unsupported_adjusted_eps_claims=[claim],
                decisive_factors=[claim])


def bundle():
    flags = [dict(level="critical", category="momentum", rule="severe_decline_12m", message="Wait")]
    packet = dict(forecast_id=12, price=50., price_date="2026-12-15")
    target = dict(as_of=str(DAY), price_at=50., price_target=65., upside=.3,
                  method=dict(status="ready", scenario_packet=packet,
                              reconciliation=dict(measures=dict(weighted_target=65.))))
    judge = legacy() | dict(leaning="bull", conviction=.63, reviewed_scenarios=packet,
                            investment_action=dict(entry="eligible"))
    fp = dict(scenario_packet=packet, adjusted_eps=FACTS.marker())
    body = dict(valuation_day=str(DAY), report_markdown=EPS_DEFERRAL, status="ready", risk_flags=flags,
                judge_leaning="bull", price_at=packet["price"], price_date=packet["price_date"], forecast_id=12)
    original = SimpleNamespace(ticker="XYZ", created_at=STAMP-timedelta(minutes=1), run_date=DAY,
                               report=deepcopy(judge), input_fingerprint=fp)
    report = SimpleNamespace(author="house", status="published", verdict="HOLD", body=body,
                             evidence_id="x", event_at=STAMP)
    decision = SimpleNamespace(ticker="XYZ", date=DAY, created_at=STAMP, raw_signal="HOLD", confidence="low",
                               final_signal="HOLD", reasoning=EPS_DEFERRAL, risk_flags=deepcopy(flags),
                               judge_leaning="bull", judge_conviction=.63)
    saved = dict(valuation=target, judge=judge, decision=deepcopy(body))
    return report, judge, DAY, original, decision, saved, FACTS


async def test_matching_published_hold_requires_an_independent_gate(monkeypatch):
    report, judge, day, original, decision, saved, facts = bundle()
    objects = report, judge, original, decision, saved
    baseline = deepcopy(objects)
    db = SimpleNamespace(scalar=AsyncMock(side_effect=[original, decision]),
                         get=AsyncMock(return_value=SimpleNamespace(payload=saved)))
    monkeypatch.setattr("app.assessments.eps_recheck.latest_issuer_eps", AsyncMock(return_value=facts))
    view = await review_hold(db, "XYZ", report, judge, day)
    assert view["label"] == "Hold" and view["entry"] == "Wait"
    assert view["ownership"] == "Positive" and view["eps_url"] == URL
    assert "Q3 2026" in view["eps_explanation"] and "price decline" in view["eps_explanation"]
    assert objects == baseline
    for r in (report.body, saved["decision"]):
        r["risk_flags"] = []
    decision.risk_flags = []
    assert _replay(report, judge, DAY, original, decision, saved, facts) is None  # Would have bought.


@pytest.mark.parametrize("mutation", [
    lambda args: args[0].body.update(method_disagreement={"size": .6}),
    lambda args: args[3].input_fingerprint.update(adjusted_eps="changed"),
    lambda args: args[3].input_fingerprint.update(scenario_packet={"forecast_id": 9}),
    lambda args: args[3].report.update(conviction=.11),
    lambda args: setattr(args[4], "created_at", STAMP+timedelta(seconds=1)),
    lambda args: setattr(args[4], "risk_flags", []),
    lambda args: args[5]["valuation"]["method"].update(disagreement={"test": True}),
    lambda args: args[5]["valuation"]["method"].update(reconciliation={"findings": [{"level":"block"}]}),
    lambda args: args[5]["valuation"].update(as_of="2026-12-15"),
])
def test_superseded_inputs_and_competing_deferrals_stay_closed(mutation):
    args = bundle()
    mutation(args)
    assert _replay(*args) is None


def test_unpriced_wait_cannot_imply_a_purchase():
    report, judge, day, original, decision, saved, facts = bundle()
    for doc in (original.report, judge):
        doc["investment_action"] = dict(entry="wait")
    for b in (report.body, saved["decision"]):
        b.update(status="unavailable", risk_flags=[])
    decision.risk_flags = []
    saved["valuation"].update(price_target=None)
    saved["valuation"]["method"].update(status="unavailable")
    view = _replay(report, judge, day, original, decision, saved, facts)
    assert view["entry"] == "Wait" and "target" not in view
    assert "advised waiting" in view["eps_explanation"]


def test_proof_cannot_escape_pinned_excerpt_or_override_a_structured_conflict():
    assert _proof(legacy(), FACTS, FACTS.marker())
    clipped = IssuerEps(URL, FACTS.filed, ("$3.00 and $2.40",), FACTS.facts)
    assert _proof(legacy(), clipped, clipped.marker()) is None
    unrecast = IssuerEps(URL, FACTS.filed, FACTS.excerpts, FACTS.facts, "Prior periods were not recast.")
    assert _proof(legacy(), unrecast, unrecast.marker()) is None
    assert _proof(legacy() | {"adjusted_eps_review": {"status": "blocked"}}, FACTS, FACTS.marker()) is None
    assert _proof(legacy(CLAIM.replace("25%", "21%")), FACTS, FACTS.marker()) is None


@pytest.mark.parametrize("claim", [RECAST, RECAST.replace("FY27 $9.00-$9.50", "$9.00-$9.50 FY27")])
def test_excluding_an_old_basis_requires_issuer_recast_and_exact_new_guidance(claim):
    source = IssuerEps(URL, FACTS.filed, (BASIS,))
    assert "old EPS basis" in _proof(legacy(claim), source, source.marker())
    for text in (BASIS.replace("9.50", "9.51"), BASIS.replace("2027", "2028"),
                 BASIS.replace("updated", "unchanged")):
        source = IssuerEps(URL, FACTS.filed, (text,))
        assert _proof(legacy(claim), source, source.marker()) is None


def test_explicit_unknown_is_not_a_directional_claim():
    claim = "Adjusted EPS growth is unknown, GAAP EPS grew 8%."
    assert "left adjusted EPS growth unknown" in _proof(legacy(claim), FACTS, FACTS.marker())
    assert not _proof(legacy("Adjusted EPS growth is unknown but it grew 8%."), FACTS, FACTS.marker())


def test_eps_diagnostic_does_not_remove_a_separate_model_block():
    from dataclasses import replace
    from app.assessments.eps_recheck import unresolved_eps
    report, judge, day, original, decision, saved, facts = bundle()
    for record in (report.body, saved["decision"]):
        record["method_disagreement"] = {"gap": .8}
    evidence = unresolved_eps(report, judge, day, original, saved, facts)
    assert evidence["resolved"] and "valuation dispute" in evidence["detail"]
    assert not _replay(report, judge, day, original, decision, saved, facts)
    changed = replace(facts, basis_note="Prior figures were not recast.")
    note = unresolved_eps(report, judge, day, original, saved, changed)
    assert not note["resolved"] and "exclude" in note["detail"]
    original.input_fingerprint["adjusted_eps"] = "different"
    assert not unresolved_eps(report, judge, day, original, saved, facts)["resolved"]
    saved["decision"] = {}
    assert unresolved_eps(report, judge, day, original, saved, facts) is None
