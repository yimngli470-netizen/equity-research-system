"""The exact, unweighted valuation cases presented to the house judge."""
from app.valuation_model.economics import number
from .bridge import explain_gap
from . import ceg_cash
from .hurdle import reverse_dcf

CASES = ("bear", "base", "bull")


def review_packet(packet):
    """Remove only an exact duplicate of an already-reviewed sensitivity in an older display."""
    gap = packet.get("disagreement")
    if (isinstance(gap, dict) and packet.get("multiple_check")
            and gap.get("check") == packet["multiple_check"]):
        return {**packet, "disagreement": {k: v for k, v in gap.items() if k != "check"}}
    return packet


def cash_phases(case, dcf, due):
    """Keep sales margins, income conversion and cash paid to shareholders distinct."""
    from datetime import date
    rows = case["funded_quarters"]
    annual = []
    for i in range(0, len(rows), 4):
        year = rows[i:i+4]
        revenue = sum(q["revenue"] for q in year)
        operating = sum(q["revenue"]*q["operating_cash_margin"] for q in year)
        capex = sum(q["revenue"]*q["capex_margin"] for q in year)
        annual.append(dict(through=year[-1]["end_approx"], operating_cash=operating, capex=capex,
                           cash_after_capex=operating-capex, fraction_of_sales=(operating-capex)/revenue))
    tail = [dict(through=r["end"], cash_as_fraction_of_income=r["cash_conversion"],
                 distributed_after_service=r["value"]) for r in dcf["cash_flows"][len(rows):]]
    years = (date.fromisoformat(tail[-1]["through"])-date.fromisoformat(due)).days/365.25
    terminal = dcf["terminal_value_per_share"] / (1+dcf["discount_rate"])**years
    return dict(explicit_forecast=annual, after_forecast=tail,
                terminal_cash_fraction_of_income=dcf["terminal_conversion"],
                terminal_component_per_share_at_target=round(terminal, 2),
                basis="Sales and capex margins end after the first three forecast years. "
                      "Later cash is calculated from net income, with compensation settled in cash. "
                      "The terminal cash fraction is 1 minus stable growth divided by sustainable ROE. "
                      "No perpetual sales or capex margin is specified.")


def scenario_packet(method, scenarios, price_at, forecast_id):
    cases = {}
    for name in CASES:
        if name not in scenarios:
            continue
        s = scenarios[name]
        price, eps = s["blended"], s["eps_at_horizon"]
        dcf = s.get("dcf") or {}
        weight = s["w_dcf"]
        if weight == 1:
            applied = ("DCF plus retained cash after funded repurchases and assumed dividends. No P/E applied."
                       if s.get("retention") else "Equity DCF only. No P/E is used to set this price.")
        elif weight == 0:
            applied = method.get("selected", "Earnings multiple only.")
        else:
            applied = "Weighted equity DCF and earnings multiple."
        cases[name] = dict(dcf_target=dcf.get("price_at_horizon"), multiple_target=s.get("multiple_value"),
                           multiple_basis=method.get("multiple_basis"), multiple_window=method.get("multiple_window"),
                           sales_multiple=s.get("multiple_ps"), valuation_inputs=s.get("valuation_inputs"),
                           cycle_income=None if dcf.get("sales_path") else s.get("cycle_income"),
                           **({"maturity": dcf["sales_path"], "normalized_pe": s.get("normalized_pe")}
                              if dcf.get("sales_path") else {}),
                           **({"retention": s["retention"]} if s.get("retention") else {}),
                           **({"cycle_earnings": s["cycle_earnings"]} if s.get("cycle_earnings") else {}),
                           target=price, forward_gaap_eps=round(eps, 4),
                           implied_forward_pe=round(price / eps, 2) if eps > 0 else None,
                           upside_pct=round(100 * (price / price_at - 1), 2),
                           operating_margin=s["operating_margin"], revenue_growth=s["revenue_growth"],
                           valuation_method=applied, dcf_weight=weight,
                           applied_earnings_multiple=s.get("multiple_pe") if weight < 1 else None,
                           earnings_multiple_basis=method.get("multiple_basis") if weight < 1 and not method.get("market_model") else None,
                           dcf_cost_of_equity=dcf.get("discount_rate"),
                           dcf_earnings_to_cash=dcf.get("fcf_conversion"),
                           dcf_conversion_window=method.get("cash_conversion") if dcf else None,
                           dcf_terminal_growth=dcf.get("terminal_growth"),
                           dcf_terminal_conversion=dcf.get("terminal_conversion"),
                           dcf_maturity_year=dcf.get("maturity_year"),
                           dcf_cash_basis=dcf.get("cash_flow_basis"),
                           dcf_conversion_path=[f.get("cash_conversion") for f in dcf.get("cash_flows", [])
                                                if f.get("phase") == "cash_settled_tail"])
        if (s.get("cash_budget") or method.get("equipment_cash")) and dcf.get("cash_flows"):
            cases[name]["cash_phases"] = cash_phases(s, dcf, method["target_date"])
            if (s.get("operating_reserve") or {}).get("policy") == ceg_cash.POLICY:
                cases[name]["reserve_restoration"] = ceg_cash.restoration(s["funded_quarters"], method["valuation_date"])
    gap = explain_gap(method, scenarios, price_at)
    hurdle = reverse_dcf((scenarios or {}).get("base"), method.get("valuation_date"), price_at)
    anchor = method.get("comparable_anchor") or {}
    peers = {}
    if anchor.get("aggregation"):
        peers = {"basis": anchor["aggregation"], "pe": anchor["pe"],
                 "inputs": sorted([{k: p[k] for k in ("ticker", "price_date", "forecast_as_of", "eps",
                                     "price", "weight", "pe", "revenue_growth", "operating_margin")}
                                   for p in anchor["constituents"]], key=lambda p: p["ticker"])}
    return dict(**{k: method[k] for k in ("cash_plan", "financing", "earnings_reference", "equipment_cash") if method.get(k)},
                **({"market_model": method["market_model"]} if method.get("market_model") else {}),
                **({"operating_check": method["operating_check"]} if method.get("operating_check") else {}),
                **({"reverse_dcf": hurdle} if hurdle else {}),
                **({"peer_basket": peers} if peers else {}),
                **({"treasury": method["treasury"]} if method.get("treasury") else {}),
                **({"multiple_check": gap} if gap else {}),
                **({"scope_change": method["scope_change"]} if method.get("scope_change") else {}),
                **({"cycle_diagnostic": method["cycle_diagnostic"]} if method.get("cycle_diagnostic") else {}),
                **({"compensation_evidence": method["compensation_evidence"]} if method.get("compensation_evidence") else {}),
                **({"reference_only": method["reference_check"]} if method.get("reference_check") else {}),
                **({"reserve_tests": method["reserve_tests"]} if method.get("reserve_tests") else {}),
                **({"tail_funding_gap": method["tail_funding_gap"]} if method.get("tail_funding_gap") else {}),
                **({"cash_stress": method["cash_stress"]} if method.get("cash_stress") else {}),
                assignment=method.get("assignment"), selected=method.get("selected"),
                disagreement=method.get("disagreement"), explicit_reinvestment=method.get("explicit_reinvestment"),
                warnings=method.get("warnings") or [], forecast_id=forecast_id, price=price_at, price_date=method.get("price_date"),
                next_quarter=method.get("next_quarter"),
                target_date=method.get("target_date"), earnings_end=method.get("earnings_end"),
                pe_definition="Implied forward P/E is an output: scenario target divided by its own forward GAAP EPS.",
                cases=cases,
                issues=method.get("issues", []) if len(cases) != len(CASES) else [])


