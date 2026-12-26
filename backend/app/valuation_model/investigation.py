"""Read-only challenge to a published House valuation, outside the decision pipeline.

A dated quote is a hurdle, never a forecast. Only compare unweighted prices
for the same horizon within the same reviewed packet. Later filing evidence
can make a new calculation possible but cannot revise that packet in place.
"""
from datetime import date, datetime
from math import isclose
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy import and_, select
from sqlalchemy.orm import aliased

from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentReport, AssessmentRun
from .amazon_lenses import equity_factor
from .compensation import annual_basis, supplement
from .economics import number
from .routes import route_for
from .specialist import instrument_basis, specialist_check


CASES = ("bear", "base", "bull")


def _positive(*values):
    return all((number(v) or 0) > 0 for v in values)


def _usd(n):
    for unit, suffix in ((1e9, "B"), (1e6, "M")):
        if abs(n) >= unit:
            return f"${n / unit:,.2f}{suffix}"
    return f"${n:,.2f}"


def _check(label, value, detail):
    return dict(label=label, value=value, detail=detail)


def _card(kind, title, question, finding, test, checks, basis, *, limited=False):
    return dict(kind=kind, title=title, question=question, finding=finding, test=test,
                checks=checks, basis=basis, reference_only=True, status="limited" if limited else "measured")


def _incomplete(basis, why="The publication lacks a reconciled quote or complete dated cases."):
    return _card("evidence", "Incomplete evidence", "Can the estimate be reproduced?", why,
                 "Refresh the missing inputs and run the full calculation before relying on a target.",
                 [], basis, limited=True)


def _compensation(ticker, rows, today, basis):
    # Do not substitute zero, smooth across missing periods, or import later
    # financial rows. Recheck only the exact quarters in the starting packet.
    sample = rows[:8]
    missing = [r["period_end_date"] for r in sample if number(r.get("stock_based_comp")) is None]
    checks = [_check("Missing compensation", str(len(missing)), ", ".join(missing) or "Check sales and period continuity.")]
    if len(sample) == 8 and all(_positive(r.get("revenue")) for r in sample):
        inputs = [SimpleNamespace(**dict(r, ticker=ticker, period_end_date=date.fromisoformat(r["period_end_date"]),
                                         filed_date=date.fromisoformat(r["filed_date"]))) for r in sample]
        try:
            adjusted, proof = supplement(ticker, inputs, today)
        except ValueError:
            proof = None
        if proof:
            ratio = sum(r.stock_based_comp for r in adjusted) / sum(r.revenue for r in adjusted)
            checks.append(_check("Reconciled compensation / sales", f"{ratio:.2%}",
                                 f"Eight quarters to {sample[0]['period_end_date']}. Filing supplement observed {proof['captured']}."))
            return dict(_card("compensation", "Filing bridge available", "Can dilution be modeled now?",
                         f"A separate filing check reconciles compensation at {ratio:.2%} of sales.",
                         "Rebuild the share count and repurchase budget in a new valuation. The old report stays unchanged.",
                         checks, f"{basis} · Supplement checked {today}"), compensation_ready=True)
        if len(rows) >= 11 and len(missing) == 8:
            try:
                extra = [SimpleNamespace(**dict(r, ticker=ticker, period_end_date=date.fromisoformat(r["period_end_date"]),
                                               filed_date=date.fromisoformat(r["filed_date"]))) for r in rows[8:11]]
                annual = annual_basis(ticker, inputs + extra, today)
            except (KeyError, TypeError, ValueError):
                annual = None
            if annual:
                checks.append(_check("Two-year award expense / sales", f"{annual['ratio']:.3%}", annual["source"]))
                return dict(_card("compensation", "Annual expense estimate", "Can dilution be modeled now?",
                             annual["basis"], "Rebuild shares and repurchases in a new forecast. The original report stays unchanged.",
                             checks, f"{basis} · Annual evidence observed {annual['captured']}", limited=True),
                            compensation_ready=True)
    if missing:
        checks.append(_check("Filing evidence", "Expense required",
                             "Reconcile the same eight quarters to two annual totals. Tax withholding, proceeds "
                             "and the value of shares issued are different from compensation expense."))
    return _card("compensation", "Dilution unresolved", "What would it cost to offset share awards?",
                 "The filing inputs for compensation as a share of sales are incomplete. Treating missing awards as zero would understate dilution risk.",
                 "Reconcile the quarterly expense to annual disclosures, then retest shares and repurchases.",
                 checks, basis, limited=True)


