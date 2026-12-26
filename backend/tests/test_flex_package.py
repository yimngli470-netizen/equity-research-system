from datetime import date
from types import SimpleNamespace

import pytest

from app.assessments.specialist_review import specialist_review
from app.valuation_model.flex_package import flex_guard, flex_review


TODAY = date(2026, 12, 26)
CLOSE = date(2026, 12, 24)
EX = date(2027, 1, 4)


@pytest.fixture
def facts():
    days = ("2026-09-25", "2026-06-26", "2026-03-31", "2025-12-31", "2025-09-26", "2025-06-27")
    sales = (8491, 7928, 7477, 7058, 6804, 6575)
    return dict(company=dict(ticker="FLEX"), financials=[
        dict(source="edgar", period_end_date=d, revenue=s*1e6) for d, s in zip(days, sales)])


def test_regular_flex_conditional_earnings_includes_retention_once(facts):
    quote = SimpleNamespace(ticker="FLEX", date=CLOSE, close=82., adj_close=65.)
    result = specialist_review("FLEX", dict(distribution=True), facts, dict(status="unavailable"),
                               CLOSE, as_of=TODAY, quote=quote)
    assert result["kind"] == "distribution" and not result["current_basis"]
    assert len(result["checks"]) == 4 and "target" not in result
    assert result["low"]["parent"] == pytest.approx((21300*1.08*.057 - 258)*.79/375)
    assert result["low"]["distributed"] == pytest.approx((2600-475-170)*.77/460)
    assert result["high"]["distributed"] == pytest.approx((2940-425-160)*.78/460)
    for side in ["low", "high"]:
        values = result[side]
        assert values["retained"] == pytest.approx(values["distributed"]*.12/.88)
        assert values["package"] == pytest.approx(values["parent"] + values["distributed"]/.88)
    assert result["multiple_low"] == pytest.approx(82/result["high"]["package"])
    assert result["multiple_high"] == pytest.approx(82/result["low"]["package"])


def test_wrong_security_suspension_or_missing_raw_quote_is_not_used(facts):
    for ticker in ("AXM", "FLEXV", "AXMVV", "OTHER"):
        quote = SimpleNamespace(ticker=ticker, date=CLOSE, close=82.)
        assert "multiple_low" not in flex_review(facts, CLOSE, TODAY, quote)
    quote = SimpleNamespace(ticker="FLEX", date=CLOSE, close=82.)
    assert "multiple_low" not in flex_review(facts, TODAY, TODAY, quote)
    assert "multiple_low" not in flex_review(facts, CLOSE, TODAY, None)
    assert "multiple_low" not in flex_review(facts, CLOSE, date(2027, 1, 2), quote)
    assert "low" not in flex_review(facts, CLOSE, EX, quote)
    assert not flex_review(facts, CLOSE, CLOSE, quote)
    newer = dict(facts, issuer_disclosures=[dict(date="2026-12-28")])
    assert "low" not in flex_review(newer, CLOSE, date(2026, 12, 29), quote)
    facts["financials"][5]["revenue"] += 1.
    assert "low" not in flex_review(facts, CLOSE, TODAY, quote)


def test_target_crossing_expected_distribution_is_never_one_share():
    assert flex_guard("FLEX", date(2026, 12, 10), EX) is None
    assert flex_guard("FLEX", TODAY, date(2026, 12, 31)) is None
    assert flex_guard("AXM", TODAY, EX) is None
    assert "one AXM" in flex_guard("FLEX", TODAY, EX)
    assert "Confirm" in flex_guard("FLEX", EX, date(2028, 1, 4))


async def test_flex_explicit_package_hold_is_read_only_and_expires(db, facts):
    from datetime import datetime, timezone

    from app.assessments.opinion import opinion_basis
    from app.assessments.recommendations import recommendation
    from tests.test_opinion_basis import fixture

    args = fixture()
    row, run, price = args["row"], args["run"], args["price"]
    saved, body = args["saved"], args["report"].body
    row.update(distribution=True, ticker="FLEX", period=date(2026, 9, 25), day=TODAY)
    run.as_of = price.as_of = TODAY
    run.ticker = price.ticker = saved["judge"]["ticker"] = "FLEX"
    args.update(today=TODAY, facts=facts)
    action = saved["judge"]["investment_action"]
    action.update(exit_basis="none", review_trigger="Check FLEX and AXM after separate trading.")
    body.update(price_date=str(CLOSE), valuation_day=str(TODAY), issues=[flex_guard("FLEX", TODAY, EX)],
                report_markdown="Investment view (1–3 years). Hold both FLEX and the AXM entitlement.")
    saved["decision"] = body.copy()
    saved["valuation"]["as_of"] = str(TODAY)
    for method in (price.method, saved["valuation"]["method"]):
        method.update(financial_end=str(row["period"]), price_date=str(CLOSE))
        method["scenario_packet"].update(price_date=str(CLOSE), target_date="2027-12-26", issues=body["issues"], cases={})
    quote = SimpleNamespace(ticker="FLEX", date=CLOSE, close=80.)
    args["specialist"] = flex_review(facts, CLOSE, TODAY, quote)
    basis = await opinion_basis(db, **args)
    assert basis
    result = recommendation(row, run=run, facts=facts, reports={"house": args["report"]},
        periods=[dict(period_end_date=row["period"])], price=price, quote=quote, specialist=args["specialist"],
        expected=CLOSE, now=datetime(2026, 12, 26, tzinfo=timezone.utc), health=dict(status="current"),
        scope=True, basis=basis)
    assert result["label"] == "Hold" and result["pricing"] == "rated_only" and result["entry"] == "Deferred"
    assert not result["target"] and not result["portfolio_action"]
    assert not await opinion_basis(db, **dict(args, today=EX))
    assert not await opinion_basis(db, **dict(args, specialist=flex_review(facts, CLOSE, TODAY, None)))
    action["entry"] = "eligible"
    assert not await opinion_basis(db, **args)
    action.update(entry="wait", review_trigger="Check cash.")
    assert not await opinion_basis(db, **args)
