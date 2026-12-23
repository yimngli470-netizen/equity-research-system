"""Policy boundary tests. No model, network or ledger access."""
from copy import deepcopy
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.decision.current import _recheck_disclosed_eps, current_view
from app.decision.presentation import EPS_DEFERRAL
from app.measurement.adjusted_eps import IssuerEps, extract_issuer_eps, recheck_saved_judge
from app.measurement.eps_review import assess, evidence_marker, judge_context
from app.reconciliation.audit import Audit
from app.reconciliation.valuation import decision

URL = "https://issuer.example/release"
DAY = "2026-10-20"
TABLE = ("Three Months Ended Nine Months Ended September 30, 2026 June 30, 2026 "
         "September 30, 2025 September 30, 2026 September 30, 2025 "
         "Non-GAAP net income per share - diluted $ 3.00 $ 2.80 $ 2.40 $ 8.30 $ 6.40")
FACTS = extract_issuer_eps(TABLE, URL, DAY)
CLAIM = "Q3 2026 non-GAAP diluted EPS was $3.00 versus $2.40, up 25%."
CORE = "Q3 FY2026 core EPS of $0.91 versus $0.67, up 36% year over year."
CHANGE = ("Q3 2026 Q2 2026 Q3 2025 Q/Q Y/Y Core EPS $0.91 $0.78 $0.67 17 % 36 %. "
          "The issuer changed its core EPS adjustments. Prior-period amounts have not been recast.")


def declaration(claim=CLAIM, impact="material", basis="comparable", key="EPS1"):
    return dict(synthesis=claim, adjusted_eps_use=impact, adjusted_eps_comparisons=[
        dict(fact_id=key, basis=basis, claim=claim, impact=impact,
             reason="Same issuer exclusions. This affects the earnings outlook.")])


def test_dated_evidence_and_declared_materiality():
    report = declaration()
    result = assess(report, FACTS)
    assert not result["adjusted_eps_review_required"]
    assert result["adjusted_eps_review"]["status"] == "verified"
    assert result["adjusted_eps_table_matches"][0]["issuer_quote"] == TABLE
    assert result["adjusted_eps_comparisons"][0]["issuer_quote"] == TABLE
    assert "EPS1 Q3 2026" in judge_context(FACTS)
    assert evidence_marker(FACTS) != evidence_marker(IssuerEps(URL, DAY, FACTS.excerpts))
    assert report == declaration()


@pytest.mark.parametrize("claim", [
    "The Q3 FY2026 record (revenue +21.7%, margin 68.4% within the guided range, "
    "non-GAAP diluted EPS $3.00 versus $2.40 on the same stated definition) was strong.",
    "Non-GAAP diluted EPS of $3.00 vs. $2.40 in Q3 2026.",
    "Q3 FY26 adjusted diluted EPS rose to $3.00 from $2.40 on 20.5% revenue growth.",
    "Q3 FY26 non-GAAP diluted EPS grew 25%.",
    "Q3 2026 adjusted diluted EPS was $3.00 versus $2.40 in Q3 2025.",
])
def test_prove_only_the_eps_pair_in_a_mixed_sentence(claim):
    result = assess({"synthesis": claim}, FACTS)
    assert result["adjusted_eps_review"]["status"] == "verified"
    assert "$3.00 vs $2.40" in result["adjusted_eps_review"]["summary"]


@pytest.mark.parametrize("claim", [
    CLAIM.replace("25%", "52%"), CLAIM.replace("up", "down"), CLAIM.replace("2.40", "2.80"),
    CLAIM.replace("3.00 versus $2.40, up 25%", "2.40 versus $3.00"),
    CLAIM.replace("Q3", "Q1"), CLAIM.replace("2026", "2024"), CLAIM.replace("non-GAAP", "core"),
    CLAIM.replace("Q3", "Annual"), CLAIM.replace("diluted", "basic"), CLAIM.replace("Q3", "Nine months"),
    CLAIM.replace("Q3", "Q3 constant currency"), CLAIM.replace("$3.00", "C$3.00"),
])
def test_material_error_or_missing_period_bound_evidence_blocks(claim):
    result = assess(declaration(claim), FACTS)
    assert result["adjusted_eps_review_required"]
    assert result["adjusted_eps_review"]["status"] == "blocked"
    assert not result["adjusted_eps_comparisons"]
    assert recheck_saved_judge(result, {"adjusted_eps": FACTS.marker()}, FACTS) is result


