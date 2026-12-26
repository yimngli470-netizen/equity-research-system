"""Price arithmetic is independent of how plausible the assumptions are."""
from .audit import CASES, iso, numeric
from .capital import earnings_check, financing_check, reconciled_rows
from app.valuation_model.review import check_review, review_packet
from app.valuation_model.economics import window_total
from app.forecast.model import _add_months
from app.valuation_model import software_cash


def cash_flows(audit, scenarios, at, due):
    """Verify both dates from the cash ledger rather than calling equity_dcf again."""
    if not scenarios:
        return
    count = 0
    for name in CASES:
        case = scenarios.get(name) or {}
        funded = case.get("funded_quarters")
        if funded:
            try:
                for row in funded:
                    if row["shares"] <= 0:
                        raise ValueError("nonpositive funded shares")
                    audit.compare("funded_eps", f"{name} funded EPS at {row['end_approx']}",
                                  row["eps"], row["net_income"] / row["shares"], .000501)
                total = window_total(funded, due, _add_months(due, 12), "eps")
                audit.compare("earnings_window", name + " forward EPS", case["eps_at_horizon"], total, .000001)
            except (ValueError, ArithmeticError, TypeError, KeyError, AttributeError) as exc:
                audit.add("block", "earnings_window", f"Cannot verify {name} funded earnings ({exc}).")
        eps, pe = case.get("multiple_eps"), case.get("multiple_pe")
        path = (case.get("dcf") or {}).get("sales_path")
        norm = case.get("normalized_pe")
        if path:
            try:
                d = case["dcf"]
                n, g = d["maturity_year"], d["terminal_growth"]
                annual = [sum(x["revenue"] for x in funded[i:i+4]) for i in (0, 4, 8)]
                if len(funded) != 12 or len(path["annual_sales"]) != 3:
                    raise ValueError("Missing sales history")
                for i, sales in enumerate(annual):
                    audit.compare("maturity", name + " annual revenue", path["annual_sales"][i], sales, .01)
                terms = case.get("valuation_inputs") or {}
                if path["basis"] == "year_three":
                    growth = terms["post_forecast_sales_growth"]
                    sales = annual[-1] * (1+growth)**(n-3)
                elif path["basis"] == "through_cycle":
                    sales = sum(v / (1+g)**j for j,v in enumerate(annual,1)) * (1+g)**n / 3
                else:
                    raise ValueError("Unknown maturity basis")
                margin = terms.get("sustainable_net_margin") if path.get("margin_source") == "forecast" else path["net_margin"]
                audit.compare("maturity", name + " revenue at maturity", path["sales"], sales, .01)
                audit.compare("maturity", name + " final profit", d["ni_years"][-1], margin * sales, .01)
                power = case.get("cycle_earnings")
                if power:
                    if norm or path["margin_source"] != "forecast" or path["basis"] != "through_cycle":
                        raise ValueError("Conflicting through-cycle earnings bases")
                    from app.valuation_model.micron_cycle import MODEL, LEGACY_MODEL
                    if power["annual_sales"] != annual:
                        raise ValueError("Cycle sales differ from the funded projection")
                    if power["model"] == LEGACY_MODEL:
                        sales_per_share = sum(q["revenue"] / q["shares"] for q in funded) / 3
                        expected_eps = sales_per_share * margin
                        for field, expected in (("average_sales", sum(annual) / 3),
                                                ("average_sales_per_share", sales_per_share),
                                                ("sustainable_net_margin", margin)):
                            audit.compare("cycle_basis", f"{name} {field}", power[field], expected, 1e-8)
                    elif power["model"] == MODEL:
                        earnings = [sum(q["net_income"] for q in funded[i:i+4]) for i in (0,4,8)]
                        eps_path = [sum(q["net_income"]/q["shares"] for q in funded[i:i+4]) for i in (0,4,8)]
                        if (power["annual_net_income"] != earnings or power["annual_eps"] != eps_path
                                or power["annual_net_margins"] != [a/b for a,b in zip(earnings,annual)]):
                            raise ValueError("Cycle earnings differ from the funded quarters")
                        audit.compare("cycle_basis", name + " aggregate net margin",
                                      power["aggregate_net_margin"], sum(earnings) / sum(annual), 1e-9)
                        expected_eps = sum(q["net_income"] / q["shares"] for q in funded) / 3
                    else:
                        raise ValueError("Unknown cycle earnings model")
                    audit.compare("cycle_basis", name + " annualized EPS", power["eps"], expected_eps, 1e-8)
                    audit.compare("cycle_basis", name + " multiple EPS", eps, expected_eps, 1e-8)
                if norm:
                    target_sales = window_total(funded, _add_months(due,-12), due, "revenue")
                    audit.compare("cycle_basis", name + " target sales", norm["sales"], target_sales, .01)
                    audit.compare("cycle_basis", name + " normalized margin", norm["applied_margin"], norm["historical_margin"], 1e-9)
                    audit.compare("cycle_basis", name + " normalized EPS", eps,
                                  target_sales * norm["historical_margin"] / d["target_shares"], 1e-6)
            except (ValueError, TypeError, KeyError, ArithmeticError, IndexError) as exc:
                audit.add("block", "maturity", f"Cannot reconstruct {name} scale ({exc}).")
        if case.get("multiple_type") == "P/S" and case.get("multiple_value") is not None:
            ps = case.get("multiple_ps")
            sales = window_total(funded or [], _add_months(due, -12), due, "revenue")
            shares = (case.get("dcf") or {}).get("target_shares")
            if not numeric(ps) or not numeric(sales) or not numeric(shares) or shares <= 0:
                audit.add("block", "sales_basis", "Cannot reproduce sales or share basis.")
            else:
                audit.compare("sales_per_share", name + " sales basis", case.get("sales_per_share"), sales / shares, .00001)
                audit.compare("sales_leg", name + " sales multiple", case["multiple_value"], round(ps * sales / shares, 2), .005)
        if numeric(pe) and numeric(eps):
            audit.compare("multiple", name + " multiple leg", case.get("multiple_value"), round(eps * pe, 2), .005)
        for key in ("dcf", "dcf_operating"):
            dcf = case.get(key)
            if not dcf:
                if key == "dcf":
                    audit.add("block", "dcf_missing", f"No {name} cash-flow calculation.")
                continue
            label = f"{name} {key}"
            try:
                rate, growth = dcf["discount_rate"], dcf["terminal_growth"]
                if not numeric(rate) or not numeric(growth) or rate <= growth:
                    raise ValueError("discount must exceed terminal growth")
                ledger = []
                finance = key == "dcf" and dcf.get("financing")
                expected = None
                if finance:
                    financing_check(audit, case, at)
                if key == "dcf" and funded and "operating_cash_margin" in funded[0]:
                    expected = reconciled_rows(audit, case, at, name=name)
                drawn = peak = buffer = 0.
                reserve = case.get("operating_reserve") or {}
                for i, row in enumerate(dcf["cash_flows"]):
                    start, stop = iso(row["start"]), iso(row["end"])
                    if stop <= start or ledger and start != ledger[-1][1] or row["shares"] <= 0:
                        raise ValueError("nonconsecutive periods or invalid share count")
                    cash = row["value"]
                    if row["phase"] == "explicit":
                        quarter = case["funded_quarters"][i]
                        income = quarter["net_income"] if key == "dcf" else quarter["operating_income"] * .79
                        if key == "dcf" and "operating_cash_margin" in quarter:
                            for k in ("operating_cash_margin", "capex_margin"):
                                audit.compare("cash_budget", f"{name} {k}", quarter[k], expected[i][k], 1e-9)
                            cash = quarter["revenue"] * (expected[i]["operating_cash_margin"] -
                                                         expected[i]["capex_margin"]) - row["repurchase_cash"]
                        else:
                            cash = income * dcf["fcf_conversion"] - row["repurchase_cash"]
                        if finance:
                            audit.compare("cash_budget", label+" gross", row["reported_fcf"], cash, .01)
                            cash = 0.  # Traced to liquidity and debt service above.
                        elif key == "dcf":
                            gross = cash + row["repurchase_cash"]
                            if "set_aside" in quarter or "earmarked" in quarter:
                                from app.valuation_model.alphabet_cash import verified
                                if not (verified(reserve) or software_cash.verified(reserve)):
                                    raise ValueError("unverified cash set aside")
                                cumulative = need = 0.
                                for future in funded[i+1:]:
                                    cumulative += future["revenue"]*(future["capex_margin"]-future["operating_cash_margin"])
                                    need = max(need, cumulative)
                                move = (min(max(0., gross-drawn), max(0., need-buffer))
                                        if gross >= 0 else max(-buffer, gross))
                                buffer += move
                                audit.compare("capex_buffer", label+" set aside", quarter["set_aside"], move, .01)
                                audit.compare("capex_buffer", label+" balance", quarter["earmarked"], buffer, .01)
                                cash -= move
                                gross -= move
                                if abs(gross) < .0001:
                                    gross = 0.
                            if "new_capital" in quarter:
                                from app.valuation_model.alphabet_cash import verified, ISSUE_FRACTION, CALENDAR
                                if (not verified(reserve) or (case.get("cash_budget") or {}).get("calendar_capex") != CALENDAR
                                        or drawn or quarter.get("reserve_change") or "set_aside" not in quarter):
                                    raise ValueError("unverified external funding")
                                required = max(0., -gross)
                                audit.compare("dilution", label+" capital", quarter["new_capital"], required, .01)
                                audit.compare("dilution", label+" price", quarter["issue_price"],
                                              dcf["repurchase_reference_price"]*ISSUE_FRACTION, 1e-8)
                                audit.compare("dilution", label+" shares", quarter["issue_shares"]*quarter["issue_price"],
                                              required, .01)
                                if required and row["repurchase_cash"] > .01:
                                    raise ValueError("issuance cannot pay for repurchases")
                                gross += required
                                cash += required
                            opening = drawn
                            drawn = max(0., drawn - gross)
                            peak = max(peak, drawn)
                            if (drawn or opening) and (not reserve or "operating_cash_margin" not in quarter
                                    or i >= len(funded) - 4 or drawn > reserve["limit"] + .01):
                                raise ValueError("uncovered or persistent reserve draw")
                            audit.compare("reserve", label + " balance", quarter.get("reserve_drawn", 0.), drawn, .01)
                            audit.compare("reserve", label + " change", quarter.get("reserve_change", 0.), drawn - opening, .01)
                            cash += drawn - opening
                            if row["repurchase_cash"] < 0 or cash < -.01:
                                raise ValueError("repurchases exceed free cash after reserve restoration")
                        audit.compare("dcf_cash", label + " available cash", row["value"], cash, .01)
                        audit.compare("dcf_shares", label + " shares", row["shares"], quarter["shares"], .01)
                    per_share = cash / row["shares"]
                    audit.compare("dcf_cash", label + " per share", row["per_share"], per_share, .00001)
                    ledger.append((start, stop, per_share))
                if key == "dcf" and reserve:
                    if not iso(reserve["period"]) <= iso(reserve["filed"]) <= at or drawn or abs(buffer) > .01:
                        raise ValueError("invalid reserve dates or balance")
                    from app.valuation_model.alphabet_cash import verified
                    limit = .10 * reserve["cash"]
                    if software_cash.verified(reserve):
                        limit += (.8 * reserve["government"] - reserve["current_debt"]
                                  - reserve["current_leases"] - reserve["declared_dividend"])
                    if verified(reserve):
                        limit += (.8 * reserve["government"] - reserve["current_debt"]
                                  - reserve["equity_commitments"] - reserve["dividend_allowance"])
                        if "corporate_bonds" in reserve:
                            limit += .50 * reserve["corporate_bonds"]
                    audit.compare("reserve", label + " limit", reserve["limit"], limit, .01)
                    audit.compare("reserve", label + " peak", reserve["peak"], peak, .01)
                terminal = ledger[-1][2] * (1 + growth) / (rate - growth)
                audit.compare("terminal", label + " terminal value", dcf["terminal_value_per_share"], terminal, .0001)
                for day, field in ((at, "fair_value_per_share"), (due, "price_at_horizon")):
                    pv = terminal / (1 + rate) ** ((ledger[-1][1] - day).days / 365.25)
                    for start, stop, value in ledger:
                        fraction = min(1., max(0., (stop - day).days / (stop - start).days))
                        pv += value * fraction / (1 + rate) ** ((stop - day).days / 365.25)
                    audit.compare("discount", f"{label} {field}", dcf[field], round(pv, 2), .005)
                if key == "dcf" and case.get("retention"):
                    from app.valuation_model.memory_cash import retention
                    saved = case["retention"]
                    if retention(dcf, at, due, saved["declaration"]) != saved:
                        raise ValueError("Cash retained to target differs from the dated ledger")
                count += 1
            except (ValueError, ArithmeticError, TypeError, KeyError, IndexError) as exc:
                audit.add("block", "cash_ledger", f"Cannot reconcile {label} ({exc}).")
    audit.measures["dcf_paths"] = count