def _funding(method, rows, day, basis):
    gap = method.get("tail_funding_gap") or {}
    if _positive(gap.get("shortfall")) and gap.get("scenario") in CASES:
        deficits = gap["shortfalls"]
        if not deficits or not all(_positive(d["deficit"]) for d in deficits) or not isclose(
                sum(d["deficit"] for d in deficits), gap["shortfall"], abs_tol=.01):
            return _incomplete(basis, "The individual financing gaps do not add up to the reported total.")
        checks = [_check(f"Through {d['end']}", _usd(d["deficit"]),
                         "Additional cash required in this period under cash settlement.") for d in deficits]
        cash, shortfall = gap.get("filed_cash"), gap["shortfall"]
        if _positive(cash):
            checks.append(_check("Scale of deficit", f"{shortfall / cash:.1%}",
                                 f"Of gross cash at {gap['cash_period']}. Availability is unverified."))
        # The explicit path permits dilution. The tail freezes shares. Quantify
        # the switch without treating a counterfactual issue as available cash.
        comparison = ""
        funding = method.get("share_funding") or {}
        packet = method.get("scenario_packet") or {}
        price = number(funding.get("reference_price"))
        if (_positive(price) and price == packet.get("price") and packet.get("tail_funding_gap") == gap
                and packet.get("price_date") == str(day) == method.get("price_date")
                and _positive(gap.get("final_explicit_year_cash"), gap.get("final_explicit_year_compensation"))):
            shares = shortfall / price
            amount = f"{shares/1e6:,.2f}M" if shares >= 1e6 else f"{shares:,.0f}"
            comparison = f" At the original {_usd(price)}, that is equivalent to {amount} shares."
            checks.extend([
                _check("Final forecast year", _usd(gap["final_explicit_year_cash"]),
                       f"Cash before settling {_usd(gap['final_explicit_year_compensation'])} of share awards. "
                       "The later cash payout changes as the business matures."),
                _check("Equity equivalent", f"{amount} shares",
                       "Shortfall divided by the original price. A sensitivity only. Recalculate dilution and "
                       "cash per share before valuing a different award policy.")])
        return _card("funding", "Unfunded compensation", "Can future cash cover the assumed cost of share awards?",
                     f"The {gap['scenario']} case needs {_usd(shortfall)} more cash once the model freezes shares."
                     + comparison,
                     "Test a funded cash settlement against continued dilution. Either path changes cash per share.",
                     checks, basis, limited=True)

    first = ((method.get("cash_plan") or {}).get("first_quarters") or {})
    # This can establish a first-quarter minimum only, never the whole path.
    for name in ("base", "bull", "bear"):
        q = first.get(name) or {}
        if not _positive(q.get("capex"), q.get("operating")) or q["capex"] <= q["operating"]:
            continue
        draw = q["capex"] - q["operating"]
        checks = [_check("Operating cash less capex", f"−{_usd(draw)}",
                         f"{_usd(q['operating'])} less {_usd(q['capex'])} through {q['end']}.")]
        finding = f"The {name} case needs {_usd(draw)} before buybacks in the first forecast quarter."
        row = rows[0] if rows else {}
        if (row.get("source") == "edgar" and _positive(row.get("cash_and_equivalents"))
                and row.get("filed_date") and str(day) >= row["filed_date"] >= row["period_end_date"]
                and row["period_end_date"] == method.get("financial_end")
                and (day - date.fromisoformat(row["period_end_date"])).days <= 150
                and not method.get("financing") and not (method.get("assignment") or {}).get("price_model")):
            reserve = .10 * row["cash_and_equivalents"]
            checks.append(_check("Conditional reserve", _usd(reserve),
                                 f"10% stress limit on gross cash at {row['period_end_date']}. Availability is unverified."))
            if draw > reserve:
                finding += f" Assuming 10% of reported cash is available, the gap is {_usd(draw - reserve)}."
                checks.append(_check("Minimum cash needed", f"{draw / row['cash_and_equivalents']:.1%}",
                                     "Share of gross cash needed in quarter one, before buybacks and other claims. "
                                     "Later cash generation cannot cover an earlier payment."))
                checks.append(_check("Capex ceiling", _usd(q["operating"] + reserve),
                                     "At fixed operating cash and full use of the conditional reserve."))
        return _card("funding", "Funding shortfall", "Can operating cash and verified liquidity cover investment?",
                     finding, "Check the timing of purchases, committed cash and financing costs across every quarter.",
                     checks, basis, limited=True)
    return _incomplete(basis, "The funding test failed without a reproducible period-by-period shortfall.")


