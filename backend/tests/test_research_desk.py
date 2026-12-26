from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.assessments.decision_grades import return_key
from app.assessments.opportunities import choose, dates, freeze, read_shortlists, score, screen
from app.assessments.position_review import confirm, position_context
from app.assessments.recommendations import completed
from app.models.accountability import ResearchEvidence
from app.models.portfolio import PortfolioPosition, PortfolioAccount
from app.models.price import DailyPrice
from app.timing.calendar import NY

AT = datetime(2026,12,21,8,tzinfo=NY)
CLOSE = date(2026,12,18)


def row(name, held=False):
    return dict(ticker=name, held=held, period=date(2026,9,30), monitoring=dict(status="current", check_id="a"),
                current=dict(report_id="r", run_id="u", evidence_id="s", quote_day=CLOSE, quote=100,
                             expected_close=CLOSE, label="Hold", entry="Wait"))


def sample(name, growth, cash=10, profile="franchise", n=8):
    quarters = [SimpleNamespace(source="edgar", filed_date=AT.date(), period_end_date=date(2026,9,30)-timedelta(days=91*i), free_cash_flow=cash,
                                revenue=100+growth if i < 4 else 100, operating_income=30 if i < 4 else 10)
                for i in range(n)]
    return screen(row(name), quarters, profile)


def test_discovery_controls_include_eligible_nonselections_and_no_auto_entry():
    items = [sample("NOW",15), sample("BAD",20,-1), sample("KEEP",11), sample("FLAT",0),
             sample("AMZN",16), sample("SMALL",3), sample("MU",19,profile="cycle"),
             screen(row("OWN",True), [], "franchise")]
    result = choose(items)
    assert result["selected"] == ["AMZN","NOW","KEEP"]
    assert result["simple"] == ["BAD","AMZN","NOW"]
    assert len(result["eligible"]) == 6
    assert all(r["entry"]=="Wait" and r["reason"] for r in items)
    assert sample("MU",15,profile="cycle",n=20)["candidate"]
    assert not sample("SOFI",15,profile="bank")["eligible"]
    for flag in ("unknown","blocked"):
        missing = row("LOST")
        missing["monitoring"]["status"] = flag
        assert not screen(missing, [], "franchise")["eligible"]


def test_shortlist_windows_missing_benchmark_costs_and_distribution():
    item = dict(at=AT.isoformat(), eligible=["AAA","BBB"], selected=["AAA"], simple=["BBB"], cost=.001)
    start, end = dates(item, 3)
    assert start == date(2026,12,22) and end == date(2027,3,22)
    bars = {return_key(t, start, end):dict(entry=[100,100], exit=[100,v])
            for t, v in (("AAA",110),("BBB",90),("SPY",105))}
    assert score(item, 3, bars, start, set())["status"]=="pending"
    assert score(item, 3, bars, end, {"BBB"})["missing"] == ["BBB"]
    assert score(item, 3, {}, end, set())["missing"] == ["AAA","BBB","SPY"]
    result = score(item, 3, bars, end, set())
    assert result["selected"] == pytest.approx(1.10*.999/1.001-1)
    assert result["eligible"] == pytest.approx(.999/1.001-1)
    assert result["simple"] < result["eligible"] < result["spy"]
    assert score(item,36,bars,date(2030,1,1),set())["status"] == "calendar pending"


async def test_reading_empty_book_and_preview_never_registers_or_enrolls(client,db):
    for url in ("portfolio/cash","portfolio/book","track-record/briefing?coverage=true","track-record/opportunities"):
        assert (await client.get("/api/"+url)).status_code == 200
    assert not list(await db.scalars(select(ResearchEvidence)))
    assert not list(await db.scalars(select(PortfolioPosition)))
    assert not list(await db.scalars(select(PortfolioAccount)))


async def test_weekly_empty_record_survives_new_eligibility_and_transport_retry(db):
    first = await freeze(db,AT,[])
    later = await freeze(db,AT+timedelta(days=2),[row("TEST")])
    assert first.id == later.id and not later.payload["rows"]
    second = await freeze(db,AT+timedelta(days=7),[row("TEST")])
    await db.commit()
    assert first.id != second.id
    result = await read_shortlists(db, {"rows":[]})
    assert len(result["history"])==2
    assert result["history"][0]["rows"][0]["ticker"]=="TEST"
    assert all(x["status"]=="empty" for x in result["history"][1]["outcomes"])


async def test_unconfirmed_unknown_and_expired_sizes_never_generate_a_trade(db):
    stock = PortfolioPosition(ticker="QQQ", shares=4)
    db.add(stock)
    await db.commit()
    with pytest.raises(ValueError):
        await confirm(db)
    db.add(PortfolioAccount(cash=200))
    await db.commit()
    positions = {"QQQ":stock}
    assert not (await position_context(db, positions, CLOSE, AT))["confirmed"]
    receipt = await confirm(db)
    at = datetime.fromisoformat(receipt.payload["at"])
    expected = completed(at)
    assert not (await position_context(db, positions, expected, at))["confirmed"]
    db.add(DailyPrice(ticker="QQQ", date=expected, open=50, high=50, low=50, close=50,
                      adj_close=50, volume=10))
    await db.commit()
    assert (await position_context(db, positions, expected, at))["confirmed"]
    assert not (await position_context(db, positions, expected, at+timedelta(days=8)))["confirmed"]
    stock.shares = 3
    assert not (await position_context(db, positions, expected, at))["confirmed"]


async def test_active_index_import_uses_same_coverage_for_history_and_current_view(db, client):
    from app.models.stock import Stock
    from app.assessments.decision_history import _membership
    db.add_all([Stock(ticker=t, name=t, coverage_tier="universe", active=t != "OLD")
                for t in ["ISRG", "GLW", "OLD"]])
    await db.commit()
    current = (await client.get("/api/track-record/briefing?coverage=true")).json()
    assert {r["ticker"] for r in current["rows"]} == {"GLW","ISRG"}
    record = await _membership(db, "GLW")
    assert record["covered"] and record["universe"] == ["GLW","ISRG"]
    assert (await client.get("/api/universe/status")).json()["watchlist"] == 2