def peer_check(audit, method, cases, packet):
    basket = packet.get("peer_basket")
    anchor = method.get("comparable_anchor") or {}
    if not (basket or method.get("peer_aggregation") or anchor.get("aggregation")):
        return
    if (not basket or basket.get("basis") != "earnings_yield_v1"
            or basket["basis"] != method.get("peer_aggregation") or basket["basis"] != anchor.get("aggregation")):
        raise ValueError("Peer basis changed")
    inputs = basket["inputs"]
    original = {p["ticker"]:p for p in anchor["constituents"]}
    if len(inputs) < 2 or len(inputs) != len(original) or {p["ticker"] for p in inputs} != set(original):
        raise ValueError("Inconsistent peer set")
    total = sum(p["weight"] for p in inputs)
    for member in inputs:
        if min(member["price"],member["eps"],member["weight"]) <= 0 or any(
                original[member["ticker"]][k] != v for k,v in member.items()):
            raise ValueError("Peer close, EPS or weight changed")
        audit.compare("peer_pe", member["ticker"], member["pe"], member["price"]/member["eps"], 1e-7)
    pe = 1 / sum((p["weight"]/total)/p["pe"] for p in inputs)
    audit.compare("peer_pe", "Reviewed peer multiple", basket["pe"], pe, 1e-7)
    audit.compare("peer_pe", "Published peer multiple", anchor["pe"], pe, 1e-7)
    growth, margin = [sum(p[k]*p["weight"]/total for p in inputs) for k in ("revenue_growth","operating_margin")]
    for name,c in cases.items():
        if c.get("multiple") is None:
            continue
        adjustment = .75*(c["revenue_growth"]-growth) + .5*(c["operating_margin"]-margin)
        adjusted = pe*min(1.25,max(.75,1+adjustment))
        audit.compare("peer_pe", name+" P/E", c["multiple_pe"], adjusted, 1e-6)
        audit.compare("peer_pe", name+" multiple price", c["multiple"], c["eps_at_horizon"]*adjusted, .00501)