def _specialist(reference, today, basis):
    if not reference or reference.get("unavailable"):
        return _incomplete(basis, (reference or {}).get("summary") or "The specialist inputs are missing.")
    through = reference.get("through")
    if not through or date.fromisoformat(through) > today:
        return _incomplete(basis)
    checks = []
    outlook = reference.get("outlook") or {}
    if outlook.get("role") == "sensitivity_only" and outlook.get("as_of") == through:
        cases = outlook["cases"]
        if set(cases) == set(CASES) and all(_positive(cases[n]["price"]) for n in CASES):
            checks.append(_check("Unweighted specialist cases", " / ".join(_usd(cases[n]["price"]) for n in CASES),
                                 f"Bear, base and bull through {outlook['through']}. Research only."))
    if _positive(reference.get("price_book")):
        question = "What return on common equity would justify this price?"
        finding = f"At {reference['price_book']:.2f}× book, a 10% equity cost requires {reference['price_book'] * .10:.1%} ROE with flat book value and full payout."
        test = "Check loss provisions, retained capital, dilution and credit performance before using a bank valuation."
    elif _positive(reference.get("trailing_pe")):
        question = "How much earnings power backs each listed share?"
        finding = reference["summary"]
        test = "Match reporting currency, listing ratio and FX to the same close before testing future growth."
    elif number(reference.get("premium")) is not None:
        question = "What drives returns beyond the fund’s NAV?"
        finding = reference["summary"]
        test = "Recheck holdings, FX, fees and distributions before using the scenarios."
    else:
        return _incomplete(basis)
    if reference.get("outlook_issue"):
        checks.append(_check("Outlook", "Incomplete", reference["outlook_issue"]))
    return _card("specialist", reference["title"], question, finding, test, checks,
                 f"Separate specialist check {today} · Reference close {through} · No House target", limited=True)


