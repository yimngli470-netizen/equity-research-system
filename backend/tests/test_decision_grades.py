"""Fundamental accountability operates only on explicit, dated, offline inputs."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.accountability.store import save_evidence
from app.assessments import decision_grades as grades, decision_history as history
from app.assessments import history as runs, decision_actuals as actuals
from app.decision.presentation import METHOD_DEFERRAL
from app.models.accountability import ResearchEvidence as Evidence
from app.models.portfolio import PortfolioPosition
from app.models.stock import Stock


def _stamp(day):
    return datetime.fromisoformat(day + "T12:00:00+00:00")


async def _submit(db, run, signal="Buy", author="opus", target=100, **kw):
    return await runs.record_report(db, run.id, author, status="published", verdict=signal,
        model=author, event_at=run.event_at,
        body={"targets": [{"usd": target, "date": "2027-01-08"}], **kw}, evidence={"model": author})


async def _count(db):
    return await db.scalar(select(func.count()).select_from(Evidence))


@pytest.mark.asyncio
async def test_registration_retry_same_quote_reprice_and_late_result(db, client):
    position = PortfolioPosition(ticker="ABC", shares=10)
    db.add_all([Stock(ticker="ABC", name="One"), Stock(ticker="EX", name="Inactive", active=False),
                Stock(ticker="U", name="U", coverage_tier="universe"), position])
    await db.flush()
    request_id = uuid4()
    run = await runs.begin_run(db, "ABC", request_id)
    original = await _submit(db, run)
    n = await _count(db)
    assert (await runs.begin_run(db, "ABC", request_id)).id == run.id
    assert (await _submit(db, run)).id == original.id
    assert await _count(db) == n
    delayed = await runs.begin_run(db, "ABC", uuid4())
    repeat_run = await runs.begin_run(db, "ABC", uuid4())
    repeat = await _submit(db, repeat_run, target=130)
    late = await _submit(db, delayed, "Sell")
    changed_run = await runs.begin_run(db, "ABC", uuid4())
    changed = await _submit(db, changed_run, "Hold")
    await db.delete(position)
    await db.commit()
    requests, published = await history.receipts(db, [run.id, repeat_run.id, changed_run.id, delayed.id])
    assert requests[run.id]["book"] == ["ABC"]
    assert requests[run.id]["universe"] == ["ABC", "U"]  # Both active, despite the old tier on U.
    assert published[original.id]["held"] and not published[original.id]["size_confirmed"]
    assert published[repeat.id]["previous"] == published[original.id]["id"]
    assert published[repeat.id]["views"]["main"]["original_report"] == original.id
    assert published[late.id]["late"]
    assert published[changed.id]["previous"] == published[repeat.id]["id"]
    assert "held" not in (await db.get(Evidence, run.evidence_id)).payload
    n = await _count(db)
    for _ in range(2):
        response = await client.get("/api/track-record/performance?scope=book")
        assert response.status_code == 200
        data = response.json()
        result = data["prospective"]["author"]["opus"]
        assert result["requested"] == result["published"] == 4
        assert (result["count"], result["repeats"], result["late"], result["overlapping"]) == (1, 1, 1, 1)
    assert await _count(db) == n


def test_precautionary_hold_and_ownership_hold_are_different():
    def opinion(rating, **body):
        return history._opinion(SimpleNamespace(author="house", verdict=rating, body=body))
    abstain = opinion("HOLD", status="ready", report_markdown=METHOD_DEFERRAL)
    assert abstain["action"] is None and abstain["abstention"] == "method_disagreement"
    hold = opinion("HOLD", status="unavailable", report_markdown="Investment view (1–3 years). Hold.")
    assert hold["action"] == "HOLD" and hold["entry"] == "Deferred"
    assert opinion("BUY", status="unavailable")["action"] is None
    assert opinion("REDUCE", status="unavailable")["action"] == "REDUCE"
    assert opinion("HOLD", reconciliation={"findings":[{"level":"block"}]})["action"] is None
    unknown = history._opinion(SimpleNamespace(author="astra", verdict="Insufficient evidence", body={}))
    assert unknown["action"] is None


@pytest.mark.asyncio
async def test_annual_outlook_is_separate_and_older_membership_is_unknown(db, client):
    db.add_all([Stock(ticker="ABC", name="One"), PortfolioPosition(ticker="ABC", shares=5)])
    await db.flush()
    run = await runs.begin_run(db, "ABC", uuid4())
    await _submit(db, run, outlook_12m=dict(stance="Sell", date="2027-12-01", target_usd=77))
    await db.commit()
    for suffix, direction in [("", "BUY"), ("?months=12&annual=true", "SELL")]:
        rows = (await client.get("/api/track-record/performance"+suffix)).json()["rows"]
        row = next(r for r in rows if r["author"] == "opus")
        assert row["decision"]["action"] == direction
    # A position entered later must not rewrite a previously registered non-holder.
    db.add(Stock(ticker="NEW", name="New"))
    await db.flush()
    request = await runs.begin_run(db, "NEW", uuid4())
    await _submit(db, request)
    db.add(PortfolioPosition(ticker="NEW", shares=4))
    await db.commit()
    assert not (await client.get("/api/track-record/performance?ticker=NEW&scope=book")).json()["rows"]


@pytest.mark.asyncio
async def test_adjusted_returns_freeze_from_matching_exact_sessions(db, monkeypatch):
    now = _stamp("2026-01-16")
    monkeypatch.setattr(history, "utcnow", lambda: now)
    monkeypatch.setattr(runs, "utcnow", lambda: now)
    db.add_all([Stock(ticker="ABC", name="One"), PortfolioPosition(ticker="ABC", shares=5)])
    await db.flush()
    run = await runs.begin_run(db, "ABC", uuid4())
    p = await _submit(db, run, "Sell")
    _, records = await history.receipts(db, [run.id])
    row = dict(decision=history.for_row(records[p.id]), ticker="ABC")
    start = date(2026,1,20)  # Monday holiday
    end = date(2026,4,16)
    assert grades.next_close(date(2026,1,17)) == start
    def prices(ticker, final, first=start):
        return [dict(ticker=ticker, date=first, close=100, adj_close=80, volume=10),
                dict(ticker=ticker, date=end, close=final+1, adj_close=final, volume=10)]
    monkeypatch.setattr(grades, "utcnow", lambda: _stamp("2026-04-16"))
    await grades.capture_returns(db, "ABC", prices("ABC", 64))
    assert not await grades.return_receipts(db, {"ABC"})  # the intraday close is unavailable
    monkeypatch.setattr(grades, "utcnow", lambda: _stamp("2026-04-17"))
    await grades.capture_returns(db, "ABC", prices("ABC", 64))
    await grades.capture_returns(db, "SPY", prices("SPY", 90, first=start+timedelta(days=1)))
    grades.frozen_grade(row, await grades.return_receipts(db, {"ABC"}), end, 3)
    assert row["correct"] is None and "SPY" in row["reason"]
    await grades.capture_returns(db, "SPY", prices("SPY", 88))
    await grades.capture_returns(db, "ABC", prices("ABC", 160))  # cannot revise a grade
    grades.frozen_grade(row, await grades.return_receipts(db, {"ABC"}), end, 3)
    assert row["correct"] and row["excess"] == pytest.approx(-.30)
    assert row["proposal"]["baseline"] == pytest.approx(-.2)
    assert row["proposal"]["proposed"] == -.001
    row.update(distribution_review=True)
    grades.frozen_grade(row, await grades.return_receipts(db, {"ABC"}), end, 3)
    assert row["correct"] is None and row["target_hit"] is None


def test_target_and_stance_have_different_windows_and_share_basis():
    decision = dict(registered="2026-01-05T12:00:00+00:00", held=False, revision="first", action="BUY")
    row = dict(decision=decision, ticker="ABC", target=100, target_day=date(2027,1,5),
               reference=90, reference_day=date(2026,1,2))
    leg = dict(id="existing", entry=[92,90], exit=[101,100], references={"2026-01-02": 45})
    marks = {"ABC|2026-01-06|2027-01-05": leg}
    grades.frozen_grade(row, marks, date(2027,1,5), 36)
    assert row["correct"] is None and row["target_hit"] is None
    assert "basis" in row["target_issue"]
    leg["references"]["2026-01-02"] = 90
    grades.frozen_grade(row, marks, date(2027,1,5), 36)
    assert row["correct"] is None and row["target_hit"] and row["direction_hit"]


def test_ungraded_window_is_reserved_and_changes_are_not_shorts():
    def call(day, author="house"):
        return dict(decision=dict(registered=f"2026-01-{day}T12:00:00+00:00", report_id=str(day),
                    action="SELL", revision="changed"), author=author, registered_request=True,
                    scheduled_entry=date(2026,1,day+1), scheduled_exit=date(2026,4,day), due=date(2026,4,day), status="published",
                    ticker="ABC", key=str(day))
    rows = [call(13), call(14), call(13,"opus"), call(13,"astra")]
    grades.select_primary(rows)
    assert rows[0]["primary"] and not rows[1].get("primary")
    result = grades.scorecard(rows, ("house","opus","astra"), date(2026,5,1))["author"]
    assert result["house"]["gaps"] == result["house"]["overlapping"] == 1
    for row in rows:
        row.update(entry="a", mark="b", stock=.1, spy=.2, excess=-.1, correct=True)
    assert grades.scorecard(rows, ("house","opus","astra"), date(2026,5,1))["author"]["house"]["matched"] == 1
    rows[-1]["entry"] = "other"
    assert grades.scorecard(rows, ("house","opus","astra"), date(2026,5,1))["author"]["house"]["matched"] == 0
    assert grades.action_comparison("REDUCE", True, -.3)["proposed"] == pytest.approx(-.1505)
    assert grades.action_comparison("BUY", False, .3)["proposed"] == pytest.approx(1.3/1.001-1)
    assert grades.action_comparison("SELL", False, -.3) is None
    assert grades.action_comparison("HOLD", True, .3) is None


@pytest.mark.asyncio
async def test_first_filed_quarter_and_cash_differences_survive_amendment(db, monkeypatch):
    monkeypatch.setattr(actuals, "utcnow", lambda: _stamp("2026-09-20"))
    record = dict(kind=history.DECISION, author="house", ticker="ABC", late=False,
                  registered="2026-06-18T12:00:00+00:00",
                  forecast=dict(next_end="2026-06-30", base=dict(
                      revenue=125, operating_margin=.19, operating_cash_flow=4, capex=3)))
    await save_evidence(db, record)
    def quarter(q, v, *, cumulative=False):
        return dict(val=v, form="10-Q", fy=2026, fp=f"Q{q}", accn=f"q{q}",
            start="2026-01-01" if q == 1 or cumulative else "2026-04-01",
            end="2026-03-31" if q == 1 else "2026-06-30", filed="2026-04-20" if q == 1 else "2026-07-18")
    facts = {"us-gaap": {k: {"units":{"USD": vs}} for k, vs in {
        "Revenues":[quarter(2,120)], "OperatingIncomeLoss":[quarter(2,24)],
        "NetCashProvidedByUsedInOperatingActivities":[quarter(1,5), quarter(2,12,cumulative=True)],
        "PaymentsToAcquirePropertyPlantAndEquipment":[quarter(1,1), quarter(2,5,cumulative=True)]}.items()}}
    await actuals.capture_actuals(db,"ABC",facts,"issuer")
    n = await _count(db)
    await actuals.capture_actuals(db,"ABC",facts,"issuer")
    assert await _count(db) == n
    facts["us-gaap"]["Revenues"]["units"]["USD"].append(
        dict(quarter(2,125), form="10-Q/A", filed="2026-08-31", accn="q2a"))
    await actuals.capture_actuals(db,"ABC",facts,"issuer")
    assert await _count(db) == n+1
    rows = [{"decision":dict(record, revision="first"), "ticker":"ABC"}]
    output = await actuals.component_summary(db, rows, date(2026,9,20))
    assert rows[0]["components"]["revision"]
    assert output["metrics"]["revenue"]["mae"] == pytest.approx(5/120)
    assert output["metrics"]["operating_margin"]["mae"] == pytest.approx(.01)
    assert output["metrics"]["operating_cash_flow"]["mae"] == pytest.approx(3/7)
    assert output["metrics"]["capex"]["mae"] == pytest.approx(.25)

def test_unreviewed_calendar_cannot_select_a_shifted_window(monkeypatch):
    day, due = date(2026,1,16), date(2029,1,16)
    def reviewed(d):
        if d.year >= 2029:
            raise ValueError("Unreviewed year")
        return d.weekday()<5 and d != date(2026,1,19)
    monkeypatch.setattr(grades,"session",reviewed)
    event = dict(ticker="AAA", author="house", key="r", due=due, scheduled_entry=date(2026,1,20),
        scheduled_exit=None, target=10, target_day=due, registered_request=True, status="published",
        decision=dict(registered=_stamp(str(day)).isoformat(), report_id="id", action="HOLD",
                      revision="first", held=False))
    grades.select_primary([event])
    assert event["calendar_pending"] and event["target_calendar_pending"]
    assert not event.get("primary") and not event.get("primary_target")
    candidates = list(grades.capture_windows(day,due,due+timedelta(days=2)))
    assert candidates == [(date(2026,1,20), due+timedelta(days=d)) for d in range(3)]
    grades.frozen_grade(event, {}, due, 36)
    assert event["correct"] is None and event["reason"] == "Exchange calendar pending"
    score = grades.scorecard([event], ("house",), due)["author"]["house"]
    assert score["calendar_pending"] == 1 and score["count"] == score["overlapping"] == 0
