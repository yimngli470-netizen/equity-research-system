"""Only the issuer's own comparable columns can verify a reported EPS change."""
import pytest

from app.decision.engine import investment_view
from app.decision.presentation import METHOD_DEFERRAL
from app.measurement.adjusted_eps import IssuerEps, extract_issuer_eps, recheck_saved_judge, unsupported_claims


BRIDGE = (
    "Three Months Ended September 30, 2026 2025 Percentage Change Y/Y Percentage Change Y/Y "
    "As Reported (GAAP) Impact from item As Adjusted (non-GAAP) "
    "As Reported (GAAP) Impact from item As Adjusted (non-GAAP) GAAP Constant Currency "
    "Net Impact from item Non-GAAP Non-GAAP Constant Currency Diluted earnings per share "
    "$4.92 $(0.03) $4.89 $3.72 $0.41 $4.13 32% 33% $(0.44) 18% 19%"
)


def filing(content=BRIDGE):
    return extract_issuer_eps(content, "issuer-exhibit", "2026-10-28")


def test_scenario_level_and_a_separate_trend_are_not_a_historical_eps_comparison():
    lines = [
        "The bear's plateau at $10-12 normalized EPS is an assumption, and the DCF absorbs "
        "the conversion decline for only $3-9 of the target.",
        "My base case assumes $5 adjusted EPS while operating margins fell 2%.",
    ]
    assert unsupported_claims(lines, [], IssuerEps()) == []
    for bad in [
        "Our scenario assumes $10 adjusted EPS vs $8 last year with a conversion decline.",
        "Assuming a margin decline, adjusted EPS grew 18%.",
        "The bear case assumes a revenue decline and a 12% adjusted EPS decline.",
        "We assume $10 normalized EPS, up from $8, despite a cash conversion decline.",
        "The scenario assumes adjusted EPS growth of 18% and a conversion decline.",
        "The scenario assumes adjusted EPS of $10 (+18%) and a conversion decline.",
    ]:
        assert unsupported_claims([bad], [], IssuerEps()) == [bad]


def test_one_reported_growth_rate_in_three_different_contexts():
    lines = [
        "Demand ($677B backlog up 73%, cloud +48%, 18% issuer-defined adjusted EPS growth), "
        "yet cash conversion fell to 48.9% and the Q2 FY2027 call is ahead.",
        "The business is intact and the +18% adjusted EPS growth the issuer itself reports "
        "is real, but the $428.19 price exceeds the $318.17 DCF.",
        "On the issuer's own current definition, adjusted diluted EPS grew 18% ($4.89 vs $4.13) "
        "with operating income +21% and GAAP +32%.",
    ]
    records = []
    assert not unsupported_claims(lines, [], filing(), table_matches=records)
    assert [r["claim"] for r in records] == lines
    assert all(r["issuer_quote"] == BRIDGE and r["filed"] == "2026-10-28" for r in records)
    assert not unsupported_claims([lines[-1].replace(" vs ", " vs. ")], [], filing())
    assert unsupported_claims(lines, [], IssuerEps()) == lines
    for wrong in ["19%", "32%", "21%", "17%"]:
        bad = [s.replace("18%", wrong) for s in lines]
        assert unsupported_claims(bad, [], filing()) == bad


def test_other_companies_can_use_a_different_sequential_table():
    release = ("Non-GAAP ($ in millions, except earnings per share) Q3 FY27 Q2 FY27 Q3 FY26 Q/Q* Y/Y* "
               "Diluted earnings per share $3.00 $2.50 $2.00 20% 50%")
    line = "Adjusted diluted EPS grew 50% ($3.00 versus $2.00) with operating income up 20%."
    assert not unsupported_claims([line], [], filing(release))
    bad = line.replace("50%", "20%").replace("2.00", "2.50")
    assert unsupported_claims([bad], [], filing(release)) == [bad]


@pytest.mark.parametrize("bad", [
    "19% issuer-defined adjusted EPS growth, operating income up 18%",
    "Adjusted diluted EPS grew 18% ($4.92 vs $4.13)",
    "Adjusted diluted EPS grew 18% ($4.89 vs $3.72)",
    "Adjusted diluted EPS grew 18% ($4.13 vs $4.89)",
    "Adjusted diluted EPS grew 18% (€4.89 vs €4.13)",
    "In CAD, adjusted diluted EPS grew 18% ($4.89 vs $4.13)",
    "Last year, adjusted diluted EPS grew 18% ($4.89 vs $4.13)",
    "Adjusted diluted EPS grew 18% ($4.89 vs $4.13) sequentially",
    "Adjusted diluted EPS grew 18% ($4.89 vs $4.13) in constant currency",
    "Adjusted diluted EPS grew 18% ($4.89 vs $4.13) on a different basis",
    "Adjusted diluted EPS fell 18% ($4.89 vs $4.13)",
    "Adjusted diluted EPS grew 18% ($4.89 vs $4.13), down 8% last quarter",
    "FY2026 results, 18% issuer-defined adjusted EPS growth",
    "Year to date, 18% issuer-defined adjusted EPS growth",
    "Q3 issuer guidance, 18% issuer-defined adjusted EPS growth",
    "-18% issuer-defined adjusted EPS growth",
    "18% issuer-defined adjusted EPS growth excluding stock-based compensation",
    "18% issuer-defined adjusted EPS growth, versus 26% previously",
    "18% issuer-defined adjusted EPS growth, but adjusted EPS fell 22%",
    "Adjusted EPS grew 18% ($4.89 vs $4.13), and 11% in constant currency",
])
def test_unmatched_or_ambiguous_comparison_stays_deferred(bad):
    assert unsupported_claims([bad], [], filing()) == [bad]