def _amazon(market, close, day, checks, basis):
    c = market["cases"]["base"]
    if (market["quote_date"] != str(day) or market["spot"] != close
            or not _positive(c["sales"][2], c["final_shares"]) or number(c["growth"]) is None or c["growth"] <= -1):
        return _incomplete(basis)
    # Reproduce the frozen growth and discount convention. Then independently
    # change only the speed of the cash-margin ramp.
    args = (c["sales"][2], c["final_shares"], c["growth"], .12)
    factor, terminal, _ = equity_factor(*args)
    required = close / factor
    if not isclose(required, c["required_margins"]["12"], abs_tol=1e-7):
        return _incomplete(basis, "The stored cash hurdle does not reconcile to the forecast and dated close.")
    faster = close / equity_factor(*args, ramp=5)[0]
    checks += [_check("Earlier cash generation", f"{faster:.1%}",
                      "Required owner cash margin if reached in year five instead of year seven, holding sales fixed."),
               _check("Terminal contribution", f"{terminal:.1%}",
                      "Share of modeled value after year ten. Post-forecast dilution is offset from cash."),
               _check("Operating assumptions", f"AWS {c['aws_growth']:+.0%}",
                      f"First-year AWS sales growth. Total sales grow {c['growth']:.0%} in years four and five, then slow to 3% by year ten.")]
    return _card("owner_cash", "Growth and reinvestment", "What growth and cash returns would justify Amazon’s price?",
                 f"With three years of retained cash, a 12% annual return requires {required:.1%} of sales available to owners by year seven.",
                 "Compare AWS utilization and operating cash after capacity spending, financing and dilution with this hurdle.",
                 checks, basis)


def _alphabet_capex(packet, market, close, day, checks, basis):
    """Compare calendar-year spending in like units, not the rolling 12-month price model."""
    from .alphabet_cash import PERIOD, SOURCE, guidance
    guide = guidance()
    plan = packet.get("cash_plan") or {}
    data = market["cases"]
    if (market.get("period") != PERIOD or market.get("source") != SOURCE
            or market.get("spot") != close or market.get("quote_date") != str(day)
            or market.get("units") != "USD millions and millions of shares, except per-share prices"
            or (plan.get("guidance") or {}).get("capex_margin") != guide or set(data) != set(CASES)
            or guide["date"] > str(day)):
        return _incomplete(basis, "Check the spending guidance, reporting units and dated price.")
    amounts = {}
    missing = []
    for k in CASES:
        item, case = data[k], packet["cases"][k]
        projected = number(item.get("fy2027_capex"))
        if not _positive(projected) or item.get("primary") != case["target"]:
            return _incomplete(basis, "The spending paths do not match the valuation scenarios.")
        total = projected * 1e6
        explicit = (case.get("valuation_inputs") or {}).get("fy2027_capex_usd")
        if explicit is None:
            missing.append(k)
        elif not _positive(explicit) or not isclose(explicit, total, abs_tol=.01):
            return _incomplete(basis, "The annual capex assumption differs from the funded calendar-year total.")
        amounts[k] = total
    above = [name for name, value in amounts.items() if value > guide["high"]]
    checks.append(_check("Calendar 2027 capex", " / ".join(_usd(x) for x in amounts.values()),
                         "Bear, base and bull spending. The issuer gave a direction for 2027. "
                         "These amounts are modeled, separate from the rolling four-quarter spending budget."))
    if missing:
        checks.append(_check("Annual assumptions", "Derived from quarterly margins",
                             "Explicit calendar 2027 spending estimates were absent in " + ", ".join(missing) + "."))
    for row in (packet.get("cash_stress") or {}).get("tests", []):
        if (str(row.get("test")).startswith("FY2027 capex ") and row.get("target") is None and row.get("blocked")):
            checks.append(_check(row["test"], "Unpriced", row["blocked"]))
    if amounts["base"] > guide["annual"]:
        return None  # Do not carry a previous spending conflict into a refreshed forecast.
    movement = amounts["base"]/guide["annual"] - 1
    if above:
        detail = f" Above the 2026 high of {_usd(guide['high'])} in {', '.join(above)} only."
    else:
        detail = f" No case exceeds the 2026 high of {_usd(guide['high'])}."
    return _card("capital", "Spending assumption", "Can capacity spending rise while cash generation recovers?",
                 f"The 2027 base assumes {_usd(amounts['base'])} of capex, {movement:+.1%} versus the 2026 "
                 f"guidance midpoint of {_usd(guide['annual'])}." + detail,
                 "Both multiples use pre-capex metrics. Rebuild the calendar-year spending and financing paths "
                 "against the issuer’s expected increase before weighting the cases.", checks, basis, limited=True)


