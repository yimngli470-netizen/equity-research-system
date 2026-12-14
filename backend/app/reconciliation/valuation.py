"""Price arithmetic is independent of how plausible the assumptions are."""
from .audit import CASES, iso, numeric
from app.valuation_model.review import check_review
from app.valuation_model.economics import window_total
from app.forecast.model import _add_months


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
                drawn = peak = 0.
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
                            terms = case["valuation_inputs"]
                            for k in ("operating_cash_margin", "capex_margin"):
                                audit.compare("cash_budget", f"{name} {k}", quarter[k], terms[k][i // 4], 1e-9)
                            cash = quarter["revenue"] * (terms["operating_cash_margin"][i // 4] -
                                                         terms["capex_margin"][i // 4]) - row["repurchase_cash"]
                        else:
                            cash = income * dcf["fcf_conversion"] - row["repurchase_cash"]
                        if key == "dcf":
                            gross = cash + row["repurchase_cash"]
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
                    if not iso(reserve["period"]) <= iso(reserve["filed"]) <= at or drawn:
                        raise ValueError("invalid reserve dates or balance")
                    audit.compare("reserve", label + " limit", reserve["limit"], .10 * reserve["cash"], .01)
                    audit.compare("reserve", label + " peak", reserve["peak"], peak, .01)
                terminal = ledger[-1][2] * (1 + growth) / (rate - growth)
                audit.compare("terminal", label + " terminal value", dcf["terminal_value_per_share"], terminal, .0001)
                for day, field in ((at, "fair_value_per_share"), (due, "price_at_horizon")):
                    pv = terminal / (1 + rate) ** ((ledger[-1][1] - day).days / 365.25)
                    for start, stop, value in ledger:
                        fraction = min(1., max(0., (stop - day).days / (stop - start).days))
                        pv += value * fraction / (1 + rate) ** ((stop - day).days / 365.25)
                    audit.compare("discount", f"{label} {field}", dcf[field], round(pv, 2), .005)
                count += 1
            except (ValueError, ArithmeticError, TypeError, KeyError, IndexError) as exc:
                audit.add("block", "cash_ledger", f"Cannot reconcile {label} ({exc}).")
    audit.measures["dcf_paths"] = count


def pricing(audit, value, judge):
    method = value.get("method") or {}
    ready = method.get("status") == "ready"
    cases = value.get("scenarios") or {}
    packet = method.get("scenario_packet") or {}
    target = value.get("price_target")
    if not ready and target is not None:
        audit.add("block", "unapproved_price", "Published price lacks an approved valuation.")
    if not cases and not ready:
        return
    if set(cases) != set(CASES):
        audit.add("block", "cases", "Missing a complete set of scenario prices.")
        return
    try:
        for name, case in cases.items():
            w = case["w_dcf"]
            if not numeric(w) or not 0 <= w <= 1:
                raise ValueError("invalid DCF weight")
            if method.get("selected") and w not in (0, 1):
                audit.add("block", "method_mix", "Selected valuation cannot average competing methods.")
            blend = w * case["dcf"] + (1 - w) * (case["multiple"] if w < 1 else 0)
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
            if any(method.get(k) != packet.get(k) for k in ("assignment", "selected", "disagreement")):
                audit.add("block", "method_review", "The assigned method or disagreement changed after review.")
            if disagreement(base["dcf"], base.get("multiple"), value.get("price_at")) != bool(method.get("disagreement")):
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
    if judge.get("adjusted_eps_review_required"):
        audit.add("existing", "adjusted_eps", "Existing adjusted EPS evidence hold. Check restatements and like-for-like periods.")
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
