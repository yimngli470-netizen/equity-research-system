"""Regression cases for cross-definition comparisons and entry-only momentum risk."""
from app.measurement.adjusted_eps import extract_issuer_eps, supported_rule, IssuerEps, unsupported_claims
from app.decision.engine import investment_view
from app.decision.risk_flags import RiskFlag
from app.decision.sizing import compute_position_size

def test_new_basis_travels_with_issuer_comparison_and_excludes_old_threshold():
    row = "Diluted Earnings Per Share $20.12 to $20.36 22% to 24% $22.88 to $23.12 23% to 24%"
    footnote = "Our non-GAAP financial measures no longer exclude share-based compensation."
    facts = extract_issuer_eps("Full Year Fiscal 2027 Guidance GAAP Non-GAAP FY27 Change FY27 Change " + row
                               + " Other information." * 300 + footnote, "issuer-exhibit", "2026-11-19")
    assert footnote in facts.context() and facts.supports(row)
    assert not facts.supports("$22.88 to $23.12")
    assert not supported_rule({"prediction": "Adjusted EPS below $24.27 is a YoY decline", "eps_basis_quote": row}, facts)
    assert not supported_rule({"prediction": "Adjusted EPS growing 22% on the GAAP base", "eps_basis_quote": row}, facts)
    assert supported_rule({"prediction": "Adjusted EPS growth of 23% to 24%", "eps_basis_quote": row}, facts)
    for wrong in ("Q2 adjusted EPS growth of 23% to 24%", "FY28 adjusted EPS grew 23%",
                  "Adjusted EPS declined 23%", "Adjusted EPS grew 17–24%",
                  "Adjusted EPS grew from 24.27 to 25.00"):
        assert not supported_rule({"prediction": wrong, "eps_basis_quote": row}, facts)
    assert not facts.supports(row.replace("23% to 24%", "decline"))
    assert not IssuerEps().supports(row)


def test_reported_eps_direction_and_unrelated_target():
    quote = "Adjusted diluted EPS decreased 11 percent to $2.10."
    facts = extract_issuer_eps(quote, "issuer", "2026-10-30")
    assert facts.supports(quote)
    assert unsupported_claims(["Our target is $84. Adjusted EPS fell 11%."], [quote], facts) == []
    assert unsupported_claims(["Adjusted EPS grew 11%."], [quote], facts)
    unrelated = "Adjusted EPS was $2.10, with a 25% tax rate."
    assert not extract_issuer_eps(unrelated, "issuer", "2026-10-30").supports(unrelated)


def test_eps_comparison_preserves_reported_currency():
    quote = "Adjusted EPS increased 12 percent to EUR 3.21."
    facts = extract_issuer_eps(quote, "issuer", "2026-10-30")
    assert supported_rule({"prediction": "Adjusted EPS grew 12% to €3.21", "eps_basis_quote": quote}, facts)
    assert not supported_rule({"prediction": "Adjusted EPS grew 12% to £3.21", "eps_basis_quote": quote}, facts)


def test_unknown_eps_growth_with_a_labeled_figure_does_not_veto_the_decision():
    unknown = "Issuer-comparable adjusted EPS growth is unknown"
    facts = IssuerEps()
    assert not unsupported_claims([
        f"The issuer's ex-charge $7.40 EPS has no prior-year comparable, so {unknown.lower()}.",
        f"{unknown} (the prior year had an 87% effective tax rate).",
    ], [], facts)
    for line in (f"{unknown}, but it fell 12%.",
                 f"{unknown}, yet adjusted EPS rose 9% after tax.",
                 f"Adjusted EPS declined from $4 to $3, although {unknown.lower()}."):
        assert unsupported_claims([line], [], facts) == [line]


def test_mixed_gaap_clause_and_rejected_old_comparison():
    row = "Diluted Earnings Per Share $2.55 to $2.60 3% to 5% $3.17 to $3.22 16% to 18%"
    facts = extract_issuer_eps("Second Quarter Fiscal 2027 Guidance GAAP Non-GAAP " + row
        + ". The non-GAAP measures now include share-based compensation.", "issuer", "2026-11-19")
    claim = "Q2 GAAP operating income grows 14–16% and, on the current definition, adjusted EPS of $3.17–3.22 is up 16–18%."
    caveat = "Previously reported adjusted EPS of $24.27 is not comparable to the new guide because the definition changed."
    assert unsupported_claims([claim, caveat], [row], facts) == []
    assert unsupported_claims([claim.replace("Q2", "Q1")], [row], facts)
    assert unsupported_claims([claim.replace("16–18%", "14–16%")], [row], facts)
    assert unsupported_claims([caveat + " A drop below $24.27 in adjusted EPS would prove a YoY decline."], [row], facts)

def test_price_only_headwind_never_liquidates_and_independent_impairment_can_trim():
    weak = RiskFlag("critical", "severe_decline_12m", "momentum", "sustained decline")
    bull = {"leaning": "bull", "conviction": .65, "investment_action": {"entry": "eligible"}}
    target = {"method": {"status": "ready", "reconciliation": {"measures": {"weighted_target": 140}}},
              "price_at": 100, "price_target": 140, "upside": .4}
    assert investment_view("BUY", [weak], bull, "high", target)[0] == "HOLD"
    assert investment_view("BUY", [], bull, "high", target)[0] == "BUY"
    bear = {"leaning": "bear", "investment_action": {"exit_basis":"business_impairment", "mechanism":"renewals declined"}}
    assert investment_view("BUY", [weak], bear, "high", target)[0] == "HOLD"
    bear["investment_action"]["verified_source"] = "issuer-filing"
    assert investment_view("BUY", [weak], bear, "high", target)[0] == "REDUCE"
    sized = compute_position_size("BUY","moderate",.45,[weak.to_dict()],current_weight_pct=4.)
    assert (sized.action,sized.target_weight_pct,sized.delta_pct) == ("hold",4.,0.)
    assert compute_position_size("REDUCE","high",.8,[]).action == "hold"


def test_new_name_and_valuation_driven_exit():
    thesis = {"leaning": "bear", "conviction": 0.61, "investment_action": {
        "exit_basis": "valuation", "mechanism": "Even sustained renewals leave insufficient free cash flow at this price."}}
    ready = {"status": "ready"}
    assert investment_view("BUY", [], thesis, "high", {"method": ready, "upside": .4})[:2] == ("HOLD", "low")
    assert investment_view("BUY", [], thesis, "high", {"method": ready, "upside": -.2})[0] == "REDUCE"
    assert investment_view("BUY", [], {}, "high", None)[:2] == ("HOLD", "low")
    owned = compute_position_size("REDUCE", "moderate", .61, [], current_weight_pct=4)
    assert (owned.action, owned.target_weight_pct) == ("trim", 2)