def _challenge(packet, close, day, review, basis, *, stress=None):
    cases = packet["cases"]
    due = packet["target_date"]
    values = [cases[n]["target"] for n in CASES]
    if (packet["price"] != close or packet["price_date"] != str(day) or date.fromisoformat(due) <= day
            or set(cases) != set(CASES) or not _positive(*values) or values != sorted(values)):
        return _incomplete(basis)
    lo, base, hi = values
    checks = [_check("Unweighted cases", " / ".join(map(_usd, values)),
                     f"Bear, base and bull for {due}. These are conditional prices.")]
    basis += f" · Cases for {due} · Price gaps do not predict losses or gains."
    case = cases["base"]
    # The alternative must be a separate method applied to that same
    # forecast and horizon. Never compare today's fair value to a future case.
    dcf, multiple = case.get("dcf_target"), case.get("multiple_target")
    outside = False
    if _positive(dcf, multiple):
        checks.append(_check("DCF and multiple", f"{_usd(dcf)} / {_usd(multiple)}",
                             "Same base case and target date. The estimates share operating assumptions."))
        outside = min(dcf, multiple) < lo or max(dcf, multiple) > hi
        if outside:
            checks.append(_check("Model limitation", "Outside range",
                                 "The unweighted cases exclude a same-date alternative. Test model choice before relying on the range."))
    trials = (stress or {}).get("tests") or []
    if (trials and _positive(dcf) and trials[0].get("test") == "base"
            and trials[0].get("target") == dcf):
        priced = [x for x in trials[1:] if _positive(x.get("target"))]
        if priced:
            trial = max(priced, key=lambda x: abs(x["target"] - dcf))
            misses = len(trials) - 1 - len(priced)
            checks.append(_check("Largest single change", _usd(trial["target"]),
                                 f"{trial['test']} moves the base DCF by {trial['target'] / dcf - 1:+.1%}. "
                                 f"{len(priced)} stresses priced, {misses} blocked."))
    review_test = (review or {}).get("resolution_test")
    if review_test:
        checks.append(_check("House review", "Next test", review_test))
    market = packet.get("market_model") or {}
    if market.get("version") == "amzn-segments-1":
        return _amazon(market, close, day, checks, basis)
    if market.get("version") == "googl-operating-1":
        spending = _alphabet_capex(packet, market, close, day, checks, basis)
        if spending:
            return spending
    sales = (packet.get("multiple_check") or {}).get("sales_test") or {}
    if _positive(sales.get("target_sales"), sales.get("equivalent_ps"), sales.get("flat_price_sales"), multiple):
        flat = sales["target_sales"] * close / multiple
        if isclose(flat, sales["flat_price_sales"], rel_tol=.001):
            checks.append(_check("Flat price sales hurdle", _usd(flat),
                                 f"Against {_usd(sales['target_sales'])} in the base year at {sales['equivalent_ps']:.2f}× sales and fixed shares."))
            norm = case.get("normalized_pe") or {}
            margin = norm.get("applied_margin")
            pe = case.get("applied_earnings_multiple")
            if (outside and _positive(pe, margin, dcf) and norm.get("historical_margin") == margin
                    and norm.get("sales") == sales["target_sales"]
                    and isclose(pe * margin, sales["equivalent_ps"], rel_tol=.001)):
                checks.append(_check("Equivalent price / sales", f"{pe * margin:.2f}×",
                    f"{pe:.2f}× earnings times {margin:.1%} margin. Applying the same margin to history "
                    "and the forecast cancels its effect on the price."))
                return _card("cycle", "Timing of the cycle", "Can target-year sales last through the cycle?",
                    f"The earnings multiple effectively prices one year of sales at {pe * margin:.2f}× "
                    f"({_usd(multiple)} per share). The DCF includes later reinvestment and cash flows "
                    f"({_usd(dcf)}). One method falls outside the scenario range.",
                    "Test through-cycle sales, margins and funding against the issuer’s capacity and demand. "
                    "Review new scenarios before assigning weights.", checks, basis)
    hurdle = packet.get("reverse_dcf") or {}
    if (hurdle.get("price") == close and number(hurdle.get("required_growth")) is not None
            and _positive(hurdle.get("mature_income"), hurdle.get("year_three_income"), hurdle.get("years"))
            and date.fromisoformat(hurdle["as_of"]) >= day and date.fromisoformat(hurdle["end"]) > day):
        growth = (hurdle["mature_income"] / hurdle["year_three_income"]) ** (1 / hurdle["years"]) - 1
        need = hurdle["required_growth"]
        checks.append(_check("Growth difference", f"{(need - growth) * 100:+.1f} pp",
                             f"Required constant net income growth less the modeled compound rate for {hurdle['years']} years after year three."))
        maturity = case.get("maturity") or {}
        if (_positive(maturity.get("sales"), maturity.get("income"))
                and isclose(maturity["income"], hurdle["mature_income"], abs_tol=.51)
                and -1 < need <= 1 and 1 <= hurdle["years"] <= 12):
            required_income = hurdle["year_three_income"] * (1 + need) ** hurdle["years"]
            checks.append(_check("Required mature net margin", f"{required_income / maturity['sales']:.1%}",
                                 f"At {_usd(maturity['sales'])} of projected sales, that growth path ends at "
                                 f"{_usd(required_income)} of profit versus {_usd(maturity['income'])} in the base case."))
        checks.append(_check("Cash assumptions", f"{hurdle['rate']:.1%} equity cost",
                             f"Terminal growth {hurdle['stable_growth']:.1%}. Hold cash conversion and shares fixed. "
                             "The timing of growth can also affect value."))
        return _card("growth", "Cash-flow hurdle", "What earnings growth would justify the dated close?",
                     f"After year three, the cash model needs {need:.1%} annual net income growth through {hurdle['end']}. The base case compounds at {growth:.1%}.",
                     ("A same-date alternative sits outside the range. " if outside else "") +
                     "Check how much growth survives reinvestment, margin changes and dilution.",
                     checks, basis)
    eps = case.get("forward_gaap_eps")
    if _positive(eps):
        checks.append(_check("Forward GAAP EPS", _usd(eps), "Earnings for the twelve months following the scenario date."))
        return _card("earnings", "Earnings hurdle", "What multiple would keep the share price flat?",
                     f"At the base earnings estimate, a flat price implies {close/eps:.1f}× forward earnings versus {base/eps:.1f}× implied by the base case.",
                     "Check the forecast margin and share count. Both multiples are outputs of this comparison.",
                     checks, basis)
    return _card("range", "Scenario limits", "Do the scenarios span the dated close?",
                 f"The close lies {'inside' if lo <= close <= hi else 'outside'} the unweighted range.",
                 "Check cash needs and normalized profitability before interpreting these scenarios.", checks, basis, limited=True)