def annual_compensation_check(audit, method, cases, packet):
    from app.valuation_model.issuer_claims import check_issuance
    if check_issuance(method, cases, packet):
        return
    from app.valuation_model.compensation import ANNUAL_POLICY, annual_ratio
    proof = method.get("compensation_evidence") or {}
    reviewed = packet.get("compensation_evidence") or {}
    if (ANNUAL_POLICY not in (proof.get("policy"), reviewed.get("policy"))
            and not any("annual_sbc_ratio" in c for c in cases.values())):
        return
    ratio = annual_ratio(proof)
    data = proof["filing"]
    if (proof != reviewed or proof["source"] != data["source"] or proof["captured"] != data["captured"]
            or data["through"] != method["financial_end"] or iso(data["captured"]) > iso(method["valuation_date"])
            or (iso(method["valuation_date"]) - iso(data["through"])).days > 150):
        raise ValueError("Annual award expense differs from reviewed filing or forecast date")
    audit.compare("annual_sbc", "Reviewed award expense / sales", proof["ratio"], ratio, 1e-10)
    audit.compare("annual_sbc", "Funding expense / sales", method["share_funding"]["stock_comp_ratio"], ratio, 1e-10)
    for name, case in cases.items():
        audit.compare("annual_sbc", name + " DCF award expense / sales", case["annual_sbc_ratio"], ratio, 1e-10)