def test_supported_pair_is_distinct_from_same_basis_growth():
    facts = extract_issuer_eps(CHANGE, URL, DAY)
    assert "not recast" in judge_context(facts)
    result = assess(declaration(CORE, "context", "reported_only"), facts)
    assert not result["adjusted_eps_review_required"]
    assert "without recasting" in result["adjusted_eps_review"]["summary"]
    assert result["adjusted_eps_table_matches"][0]["row"]["growth_pct"] == 36
    assert assess(declaration(CORE), facts)["adjusted_eps_review_required"]
    assert assess(declaration(CORE, "context"), facts)["adjusted_eps_review_required"]
    assert assess({"synthesis": CORE + " Same basis."}, facts)["adjusted_eps_review"]["status"] == "warning"
    assert assess({"synthesis": CORE[:-1] + " on the same basis."}, facts)["adjusted_eps_review_required"]


def test_context_error_cannot_be_excused_by_judge_or_missing_issuer():
    assert assess(declaration(CLAIM.replace("25%", "50%"), "context"), IssuerEps())["adjusted_eps_review_required"]
    assert assess({"synthesis": CLAIM.replace("2.40, up 25%", "2.80")}, FACTS)["adjusted_eps_review_required"]
    assert assess(declaration(CLAIM, "context", key="bogus"), FACTS)["adjusted_eps_review"]["status"] == "warning"


def test_declaration_cannot_be_detached_misclassified_or_unsupported():
    for report in [declaration(key="EPS8"), declaration(basis="uncertain"), declaration(impact="material") | {"synthesis": "Neutral."},
                   {"adjusted_eps_use": "material"}, {"decisive_factors": [CLAIM]},
                   {"investment_action": {"mechanism": "Reduce because adjusted EPS fell 45%."}},
                   {"adjusted_eps_use": "none", "synthesis": "Buy because adjusted EPS grew 12%."}]:
        assert assess(report, FACTS)["adjusted_eps_review_required"]
    assert assess(declaration(), IssuerEps())["adjusted_eps_review_required"]


def test_inconclusive_context_does_not_veto_but_conflict_still_does():
    report = {"synthesis": "Adjusted EPS grew by roughly 8% over five years."}
    result = assess(report, IssuerEps())
    assert not result["adjusted_eps_review_required"]
    assert result["adjusted_eps_review"]["status"] == "warning"
    audit = Audit()
    decision(audit, "HOLD", {"status": "ready"}, result, {})
    assert [(f["code"], f["level"]) for f in audit.findings] == [("adjusted_eps_context", "review")]
    audit.require_consistent()
    decision(audit, "HOLD", {"status": "ready"}, assess(declaration(), IssuerEps()), {})
    assert audit.findings[-1]["code"] == "adjusted_eps" and audit.findings[-1]["level"] == "existing"


@pytest.mark.parametrize("line", [
    "No issuer adjusted EPS exists, so GAAP diluted EPS of $1.89 versus $1.95 (-3%) is the only common-definition comparison.",
    "Adjusted EPS growth is unknown. GAAP EPS fell 8%.",
    "The scenario assumes $2.27 normalized EPS while operating margins fell 8%.",
    "Historical adjusted EPS growth is unknown as the prior basis changed.",
])
def test_no_invented_historical_comparison(line):
    assert not assess({"synthesis": line}, FACTS)["adjusted_eps_review_required"]


async def test_live_diagnostic_preserves_the_original_and_requires_identical_evidence(monkeypatch):
    packet = {"forecast_id": 42}
    report = dict(synthesis=CLAIM, adjusted_eps_review_required=True, reviewed_scenarios=packet,
                  unsupported_adjusted_eps_claims=[CLAIM])
    original = deepcopy(report)
    fingerprint = {"adjusted_eps": FACTS.marker(), "scenario_packet": packet}
    judge = SimpleNamespace(report=report, input_fingerprint=fingerprint, run_date=date.fromisoformat(DAY))
    db = SimpleNamespace(scalar=AsyncMock(return_value=judge))
    monkeypatch.setattr("app.measurement.adjusted_eps.latest_issuer_eps", AsyncMock(return_value=FACTS))
    target = {"as_of": DAY, "method": {"scenario_packet": packet, "disagreement": {"dcf": 10}}}
    assert await _recheck_disclosed_eps(db, "TEST", target) is None
    assert target.pop("eps_review")["historical"]
    assert report == original
    assert current_view("HOLD", "bear", EPS_DEFERRAL, DAY, target)["entry"] == "Deferred"
    fingerprint["adjusted_eps"] = "changed"
    await _recheck_disclosed_eps(db, "TEST", target)
    assert target.pop("eps_review")["status"] == "warning"
    judge.report = report | assess(declaration(), FACTS)
    await _recheck_disclosed_eps(db, "TEST", target)
    assert target.pop("eps_review")["historical"] is False
    target["method"]["scenario_packet"] = {"forecast_id": 43}
    await _recheck_disclosed_eps(db, "TEST", target)
    assert "eps_review" not in target