async def investigate(db, publications: dict[str, str], *, today=None):
    """One batch of frozen inputs. Only a specialist listing needs local reference checks."""
    if not publications:
        return {}
    today = today or datetime.now(ZoneInfo("America/New_York")).date()
    run, report, evidence = AssessmentRun, AssessmentReport, ResearchEvidence
    starting = aliased(ResearchEvidence)
    query = (select(run.ticker, run.id, run.as_of, report.body,
                    evidence.payload["valuation"]["method"], starting.payload["financials"],
                    and_(evidence.payload["starting_evidence"].astext == run.evidence_id,
                         evidence.payload["decision"] == report.body))
             .select_from(run).join(report, report.run_id == run.id)
             .join(evidence, evidence.id == report.evidence_id)
             .join(starting, starting.id == run.evidence_id)
             .where(run.id.in_(list(publications.values())), report.author == "house",
                    report.status == "published"))
    out = {}
    for ticker, key, at, body, method, rows, linked in await db.execute(query):
        if publications.get(ticker) != key or at > today:
            continue
        basis = f"House report {at}"
        try:
            if not linked or any(x.get("level") == "block" for x in
                                 (body.get("reconciliation") or {}).get("findings", [])):
                out[ticker] = _incomplete(basis)
                continue
            method = method or {}
            route = route_for(ticker) or {}
            if route.get("profile") in ("bank", "fund") or route.get("reporting_currency"):
                result = await specialist_check(db, ticker, route, today)
                out[ticker] = _specialist(result, today, basis)
                instrument = instrument_basis(result, ticker, route, today)
                if instrument:
                    saved = method.get("reference_check") or {}
                    original = saved.get("outlook") or {}
                    # Cases observed after the House report are useful diagnostics only.
                    instrument["same_inputs"] = bool(
                        instrument["valid"] and saved.get("source_hash") == instrument["source"]
                        and original.get("inputs_hash") == instrument["plan"]
                        and saved.get("through") == instrument["through"]
                        and saved.get("weights_date") == instrument["period"]
                        and saved.get("captured") == instrument["captured"]
                        and method.get("assignment") == route == body.get("assignment")
                        and body.get("price_date") == method.get("price_date"))
                    if body.get("specialist_id"):
                        from .specialist_pricing import pricing_route
                        approved = body.get("specialist_basis") or {}
                        instrument["same_inputs"] = bool(
                            instrument["valid"] and approved.get("valid")
                            and all(approved.get(k) == instrument.get(k)
                                    for k in ("kind", "ticker", "period", "source", "plan", "captured"))
                            and method.get("assignment") == pricing_route(ticker, route) == body.get("assignment")
                            and body.get("price_date") == method.get("price_date")
                            and (instrument["through"] != approved.get("through")
                                 or result.get("matched_fx") == saved.get("matched_fx")))
                        if instrument["same_inputs"] and body.get("status") == "ready":
                            out[ticker]["checks"] = [_check("Reviewed cases", method.get("selected"),
                                "The House weights the primary cases. The alternate calculation tests sensitivity.")]
                    out[ticker]["instrument"] = instrument
                continue
            day, close = date.fromisoformat(body["price_date"]), body["price_at"]
            if not _positive(close) or day > at or method.get("price_date") != str(day):
                out[ticker] = _incomplete(basis)
                continue
            basis += f" · {_usd(close)} close {day}"
            issue = (method.get("issues") or [""])[0].lower()
            packet = method.get("scenario_packet") or {}
            if packet.get("cases"):
                if (packet.get("forecast_id") != body.get("forecast_id")
                        or packet.get("target_date") != method.get("target_date")
                        or (body.get("target_date") and body["target_date"] != packet.get("target_date"))
                        or any((body.get("scenarios") or {}).get(k, {}).get("blended") != case.get("target")
                               for k, case in packet["cases"].items())):
                    result = _incomplete(basis)
                else:
                    result = _challenge(packet, close, day, body.get("gap_review"), basis,
                                        stress=method.get("cash_stress"))
            elif issue.startswith("at least four quarters of stock-compensation"):
                result = _compensation(ticker, rows or [], today, basis)
            elif method.get("tail_funding_gap") or issue.startswith("operating funding gap"):
                result = _funding(method, rows or [], day, basis)
            else:
                result = _incomplete(basis, (method.get("issues") or ["A complete forecast is missing."])[0][:240])
            out[ticker] = result
        except (KeyError, TypeError, ValueError, ArithmeticError, IndexError, AttributeError, OSError):
            # A legacy or partial record must not block the other companies.
            out[ticker] = _incomplete(basis)
    return out
