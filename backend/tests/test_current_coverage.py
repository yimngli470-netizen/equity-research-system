"""Sanitized current-view regressions. Quote, run, filing and client clocks are independent."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import event

from app.assessments import briefing as briefs
from app.assessments.recommendations import completed
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentRun, AssessmentReport
from app.models.financial import Financial
from app.models.portfolio import PortfolioPosition
from app.models.price import DailyPrice
from app.models.price_target import PriceTarget
from app.models.stock import Stock
from app.valuation_model import presentation
from app.valuation_model.economics import MODEL_VERSION

NOW = datetime(2026, 12, 23, 14, tzinfo=timezone.utc)  # pre-open
REQUEST = NOW - timedelta(days=2)
DAY, PERIOD = REQUEST.date(), date(2026, 9, 30)
CLOSE = date(2026, 12, 22)
ORIGINAL = date(2026, 12, 18)
DUE = "2027-12-21"
URL = "/api/track-record/briefing"


@pytest.fixture
def health(monkeypatch):
    state = {}

    async def observed(db, names, **kwargs):
        return {"tickers": {t: dict({"status": "current", "changes": [], "jobs": {}},
                                     **state.get(t, {})) for t in names}}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    original_method = presentation._current_method

    def pinned_method(method, **kwargs):
        return original_method(method, **dict(kwargs, today=kwargs.get("today") or NOW.date()))

    monkeypatch.setattr(briefs, "datetime", Clock)
    monkeypatch.setattr("app.monitoring.monitoring_summary", observed)
    monkeypatch.setattr(presentation, "_current_method", pinned_method)
    return state


async def add_report(db, name, *, request=REQUEST, status="published", seq=1, blocked=False,
                     distribution=False, verdict="HOLD", finish=None):
    key = f"{name}-{seq}"
    started = dict(company=dict(ticker=name), prior_daily_close=dict(price=100., date=str(ORIGINAL)),
                   financials=[dict(period_end_date=str(PERIOD), revenue=1000., net_income=100.)])
    packet = dict(forecast_id=11, target_date=DUE, price_date=str(ORIGINAL), price=100.)
    weights = {"bear": .25, "base": .5, "bull": .25}
    findings = [dict(level="block", code="financials", detail="Mismatch")] if blocked else []
    method = dict(status="ready", version=MODEL_VERSION, price_date=str(ORIGINAL), financial_end=str(PERIOD),
                  target_date=DUE, scenario_packet=packet, valuation_date=str(DAY),
                  reconciliation=dict(findings=findings, measures=dict(weighted_target=120.)))
    statement = "Investment view (1–3 years). Review cash generation."
    if distribution:
        statement += " The distribution of one Class A common share for each original share changes the basis."
    body = dict(status="ready", forecast_id=11, price_at=100., price_date=str(ORIGINAL), valuation_day=str(DAY),
                probabilities=weights, targets=[dict(date=DUE, usd=120.)], target_date=DUE, judge_leaning="bull",
                valuation_version=MODEL_VERSION, reconciliation=method["reconciliation"], report_markdown=statement)
    source = dict(starting_evidence=key, decision=body, valuation=dict(method=method), judge={})
    db.add_all([ResearchEvidence(id=key, payload=started), ResearchEvidence(id=f"v-{key}", payload=source)])
    await db.flush()
    db.add(AssessmentRun(id=key, ticker=name, event_at=request, recorded_at=request,
                         origin="company_pipeline", as_of=request.date(), evidence_id=key))
    await db.flush()
    if status != "pending":
        at = finish or request + timedelta(minutes=4)
        db.add(AssessmentReport(id=f"p-{key}", run_id=key, author="house", status=status,
                                attempt=1, model="House", event_at=at, recorded_at=at,
                                verdict=verdict if status == "published" else None,
                                body=body if status == "published" else dict(error="Unavailable"),
                                evidence_id=f"v-{key}"))
    await db.flush()
    return PriceTarget(ticker=name, as_of=DAY, price_target=120., price_at=100., horizon_months=12,
                       street_target_mean=128., upside=.2, method=method, probabilities=weights,
                       scenarios={}, wacc={}, sensitivity={})


async def seed(db, name="AMZN", *, covered=True, held=True, price=98., **report):
    db.add(Stock(ticker=name, name=name, active=covered, coverage_tier="watchlist" if covered else "universe"))
    if held:
        db.add(PortfolioPosition(ticker=name, shares=5))
    db.add(Financial(ticker=name, period="Q3 FY2026", period_end_date=PERIOD, source="edgar",
                     filed_date=date(2026, 11, 5), as_of=DAY, revenue=1000., net_income=100.))
    for d, px in [(ORIGINAL, 100.), (DAY, 99.), (CLOSE, price), (NOW.date(), 500.)]:
        if px:
            db.add(DailyPrice(ticker=name, date=d, open=px, high=px, low=px, close=px, adj_close=px, volume=1000))
    target = await add_report(db, name, **report)
    db.add(target)
    await db.commit()
    return target


async def current(db, ticker="AMZN"):
    return (await briefs.briefing(db, ticker))["rows"][0]["current"]


def test_completed_session_respects_weekends_holidays_and_market_close():
    assert completed(NOW) == CLOSE
    assert completed(NOW.replace(hour=21)) == NOW.date()
    assert completed(NOW.replace(day=26)) == date(2026, 12, 24)


async def test_coverage_portfolio_and_company_use_one_read_only_view(client, db, health):
    await seed(db)
    await seed(db, "TSLA", held=False)
    await seed(db, "FLEX", covered=False)
    await seed(db, "MISSING", covered=False, held=False)
    statements = []

    def observe(conn, cursor, sql, params, context, many):
        statements.append(sql.strip().split()[0].upper())

    engine = db.bind.sync_engine
    event.listen(engine, "before_cursor_execute", observe)
    try:
        portfolio = (await client.get(URL)).json()
        coverage = (await client.get(URL, params={"coverage": "true"})).json()
        single = (await client.get(URL, params={"ticker": "amzn"})).json()["rows"][0]
        excluded = (await client.get(URL, params={"ticker": "missing"})).json()["rows"][0]["current"]
    finally:
        event.remove(engine, "before_cursor_execute", observe)
    assert statements and set(statements) <= {"SELECT", "WITH"}
    assert {r["ticker"] for r in portfolio["rows"]} == {"AMZN", "FLEX"}
    rows = {r["ticker"]: r["current"] for r in coverage["rows"]}
    assert set(rows) == {"AMZN", "TSLA", "FLEX"}
    a = rows["AMZN"]
    assert a == single["current"] and a["label"] == "Hold" and a["target"] == 120, a["blocked"]
    assert a["entry"] == "Wait" and a["quote"] == 98. and a["original_quote"] == 100.
    assert a["quote_day"] == str(CLOSE) and a["original_day"] == str(ORIGINAL)
    assert a["held"] and a["covered"] and a["portfolio_action"] is None
    assert rows["FLEX"]["held"] and not rows["FLEX"]["covered"]
    assert not rows["TSLA"]["held"] and rows["TSLA"]["covered"]
    assert excluded["label"] is None and excluded["target"] is None and "Outside" in excluded["reason"]


@pytest.mark.parametrize("state", ["failed", "pending"])
async def test_newer_request_supersedes_late_finish_and_keeps_original_history(db, health, state):
    await seed(db, "TSLA", held=False, finish=REQUEST + timedelta(hours=3))
    await add_report(db, "TSLA", seq=2, request=REQUEST + timedelta(hours=1), status=state)
    await db.commit()
    c = await current(db, "TSLA")
    assert c["attempts"]["house"] == state and c["run_id"] == "TSLA-2"
    assert c["status"] == "withheld" and c["label"] is c["target"] is None and c["entry"] == "Deferred"
    assert c["last_published"]["house"]["run"] == "TSLA-1" and c["last_valid"]["target"] == 120


@pytest.mark.parametrize("field", ["price_at", "price_date", "forecast_id", "target_date", "price_target"])
async def test_same_day_replacement_cannot_reuse_the_publication(db, health, field):
    pt = await seed(db)
    if field == "forecast_id":
        pt.method = dict(pt.method, scenario_packet=dict(pt.method["scenario_packet"], forecast_id=12))
    elif field in ("price_date", "target_date"):
        pt.method = dict(pt.method, **{field: "2026-12-17"})
    else:
        setattr(pt, field, 101.)
    await db.commit()
    c = await current(db)
    assert c["target"] is None and c["label"] is None and c["entry"] == "Deferred"
    assert c["target_reason"] and c["last_published"]["house"]["target"] == 120.
    assert c["street"] is None


async def test_reconciliation_block_cannot_create_valid_history(db, health):
    await seed(db, blocked=True)
    c = await current(db)
    assert not c["last_valid"] and c["label"] is c["target"] is None and c["entry"] == "Deferred"
    assert "reconcile" in c["reason"]


async def test_flex_distribution_withholds_all_target_comparisons(db, health):
    await seed(db, "FLEX", distribution=True)
    r = (await briefs.briefing(db, "FLEX"))["rows"][0]
    assert r["distribution"] and not r["disputes"] and not r["implied"] and not r["conditional"]
    assert not r["investigation"]
    c = r["current"]
    assert c["label"] is c["target"] is c["street"] is None and "distribution" in c["reason"]


async def test_revised_same_quarter_blocks_conclusions(db, health):
    from sqlalchemy import update
    await seed(db)
    await db.execute(update(Financial).where(Financial.ticker == "AMZN").values(revenue=1100.))
    await db.commit()
    c = await current(db)
    assert "revenue changed" in c["reason"] and c["target"] is None and c["label"] is None


async def test_quote_missing_does_not_fall_forward_to_todays_unsettled_bar(db, health):
    await seed(db, price=None)
    c = await current(db)
    assert c["quote_day"] == DAY and c["expected_close"] == CLOSE
    assert c["label"] is c["target"] is None and "close is missing" in c["reason"]


async def test_buy_can_be_owned_without_an_eligible_entry(db, health):
    await seed(db, price=104., verdict="BUY")
    c = await current(db)
    assert c["label"] == "Buy" and c["ownership"] == "Positive" and c["entry"] == "Deferred"
    assert c["guard"] and c["portfolio_action"] is None
    health["AMZN"] = dict(status="blocked", reason="Missed issuer update")
    c = await current(db)
    assert c["label"] is c["target"] is None and "Missed issuer" in c["reason"]


async def test_unpublished_later_run_never_hides_as_of_result(db, health):
    await seed(db)
    await add_report(db, "AMZN", seq=2, request=NOW + timedelta(minutes=10), status="failed")
    await db.commit()
    c = await current(db)
    assert c["run_id"] == "AMZN-1" and c["label"] == "Hold"


@pytest.mark.parametrize("defect", ["version", "new_block", "age"])
async def test_published_hold_expires_with_the_valuation(db, health, monkeypatch, defect):
    pt = await seed(db)
    if defect == "version":
        pt.method = dict(pt.method, version="retired")
    elif defect == "new_block":
        pt.method = dict(pt.method, reconciliation={"findings": [{"level": "block"}]})
    else:
        # The model expires before the 35-day report limit. A current close must
        # not make an expired calculation usable again.
        clock = REQUEST + timedelta(days=31)
        as_of = completed(clock)
        db.add(DailyPrice(ticker="AMZN", date=as_of, open=100., high=100., low=100.,
                          close=100., adj_close=100., volume=100))
        monkeypatch.setattr(briefs.datetime, "now", classmethod(lambda cls, tz=None: clock.astimezone(tz)))
    await db.commit()
    c = await current(db)
    assert c["label"] is c["target"] is c["street"] is None and c["target_reason"]
    assert c["entry"] == "Deferred" and c["last_published"]["house"]["target"] == 120.


async def test_current_coverage_uses_matching_12_and_36_month_horizons_only(db, health):
    await seed(db)
    db.add(AssessmentReport(id="independent", run_id="AMZN-1", author="astra", model="Independent",
        status="published", attempt=1, event_at=REQUEST, recorded_at=REQUEST, evidence_id="v-AMZN-1",
        verdict="HOLD", body=dict(quote_usd=100., quote_date=str(ORIGINAL),
            targets=[dict(date="2029-12-22", usd=183.)],
            outlook_12m=dict(date=DUE, stance="Hold", target_usd=122.))))
    await db.commit()
    row = (await briefs.briefing(db, "AMZN"))["rows"][0]
    assert row["independent"][0]["near"] == 122. and row["independent"][0]["price"] is None
    assert row["current"]["attempts"] == {"house": "published", "astra": "published", "opus": "pending"}
