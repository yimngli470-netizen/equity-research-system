"""Conditional prices belong to a particular calculation and never authorize an entry."""
from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace as Row

import pytest

from app.assessments.conditional import current_forecast, forecast, _explain
from app.assessments.decision_history import _opinion
from app.valuation_model.economics import MODEL_VERSION
from app.valuation_model.target import scenario_summary

DAY = date(2026, 12, 26)
DUE = "2027-12-26"
Q = date(2026, 9, 30)


def fixture(accepted=False, dcf=False, market=True):
    run = Row(ticker="XYZ", as_of=DAY, id="run", evidence_id="inputs")
    status = "ready" if accepted else "review_required"
    assignment = dict(primary="DCF" if dcf else "Forward P/E", check="Forward P/E" if dcf else "DCF")
    review = dict(status="accepted" if accepted else "challenged", cases={},
                  reconciliation="A return to the past multiple depends on demand recovery.")
    packet = dict(price=100., price_date="2026-12-24", target_date=DUE, forecast_id=4, cases={}, issues=[],
                  assignment=assignment, selected=assignment["primary"])
    scenarios = {}
    for name, price in zip(("bear", "base", "bull"), (75., 120., 170.)):
        price_dcf = price - 5
        primary = price_dcf if dcf else price
        multiple = price if market else None
        scenarios[name] = dict(blended=primary, eps_at_horizon=5, w_dcf=float(dcf),
                               dcf=dict(price_at_horizon=price_dcf, fair_value_per_share=90.), multiple_value=multiple)
        review["cases"][name] = dict(target=primary, implied_forward_pe=primary / 5, reason="Requires stable margins.")
        packet["cases"][name] = dict(target=primary, implied_forward_pe=primary / 5, multiple_target=multiple,
                                    dcf_target=price_dcf, dcf_weight=float(dcf))
    issues = [] if accepted else ["Judge challenged the scenario range. " + review["reconciliation"]]
    proof = dict(findings=[], measures=dict(priced_cases=3, forecast_id=4))
    method = dict(version=MODEL_VERSION, assignment=assignment, selected=packet["selected"], financial_end=str(Q),
                  scenario_packet=packet, status=status, price_date=packet["price_date"], target_date=DUE,
                  issues=issues, valuation_date=str(DAY), reconciliation=proof)
    judge = dict(ticker=run.ticker, leaning="neutral", reviewed_scenarios=deepcopy(packet), scenario_review=review,
                 investment_action=dict(entry="wait", review_trigger="Check orders."))
    probs = dict(source="awaiting reconciled scenario review")
    if accepted:
        judge["scenario_probabilities"] = dict(bear=.2, base=.5, bull=.3)
        probs = dict(source="judge", **judge["scenario_probabilities"])
    usd = (126. - 5*dcf) if accepted else None
    valuation = dict(as_of=str(DAY), method=method, horizon_months=12, price_at=100., price_target=usd,
                     scenarios=scenario_summary(scenarios), probabilities=probs,
                     upside=round(usd/100 - 1, 4) if usd else None, fair_value=90. if accepted else None)
    body = dict(status=status, issues=issues, targets=[dict(usd=usd, date=DUE)] if accepted else [],
                price_at=100., price_date=packet["price_date"], target_date=DUE, valuation_day=str(DAY),
                valuation_version=MODEL_VERSION, assignment=assignment, selected_method=packet["selected"],
                judge_leaning="neutral", reconciliation=deepcopy(proof), scenarios=valuation["scenarios"],
                forecast_id=4, probabilities=probs, report_markdown="Investment view (1–3 years). Wait for orders.")
    report = Row(run_id="run", author="house", verdict="HOLD", status="published", body=body)
    saved = deepcopy(dict(starting_evidence="inputs", valuation=valuation, judge=judge, decision=body))
    price = Row(ticker="XYZ", as_of=DAY, forecast_as_of=Q, horizon_months=12, price_at=100., price_target=usd,
                scenarios=scenarios, method=method, probabilities=probs)
    current = dict(target=usd, label="Hold", entry="Wait" if accepted else "Deferred",
                   blocked=[], attempts={"house": "published"})
    return dict(run=run, report=report, saved=saved, row=dict(ticker="XYZ", period=Q), price=price,
                today=DAY, current=current)


def issue(x):
    return forecast(x["run"], x["report"].body, x["saved"]["valuation"], x["saved"]["judge"],
                    x["price"], today=x["today"])