def pricing(audit, value, judge):
    from . import specialist
    method = value.get("method") or {}
    if specialist.identified(method):
        return specialist.prices(audit, value, judge)
    ready = method.get("status") == "ready"
    cases = value.get("scenarios") or {}
    packet = review_packet(method.get("scenario_packet") or {})
    target = value.get("price_target")
    if not ready and target is not None:
        audit.add("block", "unapproved_price", "Published price lacks an approved valuation.")
    earnings_check(audit, method)
    if not cases and not ready:
        return
    if set(cases) != set(CASES):
        audit.add("block", "cases", "Missing a complete set of scenario prices.")
        return
    try:
        annual_compensation_check(audit, method, cases, packet)
        peer_check(audit, method, cases, packet)
        if method.get("operating_check") or packet.get("operating_check"):
            evidence = method["operating_check"]
            if (evidence != packet["operating_check"] or evidence["version"] != method["assignment"]["check_policy"]
                    or evidence["price"] != value["price_at"]):
                raise ValueError("Operating P/E assumptions changed after review")
            for name, case in cases.items():
                if case["w_dcf"] != 1 or case["multiple_pe"] != evidence["pe"]:
                    raise ValueError("Inconsistent operating multiple or DCF weight")
                audit.compare("operating_pe", name+" price", case["multiple"],
                              evidence["price"] * evidence["second_eps"][name] / evidence["first_eps"], .00501)
        for name, case in cases.items():
            w = case["w_dcf"]
            if not numeric(w) or not 0 <= w <= 1:
                raise ValueError("invalid DCF weight")
            if method.get("selected") and w not in (0, 1):
                audit.add("block", "method_mix", "Selected valuation cannot average competing methods.")
            blend = w * case["dcf"] + (1 - w) * (case["multiple"] if w < 1 else 0)
            retained = case.get("retention")
            required = (method.get("cycle_diagnostic") or {}).get("eligible") is False
            if required != bool(retained) or retained != packet["cases"][name].get("retention"):
                raise ValueError("Missing or changed retained cash in the reviewed price")
            if retained:
                from app.valuation_model.memory_cash import VERSION
                if (w != 1 or case["multiple"] is not None or retained["version"] != VERSION
                        or retained["price"] != case["blended"]
                        or (method.get("assignment") or {}).get("cycle_model") != "memory-cycle-earnings-v2"):
                    raise ValueError("Invalid retained cash adjustment")
                blend += retained["retained_per_share"]
            audit.compare("blend", name + " price", case["blended"], round(blend, 2), .011)
            eps = case["eps_at_horizon"]
            if eps > 0:
                audit.compare("implied_pe", name + " implied P/E", case["implied_forward_pe"],
                              round(case["blended"] / eps, 2), .005)
            elif case.get("implied_forward_pe") is not None:
                audit.add("block", "implied_pe", f"{name} P/E requires positive forward EPS.")
            shown = packet["cases"][name]
            if shown["target"] != case["blended"] or shown["implied_forward_pe"] != case["implied_forward_pe"]:
                audit.add("block", "case_review", f"{name} target or P/E differs from the packet the judge received.")
        if method.get("selected"):
            from app.assessments.differences import disagreement
            base = cases["base"]
            # Presentation can repeat the already reviewed sensitivity under the
            # displayed disagreement. No other difference is allowed.
            displayed = review_packet({"disagreement": method.get("disagreement"),
                                       "multiple_check": packet.get("multiple_check")})
            if (any(method.get(k) != packet.get(k) for k in ("assignment", "selected"))
                    or displayed.get("disagreement") != packet.get("disagreement")):
                audit.add("block", "method_review", "The assigned method or disagreement changed after review.")
            cycle_version = (method.get("assignment") or {}).get("cycle_model")
            if cycle_version and (base.get("multiple") is not None or base.get("cycle_earnings")):
                from statistics import median
                from app.valuation_model.bridge import _history
                from app.valuation_model.micron_cycle import MODEL, LEGACY_MODEL, comparison
                anchor = method["comparable_anchor"]
                ratios = _history(anchor, method["price_date"])
                if (cycle_version not in (MODEL, LEGACY_MODEL) or not ratios or anchor.get("model") != cycle_version
                        or anchor["cutoff"] != method["price_date"]
                        or any(not row["date"] < row["realized_through"] <= row["last_filing"] <= anchor["cutoff"]
                               for row in anchor["samples"])):
                    raise ValueError("Unverified through-cycle calibration")
                pe = median(ratios)
                audit.compare("cycle_basis", "Cycle multiple", anchor["multiple"], pe, 1e-8)
                eligible = True
                if cycle_version == MODEL:
                    diagnostic = comparison(anchor, cases)
                    if diagnostic != method["cycle_diagnostic"] or diagnostic != packet["cycle_diagnostic"]:
                        raise ValueError("Cycle eligibility or historical sensitivity changed")
                    eligible = diagnostic["eligible"]
                for name, case in cases.items():
                    reviewed = packet["cases"][name]["cycle_earnings"]
                    if case.get("cycle_earnings") != reviewed or reviewed["model"] != cycle_version:
                        raise ValueError("Changed cycle earnings basis")
                    if not eligible:
                        if case["w_dcf"] != 1 or case["multiple"] is not None or case["multiple_pe"] is not None:
                            raise ValueError("A diagnostic P/E cannot affect the issued target")
                        continue
                    if case["w_dcf"] != 0:
                        raise ValueError("Changed cycle method")
                    audit.compare("cycle_basis", name + " matched multiple", case["multiple_pe"], pe, 1e-8)
                    audit.compare("cycle_basis", name + " reviewed price", case["multiple"],
                                  round(pe * reviewed["eps"], 2), .005)
            compared = base["dcf"]
            if (method.get("market_model") or packet.get("market_model")
                    or (method.get("assignment") or {}).get("price_model")):
                from app.valuation_model.alphabet_market import MODEL as ALPHABET
                from app.valuation_model.eaton_market import MODEL as EATON
                from app.valuation_model.amat_market import MODEL as APPLIED
                from app.valuation_model.nvidia_market import MODEL as NVIDIA
                from app.valuation_model.software_market import MODELS as SOFTWARE
                model = (method.get("assignment") or {}).get("price_model")
                if model == NVIDIA:
                    from .nvidia_market import prices
                elif any(model == version for version, _, _ in SOFTWARE.values()):
                    from .software_market import prices
                elif model in (EATON, "etn-cash-1"):
                    from .eaton_market import prices
                elif model == APPLIED:
                    from .amat_market import prices
                elif model == ALPHABET:
                    from .alphabet_market import prices
                else:
                    from .amazon import prices
                prices(audit, value, cases, packet)
                compared = base["check_price"]
            if disagreement(compared, base.get("multiple"), value.get("price_at")) != bool(method.get("disagreement")):
                audit.add("block", "method_spread", "The base-case method disagreement was not reproduced.")
            if len({c["w_dcf"] for c in cases.values()}) != 1:
                audit.add("block", "method_switch", "All scenarios must use the same primary method.")
            for name, case in cases.items():
                if (packet["cases"][name].get("multiple_target") != case["multiple"]
                        or packet["cases"][name].get("dcf_target") != case["dcf"]):
                    audit.add("block", "method_legs", "A competing method changed after review.")
        audit.measures["priced_cases"] = len(cases)
        if not cases["bear"]["blended"] <= cases["base"]["blended"] <= cases["bull"]["blended"]:
            audit.add("block" if ready else "review", "case_order", "Scenario prices cross. Inspect margins, dilution and cash conversion.")
        if not ready:
            return
        issue = check_review(judge, packet)
        if issue or judge.get("reviewed_scenarios") != packet:
            audit.add("block", "case_review", issue or "Published cases differ from the judge's review.")
        weights = value["probabilities"]
        if any(not numeric(weights[k]) or not 0 <= weights[k] <= 1 for k in CASES):
            raise ValueError("invalid probabilities")
        audit.compare("probability", "Sum of weights", sum(weights[k] for k in CASES), 1, .00001)
        for name in CASES:
            audit.compare("weight", name + " probability", weights[name],
                          (judge.get("scenario_probabilities") or {}).get(name), .001)
        price = sum(weights[k] * cases[k]["blended"] for k in CASES)
        fair = sum(weights[k] * cases[k]["dcf_today"] for k in CASES)
        audit.compare("weighted_price", "Weighted target", target, round(price, 2), .005)
        audit.compare("fair_value", "Present fair value", value["fair_value"], round(fair, 2), .005)
        audit.compare("upside", "Price change", value["upside"], round(price/value["price_at"] - 1, 4), .00005)
        audit.measures.update(weighted_target=round(price, 2), fair_value=round(fair, 2))
        if _add_months(iso(value["as_of"]), value["horizon_months"]) != iso(method["target_date"]):
            audit.add("block", "target_date", "House target date does not match its horizon.")
    except (ValueError, ArithmeticError, TypeError, KeyError, AttributeError) as exc:
        audit.add("block", "valuation_missing", f"Unable to check valuation inputs ({exc}).")


