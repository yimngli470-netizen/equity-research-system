"""A dated, unweighted sensitivity. Never an input to a decision, order or target grade."""
from types import SimpleNamespace

from app.assessments.differences import disagreement
from app.assessments.performance import after, distribution_review, positive
from app.reconciliation.audit import Audit, CASES, iso
from app.valuation_model.review import check_review, review_packet

VERSION = "conditional-12m-v1"
CHALLENGE = "Judge challenged the scenario range. "
INVALID = (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, IndexError)


def _reviewed(run, body, value, judge, packet, *, eps_rechecked):
    """Allow a reasoned challenge to the economics, never a failed calculation."""
    from app.reconciliation.valuation import pricing

    method = value["method"]
    due = str(after(run.as_of, 12))
    quoted = iso(body["price_date"])
    if (not quoted or not 0 <= (run.as_of - quoted).days <= 7
            or value["horizon_months"] != 12 or not positive(body["price_at"])
            or not (str(run.as_of) == value["as_of"] == body["valuation_day"] == method["valuation_date"])
            or not (due == method["target_date"] == body["target_date"] == packet["target_date"])
            or not (body["price_at"] == value["price_at"] == packet["price"])
            or not (body["price_date"] == method["price_date"] == packet["price_date"])
            or not (body["status"] == method["status"] in ("ready", "review_required"))
            or not (body["selected_method"] == method["selected"] == packet["selected"])
            or not (body["assignment"] == method["assignment"] == packet["assignment"])
            or body["valuation_version"] != method["version"]
            or body.get("method_disagreement") != method.get("disagreement")
            or body["scenarios"] != value["scenarios"] or body["issues"] != method["issues"]
            or body["probabilities"] != value["probabilities"] or packet.get("issues")
            or judge["ticker"] != run.ticker or not judge.get("leaning")
            or judge["leaning"] != body["judge_leaning"] or judge["reviewed_scenarios"] != packet
            or (judge.get("adjusted_eps_review_required") and not eps_rechecked)):
        return False

    review = judge["scenario_review"]
    issue = check_review(judge, packet)
    if method["status"] == "review_required":
        if (review["status"] != "challenged" or not issue or not issue.startswith(CHALLENGE)
                or method["issues"] != [issue] or body["targets"] or value.get("price_target") is not None
                or judge.get("scenario_probabilities") or any(k in value["probabilities"] for k in CASES)):
            return False
        # check_review returns on the challenge before checking guidance departures.
        exceptions = review.get("guidance_exceptions") or {}
        for key in (packet.get("next_quarter") or {}).get("departures") or {}:
            if not isinstance(exceptions.get(key), str) or not exceptions[key].strip():
                return False
    elif (issue or method["issues"] or not positive(value["price_target"])
          or body["targets"] != [{"date": due, "usd": value["price_target"]}]):
        return False

    # Recheck both the detailed calculator receipt and the compact published cases.
    audit = Audit()
    pricing(audit, value, judge)
    for proof in (method["reconciliation"], body["reconciliation"], audit.snapshot()):
        measures = proof["measures"]
        if (measures.get("priced_cases") != 3
                or any(f["level"] == "gap" and f["code"] in {"basis", "no_forecast", "vintage_gap"}
                       for f in proof["findings"])
                or (packet.get("market_model") and measures.get("market_cases") != 3)
                or any(f["level"] == "block" or (f["level"] == "existing" and f["code"] != "withheld"
                       and not (eps_rechecked and f["code"] == "adjusted_eps")) for f in proof["findings"])):
            return False
    for proof in (method["reconciliation"], body["reconciliation"]):
        key = "specialist_id" if packet.get("specialist_id") else "forecast_id"
        if not body.get(key) or body[key] != packet[key] or proof["measures"].get(key) != body[key]:
            return False
    return True


def _prices(packet, cases):
    """Prefer the reviewed market leg. Keep intrinsic-only cases explicitly distinct."""
    def ordered(values):
        return all(positive(p) for p in values) and values == sorted(values)

    selected = [cases[k]["blended"] for k in CASES]
    if not ordered(selected) or selected != [packet["cases"][k]["target"] for k in CASES]:
        return None
    if packet.get("specialist_id"):
        return "valuation", packet["selected"], selected, cases["base"]["check_price"]
    multiples = [cases[k].get("multiple") for k in CASES]
    if cases["base"]["w_dcf"] == 0:
        if selected == multiples:
            return "market", packet["selected"], selected, cases["base"].get("check_price") or cases["base"]["dcf"]
        return None
    if cases["base"]["w_dcf"] != 1:
        return None
    # A reviewed secondary P/E or P/S is a separate market sensitivity, never an average.
    check = (packet.get("assignment") or {}).get("check")
    if (ordered(multiples) and check and not packet.get("operating_check")
            and all(packet["cases"][k].get("multiple_target") == cases[k]["multiple"] for k in CASES)):
        return "market", check, multiples, selected[1]
    return "valuation", packet["selected"], selected, None