def test_earlier_period_first_requires_explicit_dates_and_verified_order():
    claim = "Adjusted diluted EPS of $2.40 (Q3 2025) versus $3.00 (Q3 2026), growth of 25%."
    assert assess(declaration(claim), FACTS)["adjusted_eps_review"]["status"] == "verified"
    for other in [claim.replace("Q3 2026", "Q2 2026"), claim.replace("2025", "2024"),
                  claim.replace("$2.40", "$2.80"), claim.replace("25%", "35%")]:
        assert assess(declaration(other), FACTS)["adjusted_eps_review_required"]


def test_cannot_use_undeclared_growth_in_a_decisive_factor():
    for line in ["Adjusted EPS +30%", "Adjusted EPS growth of 20%", "Adjusted EPS rose 10%"]:
        result = assess(dict(decisive_factors=[line], adjusted_eps_use="none"), IssuerEps())
        assert result["adjusted_eps_review_required"]


def test_basis_declared_as_context_must_not_contradict_numbers():
    for claim in [CLAIM.replace("was", "fell to"), CLAIM.replace("25%", "35%")]:
        assert assess(declaration(claim, "context"), FACTS)["adjusted_eps_review_required"]
    claim = "Q3 2026 non-GAAP diluted EPS was $3.00 versus $2.40, 68% gross margin."
    assert not assess(declaration(claim), FACTS)["adjusted_eps_review_required"]


async def test_one_judge_call_pins_the_filing_and_respects_other_holds(monkeypatch):
    from app.agents.base import BaseAgent
    from app.agents.judge_agent import JudgeAgent
    from app.decision.engine import investment_view
    from app.decision.presentation import METHOD_DEFERRAL
    from unittest.mock import Mock

    agent = object.__new__(JudgeAgent)
    source = AsyncMock(return_value=FACTS)
    monkeypatch.setattr("app.agents.judge_agent.latest_issuer_eps", source)
    monkeypatch.setattr("app.agents.judge_agent.build_judge_context", AsyncMock(return_value=""))
    monkeypatch.setattr(agent, "_scenario_packet", AsyncMock(return_value={"forecast_id": 2, "cases": {}}))
    monkeypatch.setattr(agent, "_full_fingerprint", AsyncMock(return_value={}))
    monkeypatch.setattr(agent, "_augment_user_prompt", AsyncMock(side_effect=lambda db, ticker, prompt: prompt))
    save = AsyncMock()
    monkeypatch.setattr(BaseAgent, "_save_report", save)
    answer = declaration() | {"leaning": "bull", "conviction": .8}
    infer = Mock(return_value=answer)
    monkeypatch.setattr(agent, "_call_claude", infer)
    db = object()
    result = await agent.run(db, "MOCK", force=True)
    infer.assert_called_once()
    assert "adjusted_eps_use" in infer.call_args.args[0] and "EPS1" in infer.call_args.args[1]
    source.assert_awaited_once()
    assert save.await_args.args[-1]["eps_rows"] == evidence_marker(FACTS)
    assert result["adjusted_eps_review"]["status"] == "verified"
    disagreement = {"method": {"disagreement": {"dcf": 10}}}
    assert investment_view("BUY", [], result, "high", disagreement)[2] == METHOD_DEFERRAL
    result.update(assess({"synthesis": "Adjusted EPS rose 4%."}, IssuerEps()))
    assert investment_view("BUY", [], result, "high", disagreement)[2] == METHOD_DEFERRAL
    result.update(assess(declaration(), IssuerEps()))
    assert investment_view("BUY", [], result, "high", disagreement)[2] == EPS_DEFERRAL