def decision(audit, verdict, body, judge, value):
    review = judge.get("adjusted_eps_review") or {}
    if judge.get("adjusted_eps_review_required"):
        audit.add("existing", "adjusted_eps", review.get("summary") or
                  "Existing adjusted EPS evidence hold. Check restatements and like-for-like periods.")
    elif review.get("status") == "warning":
        audit.add("review", "adjusted_eps_context", review["summary"])
    if body.get("status") != "ready":
        issue = next(iter(body.get("issues") or []), "No approved house target.")
        audit.add("existing", "withheld", issue[:250])
    targets = body.get("targets") or []
    expected = value.get("price_target")
    if expected is not None:
        if targets != [{"date": (value.get("method") or {}).get("target_date"), "usd": expected}]:
            audit.add("block", "published_target", "The released price or horizon differs from the approved target.")
        if numeric(value.get("price_at")):
            audit.compare("published_quote", "Reference price", body.get("price_at"), value["price_at"], .005)
        else:
            audit.add("gap", "no_reference", "Missing house price reference.")
    elif targets:
        audit.add("block", "published_target", "Price published despite a withheld valuation.")
    if verdict in ("BUY", "STRONG_BUY") and not targets:
        audit.add("review", "unpriced_buy", "Positive entry decision without an approved house target. Review its valuation basis.")
    if numeric(expected) and numeric(body.get("price_at")):
        if (verdict in ("BUY", "STRONG_BUY") and expected < body["price_at"] or
                verdict in ("SELL", "REDUCE") and expected > body["price_at"]):
            audit.add("review", "stance", "Target price direction and action disagree. Check horizon and business risks.")