def test_challenge_is_low_confidence_never_creates_probabilities_or_a_target():
    x = fixture()
    before = deepcopy(x)
    f = issue(x)
    assert x == before
    assert (f["low"], f["usd"], f["high"], f["confidence"]) == (75., 120., 170., "low")
    assert f["source"] == "issued" and f["check"] == "Check orders."
    assert current_forecast(**x) == dict(f, source="reconstructed")
    report = x["report"]
    initial = _opinion(report)
    report.body["conditional_forecast"] = f
    x["saved"]["decision"] = deepcopy(report.body)
    assert _opinion(report) == initial
    assert current_forecast(**x) == f
    assert initial["entry"] == "Deferred" and initial["target"] is None
    assert not report.body["targets"] and not x["saved"]["judge"].get("scenario_probabilities")
    report.body["conditional_forecast"]["usd"] = 600.
    x["saved"]["decision"] = deepcopy(report.body)
    assert current_forecast(**x) is None


def test_approved_target_and_forecast_have_different_meanings():
    x = fixture(accepted=True)
    f = issue(x)
    assert f["confidence"] == "moderate" and f["usd"] == 120
    assert _opinion(x["report"])["target"] == 126 and x["current"]["entry"] == "Wait"
    x = fixture(accepted=True, dcf=True)
    assert issue(x)["usd"] == 120 and issue(x)["kind"] == "market"
    assert _opinion(x["report"])["target"] == 121
    f = issue(fixture(dcf=True, market=False))
    assert f["kind"] == "valuation" and f["usd"] == 115 and f["method"] == "DCF"


@pytest.mark.parametrize("problem", ["newer", "expired", "quote", "period", "eps", "stale", "block", "author",
                                     "missing", "crossed", "distribution", "receipt", "pe", "pending", "guidance",
                                     "identity", "date", "weights", "blocked", "null", "tamper", "no_review"])
def test_bad_data_does_not_turn_into_a_conditional_forecast(problem):
    x = fixture()
    price, saved = x["price"], x["saved"]
    judge = saved["judge"]
    if problem == "newer":
        x["row"]["period"] = DAY
    elif problem == "expired":
        x["today"] += timedelta(days=31)
    elif problem == "quote":
        price.price_at = 101
    elif problem == "period":
        price.horizon_months = 36
    elif problem == "eps":
        judge["adjusted_eps_review_required"] = True
    elif problem == "stale":
        price.method["scenario_packet"]["forecast_id"] = 5
    elif problem == "block":
        x["report"].body["reconciliation"]["findings"].append(dict(level="block", code="currency"))
        saved["decision"] = deepcopy(x["report"].body)
    elif problem == "author":
        x["report"].author = "astra"
    elif problem == "missing":
        del price.scenarios["bull"]
    elif problem == "crossed":
        price.scenarios["bear"]["blended"] = 140
    elif problem == "distribution":
        x["row"]["distribution"] = True
    elif problem == "receipt":
        saved["starting_evidence"] = "previous"
    elif problem == "pe":
        judge["scenario_review"]["cases"]["base"]["implied_forward_pe"] = 6
    elif problem == "pending":
        x["current"]["attempts"]["house"] = "pending"
    elif problem == "guidance":
        for packet in (price.method["scenario_packet"], saved["valuation"]["method"]["scenario_packet"],
                       judge["reviewed_scenarios"]):
            packet["next_quarter"] = dict(departures={"eps": 1})
    elif problem == "identity":
        judge["ticker"] = "XYZ2"
    elif problem == "date":
        price.as_of -= timedelta(days=1)
    elif problem == "weights":
        judge["scenario_probabilities"] = {"base": .99}
    elif problem == "blocked":
        x["current"]["blocked"] = ["Monitoring found a newer disclosure."]
    elif problem == "null":
        x["report"].body["conditional_forecast"] = None
        saved["decision"] = deepcopy(x["report"].body)
    elif problem == "tamper":
        saved["valuation"]["scenarios"]["base"]["dcf"] = 60
    else:
        judge["scenario_review"]["status"] = "unavailable"
    assert current_forecast(**x) is None


def test_price_depends_on_multiple_and_funding():
    base = dict(shares=400., operating_cash=6400., no_rerating=425.)
    packet = dict(market_model=dict(units="USD millions and millions of shares", cases={"base": base}))
    note = _explain(packet, {}, "Price / operating cash flow", 544.)
    assert "34.0×" in note and "$425.00" in note
    base.pop("no_rerating")
    base["new_capital"] = 5500.
    note = _explain(packet, {}, "Price / operating cash flow", 544.)
    assert "$5.50B" in note and "unconfirmed" in note