def _explain(packet, judge, method, base):
    model = packet.get("market_model") or {}
    case = (model.get("cases") or {}).get("base") or {}
    if (method == "Price / operating cash flow" and positive(case.get("operating_cash"))
            and positive(case.get("shares")) and str(model.get("units")).startswith("USD millions")):
        cash = case["operating_cash"]
        multiple = base * case["shares"] / cash
        note = f"Assumes ${cash/1000:.2f}B of operating cash and a {multiple:.1f}× multiple."
        if positive(case.get("no_rerating")):
            note += f" At the original multiple the same cash implies ${case['no_rerating']:.2f}."
        if positive(case.get("new_capital")):
            note += (f" The model assumes ${case['new_capital']/1000:.2f}B of new equity over the plan."
                     " Funding is unconfirmed.")
        return note
    if method != packet["selected"]:
        return f"Assumes the base operating path and the reviewed {method} multiple. The primary valuation uses {packet['selected']}."
    return " ".join(judge["scenario_review"]["cases"]["base"]["reason"].split())


def _build(run, body, value, judge, *, eps_rechecked=False):
    packet = review_packet(value["method"]["scenario_packet"])
    if not _reviewed(run, body, value, judge, packet, eps_rechecked=eps_rechecked):
        return None
    result = _prices(packet, value["scenarios"])
    if not result:
        return None
    kind, method, (low, base, high), alternative = result
    if not method:
        return None
    review = judge["scenario_review"]
    dcf = value["scenarios"]["base"].get("dcf")
    reason = None
    if review["status"] == "challenged":
        reason = "The judge challenged the scenarios and withheld probabilities."
    elif packet.get("disagreement") or disagreement(base, alternative, body["price_at"]):
        reason = "The valuation methods disagree materially."
    elif not positive(alternative):
        reason = "No second price method corroborates the base case."
    elif kind == "market" and disagreement(base, dcf, body["price_at"]):
        reason = f"The cash-flow valuation of ${dcf:.2f} differs materially from the market case."
    elif eps_rechecked or any(f["level"] in ("gap", "review")
                               for source in (body, value["method"]) for f in source["reconciliation"]["findings"]):
        reason = "The report has a data limitation or required a separate evidence check."
    trigger = (judge.get("investment_action") or {}).get("review_trigger") or review.get("resolution_test")
    return dict(version=VERSION, source="issued", kind=kind, method=method, usd=base, low=low, high=high,
                date=packet["target_date"], price_at=packet["price"], price_date=packet["price_date"],
                confidence="low" if reason else "moderate",
                reason=reason or "The judge accepted the cases and the comparison supports the base estimate.",
                condition=_explain(packet, judge, method, base),
                check=trigger.strip() if isinstance(trigger, str) and trigger.strip() else None)


def forecast(run, body, value, judge, price, *, today, period=None, eps_rechecked=False):
    """Require the same live vintage even for a second request on the same day."""
    from app.valuation_model.presentation import _current_method
    from app.valuation_model.target import scenario_summary

    try:
        if not price or not value or not judge or body.get("status") not in ("ready", "review_required"):
            return None
        live = price.method
        method = value["method"]
        if (price.ticker != run.ticker or price.as_of != run.as_of or price.horizon_months != 12
                or price.price_at != body["price_at"] or price.price_target != value.get("price_target")
                or price.probabilities != value["probabilities"] or scenario_summary(price.scenarios) != body["scenarios"]
                or any(live.get(k) != method.get(k) for k in (
                    "version", "price_date", "target_date", "financial_end", "assignment", "selected",
                    "reconciliation", "status", "issues", "specialist_model"))
                or review_packet(live["scenario_packet"]) != review_packet(method["scenario_packet"])
                or _current_method(live, as_of=run.as_of, today=today, forecast_as_of=price.forecast_as_of,
                                   latest_financial_end=period)["status"] != body["status"]
                or distribution_review({"house": SimpleNamespace(status="published", body=body)})):
            return None
        return _build(run, body, value, judge, eps_rechecked=eps_rechecked)
    except INVALID:
        # An optional exhibit cannot suppress a decision, even on malformed historical data.
        return None


def current_forecast(row, current, run, report, saved, price, today):
    """Show pre-launch cases as reconstructions only on current pages. Never backfill history."""
    if (not run or not report or not saved or report.author != "house" or report.status != "published"
            or report.run_id != run.id or row["ticker"] != run.ticker or row.get("distribution")
            or saved.get("starting_evidence") != run.evidence_id or saved.get("decision") != report.body
            or current.get("attempts", {}).get("house") != "published"):
        return None
    blocked = current["blocked"]
    from app.assessments.opinion import target_problem
    if blocked and not (report.body.get("method_disagreement") and blocked == [target_problem(report.body)]):
        return None
    issued = report.body.get("conditional_forecast")
    # matching_hold can verify an earlier EPS deferral against the identical,
    # subsequently confirmed decision. Only use that evidence for a current display.
    from app.decision.presentation import EPS_DEFERRAL
    confirmed = (current.get("label") == "Hold" and current.get("entry") == "Wait"
                 and positive(current.get("target")) and report.body.get("report_markdown") == EPS_DEFERRAL
                 and current["target"] == (saved.get("valuation") or {}).get("price_target"))
    candidate = forecast(run, report.body, saved.get("valuation"), saved.get("judge"), price,
                         today=today, period=row.get("period"), eps_rechecked=confirmed)
    if issued is not None:
        return issued if candidate == issued else None
    if candidate and ("conditional_forecast" not in report.body or confirmed):
        return dict(candidate, source="reconstructed")
    return None
