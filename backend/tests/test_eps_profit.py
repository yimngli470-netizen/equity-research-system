"""Keep profit per share, EPS, dates and accounting adjustments on one basis."""
from datetime import date
from types import SimpleNamespace

import pytest

from app.decision.current import _recheck_disclosed_eps, current_view
from app.decision.presentation import EPS_DEFERRAL
from app.measurement.adjusted_eps import IssuerEps, extract_issuer_eps, unsupported_claims

FILING = (
    "Second-quarter 2026 profit per share was $6.30, compared with second-quarter 2025 "
    "profit per share of $4.25. Adjusted profit per share in the second quarter of 2026 "
    "was $6.50, compared with second-quarter 2025 adjusted profit per share of $4.40. "
    "For the second quarter of 2026 and 2025, adjusted profit per share excluded restructuring costs."
)
PAIR = ("Adjusted profit per share was $6.50 in Q2 2026 versus $4.40 in Q2 2025, "
        "both excluding restructuring costs only.")
GAP = "Sales up 22% and $0.20 between GAAP and adjusted EPS."
DATED = ("The Jul 30, 2026 release contains a dated adjusted-EPS comparison on a single consistent "
         "definition (restructuring-only exclusion in both periods), so adjusted EPS growth is established.")
SOURCE = "https://issuer.example/release"
DAY = "2026-07-30"


def validate(lines, filing=FILING):
    facts = extract_issuer_eps(filing, SOURCE, DAY)
    proof = []
    bad = unsupported_claims(lines, [], facts, table_matches=proof)
    return bad, proof


def test_one_quarter_can_support_separate_earnings_claims():
    bad, proof = validate([PAIR, GAP, DATED])
    assert not bad and len(proof) == 3
    assert all(item["issuer_quote"] == FILING for item in proof)


@pytest.mark.parametrize("claim", [
    PAIR.replace("Q2", "Q3"), PAIR.replace("2025", "2024"), PAIR.replace("6.50", "6.30"),
    PAIR.replace("costs", "charges"), PAIR.replace("6.50", "4.40").replace("$4.40 in Q2 2025", "$6.50 in Q2 2025"),
    PAIR.replace("only.", "only, up 55%."), GAP.replace("0.20", "0.15"), "Prior year " + GAP,
    DATED.replace("30", "29"), "Annual " + PAIR, GAP.replace("0.20", "0.21")
])
def test_refuse_different_earnings_claims(claim):
    assert validate([claim])[0] == [claim]
    facts = extract_issuer_eps(FILING, SOURCE, DAY)
    assert facts.supports(FILING)
    assert unsupported_claims([claim], [FILING], facts) == [claim]


@pytest.mark.parametrize("filing", [
    FILING + " " + FILING, FILING.replace("second-quarter 2025", "first-quarter 2025"),
    FILING.replace("restructuring costs.", "restructuring costs and amortization."),
    FILING.replace("2026 and 2025", "2026"), FILING.split("For the")[0],
])
def test_require_the_same_two_adjusted_periods(filing):
    assert validate([PAIR], filing)[0] == [PAIR]


async def test_display_proof_requires_both_present_and_previous_disclosures(monkeypatch):
    from unittest.mock import AsyncMock
    from app.ingestion import earnings_disclosures
    from app.measurement import adjusted_eps
    packet = {"forecast_id": 18}
    judge = SimpleNamespace(
        report={"adjusted_eps_review_required": True, "reviewed_scenarios": packet,
                "unsupported_adjusted_eps_claims": [PAIR, GAP, DATED]},
        input_fingerprint={"adjusted_eps": IssuerEps().marker(), "scenario_packet": packet,
                           "issuer_disclosures": [SOURCE]}, run_date=date.fromisoformat(DAY))
    db = SimpleNamespace(scalar=AsyncMock(return_value=judge))
    filing = {"source_url": SOURCE, "date": DAY, "excerpt": FILING}
    monkeypatch.setattr(earnings_disclosures, "house_disclosures", AsyncMock(return_value=[filing]))
    monkeypatch.setattr(adjusted_eps, "latest_issuer_eps",
                        AsyncMock(return_value=extract_issuer_eps(FILING, SOURCE, DAY)))
    target = {"as_of": DAY, "method": {"scenario_packet": packet, "disagreement": {"dcf": 15}}}
    proof = await _recheck_disclosed_eps(db, "TEST", target)
    assert proof["claims"] == 3
    assert current_view("HOLD", "bear", EPS_DEFERRAL, DAY, target)["review"] == "adjusted_eps"
    target["eps_evidence_recheck"] = proof
    view = current_view("HOLD", "bear", EPS_DEFERRAL, DAY, target)
    assert view["review"] == "method_disagreement" and view["entry"] == "Deferred"
    assert judge.report["adjusted_eps_review_required"]
    filing["excerpt"] = FILING.replace("6.50", "7.50")
    assert not await _recheck_disclosed_eps(db, "TEST", target)
    filing["excerpt"] = FILING
    judge.input_fingerprint["issuer_disclosures"] = ["unrelated"]
    assert not await _recheck_disclosed_eps(db, "TEST", target)
