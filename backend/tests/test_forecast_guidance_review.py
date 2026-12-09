from datetime import date, timedelta

import pytest

from app.forecast.issuer_guidance import guidance_sources, guidance_packet, check_guidance
from app.models.document import Document
from app.valuation_model.review import scenario_packet, check_review


@pytest.mark.asyncio
async def test_issuer_updates_are_dated_deduplicated_and_quoted(db):
    today = date.today()
    original = "Financial outlook. We expect revenue of $8–10 billion."
    revised = "We withdraw our revenue outlook pending further information."
    for days, kind, url, body in [(8, "earnings_release", "release", original),
                                  (8, "current_exhibit", "release", original),
                                  (2, "current_report", "update", revised),
                                  (-1, "current_report", "future", revised),
                                  (1, "news", "commentary", revised)]:
        db.add(Document(ticker="ABC", date=today-timedelta(days=days), doc_type=kind,
                        title=kind, source_url="https://issuer.test/"+url, content=body))
    await db.commit()
    sources = await guidance_sources(db, "ABC")
    assert [s["source"].split("/")[-1] for s in sources] == ["update", "release"]
    packet = guidance_packet(sources)
    review = [dict(source_id=k, passage_ids=list(src["passages"]), application="Revenue guidance review")
              for k, src in packet.items()]
    assert check_guidance(review, packet)[0]["quotes"] == [revised]
    with pytest.raises(ValueError):
        check_guidance(review[1:], packet)
    review[0]["passage_ids"] = ["P999"]
    with pytest.raises(ValueError):
        check_guidance(review, packet)


def test_judge_reviews_blended_target_and_matching_earnings_including_losses():
    cases = {name: dict(blended=100, eps_at_horizon=eps, multiple_pe=42, multiple_eps=13,
                        w_dcf=.6, revenue_growth=.1, operating_margin=.15)
             for name, eps in (("bear", -2), ("base", 4), ("bull", 7))}
    cases["bear"]["w_dcf"] = 1
    packet = scenario_packet({"multiple_basis": "peer GAAP"}, cases, 110, 123)
    assert packet["cases"]["bear"]["applied_earnings_multiple"] is None
    assert packet["cases"]["bear"]["earnings_multiple_basis"] is None
    assert "DCF only" in packet["cases"]["bear"]["valuation_method"]
    assert packet["cases"]["base"]["earnings_multiple_basis"] == "peer GAAP"
    assert [c["implied_forward_pe"] for c in packet["cases"].values()] == [None, 25, 14.29]
    review = dict(status="accepted", reconciliation="The weighted return justifies caution.",
                  cases={k: dict(target=100, implied_forward_pe=v["implied_forward_pe"], reason="Margin path")
                         for k,v in packet["cases"].items()})
    report = dict(scenario_review=review, scenario_probabilities=dict(bear=.2, base=.6, bull=.2))
    assert check_review(report, packet) is None
    review["status"] = "challenged"
    assert "challenged" in check_review(report, packet)
    review["status"] = "accepted"
    report["scenario_probabilities"]["bear"] = -.1
    assert check_review(report, packet)
    review["cases"]["base"]["implied_forward_pe"] = 42
    assert "different base implied_forward_pe" in check_review(report, packet)


@pytest.mark.asyncio
async def test_new_quarter_guidance_waits_for_the_matching_financials(db):
    from app.forecast.issuer_guidance import check_forecast_period, ForecastAwaitingActuals
    from app.models.financial import Financial
    period = date.today() - timedelta(days=30)
    db.add(Document(ticker="ABC", date=date.today(), doc_type="earnings_release", title="Results",
                    source_url="https://issuer.test/results",
                    content=f"Results for the quarter ended {period:%B %d, %Y}. We expect revenue growth."))
    await db.commit()
    with pytest.raises(ForecastAwaitingActuals, match=str(period)):
        await check_forecast_period(db, "ABC")
    db.add(Financial(ticker="ABC", period="Q1", period_end_date=period, filed_date=date.today()))
    await db.commit()
    await check_forecast_period(db, "ABC")
