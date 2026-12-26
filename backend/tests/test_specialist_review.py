"""A dated, verified fund thesis is distinct from pricing or issuing a signal."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

from app.assessments.specialist_review import specialist_review
from app.monitoring import evidence_changes, feed_health
from app.valuation_model.specialist import instrument_basis


TODAY = date(2026, 12, 26)
CLOSE = date(2026, 12, 24)
NOW = datetime(2026, 12, 26, 15, 10, tzinfo=timezone.utc)


def fund():
    return dict(weights_date="2026-09-30", through="2026-12-03", top_two_weight=.4084,
                captured="2026-12-10", source_hash="source",
                outlook=dict(assumptions=dict(ticker="TESTETF", kind="fund", period="2026-09-30"),
                             inputs_hash="plan", latest_close=str(CLOSE), historical=True, role="sensitivity_only"))


def basis():
    return instrument_basis(fund(), "TESTETF", dict(profile="fund"), TODAY)


def test_fund_input_bindings_and_expiry():
    assert basis()["valid"] and basis()["historical"]
    for attr, val in [("source_hash", None), ("top_two_weight", 1.2), ("weights_date", "2026-08-31"),
                      ("through", "2026-11-23")]:
        assert not instrument_basis({**fund(), attr: val}, "TESTETF", dict(profile="fund"), TODAY)["valid"]
    assert not instrument_basis(fund(), "OTHER", dict(profile="fund"), TODAY)["valid"]


def test_only_the_identical_wait_thesis_can_keep_its_fund_opinion():
    instrument = dict(basis(), same_inputs=True)
    row = dict(day="2026-12-21", investigation=dict(instrument=instrument),
               view=dict(label="Hold", ownership="Neutral", entry="Wait"))
    body = dict(assignment=dict(profile="fund"), status="unavailable", judge_leaning="neutral",
                targets=[], valuation_day="2026-12-21")

    def review():
        return specialist_review("TESTETF", row, {}, body, CLOSE)

    assert review()["current_basis"] and "historical" in review()["reason"]
    assert review()["checks"][1]["value"] == "40.8%"
    for key, val in [("same_inputs", False), ("latest_close", "2026-12-23"), ("captured", "2026-12-22"),
                     ("valid", False), ("ticker", "OTHER")]:
        old = instrument[key]
        instrument[key] = val
        assert not review()["current_basis"]
        instrument[key] = old
    row["view"]["label"] = "Buy"
    assert not review()["current_basis"]
    row["distribution"] = True
    assert review()["kind"] == "distribution" and not review()["current_basis"]


def test_issuer_release_ahead_of_full_financials():
    row = dict(period=date(2026, 6, 30))
    doc = dict(kind="earnings_release", date="2026-11-09", period_end="2026-09-30")

    def review():
        return specialist_review("TESTCO", row, dict(issuer_disclosures=[doc]), dict(status="unavailable"), CLOSE)

    assert review()["kind"] == "release_gap" and not review()["current_basis"]
    assert all(day in review()["reason"] for day in ["2026-06-30", "2026-09-30", "2026-11-09"])
    row["period"] = date(2026, 9, 30)
    assert review() is None


def test_fund_health_preserves_failures_and_keeps_mandatory_feeds():
    result = SimpleNamespace(prices=30, financials=0, valuation=1, errors=[], warnings=[])
    assert feed_health(result, NOW, CLOSE, None, {})[0] == "blocked"

    def status(ref):
        return feed_health(result, NOW, CLOSE, None, {}, fund_basis=ref)

    verified = basis()
    state, reason, feeds = status(verified)
    assert state == "degraded" and "financials" in reason
    assert feeds["fund_holdings"]["state"] == "ok" and feeds["financials"]["state"] == "empty"
    assert feeds["fund_holdings"]["required"] and not feeds["financials"]["required"]
    for ref in [{}, dict(verified, valid=False), dict(verified, kind="bank"), dict(verified, latest_close="2026-12-23")]:
        assert status(ref)[0] == "blocked"
    for error in ["Exchange rate missing", "SEC earnings release: failed", "prices: outage"]:
        result.errors = [error]
        assert status(verified)[0] == "blocked"
    assert feed_health(None, NOW, CLOSE, None, {}, fund_basis=verified)[0] == "blocked"
    new = dict(fund_inputs=dict(period="2026-09-30", source="updated"))
    assert evidence_changes(new, new) == []
    assert evidence_changes({}, new)[0]["kind"] == "fund_inputs"