def check_review(report, packet):
    """Keep the qualitative judgment. Admit weights only for three reviewed, reconciled cases."""
    if set(packet["cases"]) != set(CASES):
        return "A complete set of scenario targets is unavailable."
    from .alphabet_cash import reviewed_liquidity
    from .software_cash import reviewed_liquidity as software_liquidity
    if packet.get("reserve_tests") and not (reviewed_liquidity(packet) or software_liquidity(packet)
                                            or ceg_cash.reviewed_liquidity(packet)):
        return "A stress case requires available cash. Verify liquidity and commitments before publishing."
    targets = [number(case.get("target")) if isinstance(case, dict) else None
               for case in (packet["cases"][k] for k in CASES)]
    if None in targets or min(targets) <= 0 or targets != sorted(targets):
        return "Scenario prices must be positive and ordered from bear through bull."
    bridge = packet.get("next_quarter") or {}
    if bridge.get("unresolved"):
        return "Unexplained next-quarter differences from issuer guidance for " + ", ".join(bridge["unresolved"]) + "."
    review = report.get("scenario_review")
    if not isinstance(review, dict):
        return "Scenario review missing."
    cases = review.get("cases")
    if not isinstance(cases, dict):
        return "The judge did not review each priced case."
    for name in CASES:
        given, actual = cases.get(name), packet["cases"][name]
        if not isinstance(given, dict) or not isinstance(given.get("reason"), str) or not given["reason"].strip():
            return f"The judge did not explain the {name} case."
        for key in ("target", "implied_forward_pe"):
            if key not in given or (given[key] is not None and number(given[key]) is None) or given[key] != actual[key]:
                return f"The judge reviewed a different {name} {key}."
    explanation = review.get("reconciliation")
    if not isinstance(explanation, str) or not explanation.strip():
        return "The judge did not reconcile the range with its verdict."
    if review.get("status") != "accepted":
        return "Judge challenged the scenario range. " + explanation
    explanations = review.get("guidance_exceptions")
    for key in bridge.get("departures") or {}:
        if (not isinstance(explanations, dict) or not isinstance(explanations.get(key), str)
                or not explanations[key].strip()):
            return f"The judge has not explained the intentional departure from {key} guidance."
    weights = report.get("scenario_probabilities")
    if (not isinstance(weights, dict) or set(weights) != set(CASES)
            or any(number(w) is None or not 0 <= w <= 1 for w in weights.values())
            or abs(sum(weights.values()) - 1) > 0.001):
        return "The reviewed scenario weights must sum to one."
    return None