def test_shorthand_requires_an_unambiguous_issuer_column_and_provenance():
    claim = "18% issuer-defined adjusted EPS growth"
    for facts in (
        IssuerEps(excerpts=(BRIDGE,)),
        filing(BRIDGE.replace("2025", "2024")),
        filing(BRIDGE.replace("18% 19%", "19% 18%")),
        filing(BRIDGE.replace("$4.89", "$6.89")),
        filing(BRIDGE.replace("As Adjusted (non-GAAP)", "As Reported (GAAP)")),
        filing(BRIDGE + " " + BRIDGE.replace("$4.89", "$4.95")),
    ):
        assert unsupported_claims([claim], [], facts) == [claim]

    # An issuer can compute the percentage using unrounded EPS.
    rounded = filing(BRIDGE.replace("$4.89", "$4.90"))
    assert unsupported_claims([claim], [], rounded) == []


def test_recheck_preserves_history_and_other_reasons_to_wait():
    facts = filing()
    mark = {"adjusted_eps": facts.marker()}
    claim = "Adjusted diluted EPS grew 18% ($4.89 vs $4.13)"
    saved = dict(leaning="neutral", unsupported_adjusted_eps_claims=[claim],
                 adjusted_eps_review_required=True, adjusted_eps_table_matches=[])
    assert recheck_saved_judge(saved, None, facts) is saved
    assert recheck_saved_judge(saved, mark, filing(BRIDGE + " corrected")) is saved
    for other in (None, [], [None], [""], ["truncated input"], [claim, "Adjusted EPS rose 37%"]):
        blocked = dict(saved, unsupported_adjusted_eps_claims=other)
        assert recheck_saved_judge(blocked, mark, facts) is blocked
    live = recheck_saved_judge(saved, mark, facts)
    assert not live["adjusted_eps_review_required"] and not live["unsupported_adjusted_eps_claims"]
    assert live["adjusted_eps_table_matches"][0]["issuer_quote"] == BRIDGE
    assert saved["adjusted_eps_review_required"] and saved["unsupported_adjusted_eps_claims"] == [claim]
    assert not saved["adjusted_eps_table_matches"]
    disputed = {"method": {"disagreement": {"dcf": 50, "multiple": 160}}}
    assert investment_view("BUY", [], live, "high", disputed)[2] == METHOD_DEFERRAL

def test_adjusted_eps_denial_followed_by_gaap_pair_is_context_only():
    claim = ("No issuer adjusted EPS exists, so GAAP diluted EPS of $1.89 versus $1.95 (-3%) "
             "is the only common-definition comparison")
    facts = IssuerEps()
    saved = dict(adjusted_eps_review_required=True, unsupported_adjusted_eps_claims=[claim],
                 leaning="neutral", investment_action={"entry":"wait"})
    marker = {"adjusted_eps":facts.marker()}
    checked = recheck_saved_judge(saved, marker, facts)
    assert checked["adjusted_eps_context"] == [claim]
    assert not checked["adjusted_eps_review_required"] and not checked["adjusted_eps_table_matches"]
    assert investment_view("BUY", [], checked, "moderate", None)[0] == "HOLD"
    assert saved["adjusted_eps_review_required"]
    assert recheck_saved_judge(saved, {"adjusted_eps":"different"}, facts) is saved
    assert not unsupported_claims(["No company-defined non-GAAP EPS was provided, GAAP EPS was $1.10 vs. $1.00 (+10%)."], [], facts)
    for other in [
        claim + ", but adjusted EPS rose 12%",
        claim + " and comparable growth was 3%",
        claim.replace("GAAP diluted", "non-GAAP diluted"),
        claim.replace("GAAP diluted", "adjusted diluted"),
        claim.replace("versus", "versus adjusted EPS of"),
        "Adjusted EPS rose 5%, although " + claim,
        "No issuer adjusted EPS exists, so growth is 12%",
    ]:
        assert unsupported_claims([other], [], facts) == [other]
    mixed = dict(saved, unsupported_adjusted_eps_claims=[claim, "Adjusted EPS grew 18%"])
    assert recheck_saved_judge(mixed, marker, facts) is mixed
