from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.accountability.store import utcnow
from app.assessments.history import begin_run, record_report
from app.assessments.performance import after, issued_forecast
from app.models.stock import Stock


def estimate(due):
    return dict(version="conditional-12m-v1", kind="market", source="issued",
                date=due, low=60, usd=150, high=220, confidence="low", method="P/E",
                condition="Assumes 15× earnings.", price_at=100, price_date="2026-12-24", check=None)


def test_history_rejects_reconstructions_and_unissued_cases():
    due = "2027-12-26"

    def visible(forecast, author="house", status="published"):
        return issued_forecast(SimpleNamespace(author=author, status=status,
            body=dict(conditional_forecast=forecast, target_date=due)))

    f = estimate(due)
    assert visible(f) == f
    assert visible(f, author="astra") is None
    assert visible(f, author="opus") is None
    assert visible(f, status="failed") is None
    for invalid in (None, {}, dict(f, source="reconstructed"), dict(f, date="2029-12-26"),
                    dict(f, usd=0), dict(f, high=99), dict(f, confidence="certain")):
        assert visible(invalid) is None


@pytest.mark.asyncio
async def test_same_day_condition_does_not_revise_history_or_create_a_scored_target(db, client):
    db.add(Stock(ticker="ABC", name="Test"))
    await db.commit()
    old = await begin_run(db, "ABC", uuid4(), house_refresh=True)
    due = str(after(old.as_of, 12))
    body = dict(status="review_required", targets=[], target_date=due, judge_leaning="neutral",
                report_markdown="Investment view (1–3 years). Hold existing shares.")

    async def publish(run, report):
        await record_report(db, run.id, "house", status="published", model="House", verdict="HOLD",
                            event_at=utcnow(), body=report, evidence={"decision": report})
        await db.commit()

    await publish(old, body)
    new = await begin_run(db, "ABC", uuid4(), house_refresh=True)
    f = estimate(due)
    await publish(new, dict(body, conditional_forecast=f))
    history = "/api/independent-assessments/ABC/runs/"
    first, = (await client.get(history + old.id)).json()["reports"]
    second, = (await client.get(history + new.id)).json()["reports"]
    assert not first.get("conditional_forecast") and first["body"] == body
    assert second["conditional_forecast"] == f
    assert second["house_view"]["entry"] == "Deferred"
    data = (await client.get("/api/track-record/performance?ticker=ABC")).json()
    rows = {r["key"]: r for r in data["rows"]}
    assert not rows[old.id].get("conditional_forecast")
    row = rows[new.id]
    assert row["conditional_forecast"] == f
    assert row["decision"]["revision"] == "unchanged"
    assert row["rating"] == "HOLD" and not row["deferred"]
    assert row["house_view"]["entry"] == row["decision"]["entry"] == "Deferred"
    assert row["target"] is row["target_day"] is row["target_hit"] is None
    assert not row.get("primary_target") and not row.get("tension")
    assert data["prospective"]["author"]["house"]["targets"] == 0

    # A later independent assessment may identify a distribution for this same run.
    run = await begin_run(db, "ABC", uuid4())
    await publish(run, dict(body, conditional_forecast=f))
    await record_report(db, run.id, "opus", status="published", model="Opus", verdict="Hold",
                        event_at=utcnow(), body={"report_markdown": "Spin-off, combined value per current share."},
                        evidence={"test": "distribution"})
    await db.commit()
    reports = (await client.get(history + run.id)).json()["reports"]
    house = next(r for r in reports if r["author"] == "house")
    assert not house.get("conditional_forecast") and house["body"]["conditional_forecast"] == f
    rows = (await client.get("/api/track-record/performance?ticker=ABC")).json()["rows"]
    assert all(r["distribution_review"] and not r.get("conditional_forecast")
               for r in rows if r["key"] == run.id)
