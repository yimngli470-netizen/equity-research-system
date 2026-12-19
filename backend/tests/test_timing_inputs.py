"""Database and publication boundaries for long-horizon study 016."""
from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.assessments.history import begin_run, record_report
from app.models.financial import Financial
from app.models.portfolio import PortfolioPosition
from app.models.price import DailyPrice
from app.models.stock import Stock
from app.pipeline import technical_coverage as queue
from app.timing.calendar import stamp
from app.timing.inputs import opinion, snapshot

START = stamp("2026-12-19T08:00:00Z")
DAY = date(2026,12,21)


def report(signal="BUY"):
    issued = START+timedelta(hours=2)
    run = SimpleNamespace(id="run", as_of=START.date(), event_at=issued, recorded_at=issued)
    body = dict(targets=[dict(date="2027-12-18",usd=125)], status="ready", valuation_day="2026-12-19",
                price_at=95, price_date="2026-12-18", judge_leaning="bull",
                report_markdown="Investment view (1–3 years). Support.",
                reconciliation={"measures":{"weighted_target":125}})
    row = SimpleNamespace(id="report", verdict=signal, event_at=issued, recorded_at=issued,
                          status="published", body=body)
    return run,row


def test_house_policy():
    run,row = report()
    assert opinion(run,row,START,DAY)["status"] == "buy"
    assert opinion(run,row,START+timedelta(days=1),DAY)["status"] == "prelaunch"
    assert opinion(run,row,START,DAY+timedelta(days=35))["status"] == "expired"
    assert opinion(run,None,START,DAY)["status"] == "pending"
    for change in (dict(status="trial"),dict(method_disagreement=True),dict(valuation_day="2026-12-15"),
                   dict(reconciliation={}),dict(judge_leaning="bear"),dict(price_at=150),dict(targets=[])):
        run,row = report()
        row.body.update(change)
        assert opinion(run,row,START,DAY)["status"] == "review"
    for signal,expected in (("SELL","sell"),("STRONG_SELL","sell"),("REDUCE","reduce")):
        run,row = report(signal)
        row.body["targets"]=[]
        assert opinion(run,row,START,DAY)["status"] == expected
    row.status="failed"
    assert opinion(run,row,START,DAY)["status"] == "failed"


@pytest.mark.asyncio
async def test_dynamic_union_chart_cutoff_and_newer_pending(db):
    from datetime import datetime,timezone
    from app.timing.calendar import NY
    now = datetime.now(timezone.utc)
    today = now.astimezone(NY).date()
    db.add_all([Stock(ticker=t,name=t,active=t=="BBB") for t in ["AAA","BBB","CCC"]])
    db.add(PortfolioPosition(ticker="AAA",shares=1))
    for d in (today,today-timedelta(days=1)):
        db.add(DailyPrice(ticker="SPY",date=d,open=10,high=12,low=9,close=10,adj_close=10,volume=5))
    await db.commit()
    run = await begin_run(db,"BBB",uuid4())
    await record_report(db,run.id,"house",status="published",model="house",verdict="SELL",
                        event_at=now,body={"report_markdown":"Issued opinion"},evidence={})
    await db.commit()
    args = dict(mode="daily",day=str(today),through=str(today-timedelta(days=1)),
                registered=(now-timedelta(hours=1)).isoformat(),carry=["DDD"])
    sample = await snapshot(db,args,datetime.now(timezone.utc))
    assert sample["universe"] == ["AAA","BBB"]
    assert sample["holdings"] == ["AAA"]
    assert set(sample["opinions"]) == {"AAA","BBB","DDD"}
    assert sample["opinions"]["BBB"]["status"] == "sell"
    assert list(sample["bars"]["SPY"]) == [str(today-timedelta(days=1))]
    await begin_run(db,"BBB",uuid4())
    await db.commit()
    fresh = await snapshot(db,args,datetime.now(timezone.utc))
    assert fresh["opinions"]["BBB"]["status"] == "pending"


@pytest.mark.asyncio
async def test_watchlist_three_author_rotation(db,monkeypatch,tmp_path):
    today = date.today()
    monkeypatch.setattr(queue,"route_for",lambda t:dict(profile="structural"))
    for t in ["AAA","BBB","CCC","DDD","EEE","FFF"]:
        db.add(Stock(ticker=t,name=t,active=t!="BBB"))
        db.add(Financial(ticker=t, period="Q1",period_end_date=today-timedelta(days=28),
                         filed_date=today-timedelta(days=1),source="edgar"))
        db.add(DailyPrice(ticker=t,date=today,open=10,high=12,low=9,close=10,adj_close=10,volume=10))
    db.add(PortfolioPosition(ticker="AAA",shares=1))
    await db.commit()
    recent = await begin_run(db,"CCC",uuid4())
    await record_report(db,recent.id,"house",status="published",model="house",verdict="HOLD",
                        event_at=recent.event_at,body={"report_markdown":"Issued opinion"},evidence={})
    await db.commit()
    preview = await queue.plan(db,today,watchlist=True,manifest=tmp_path/"absent")
    assert preview["scope"] == queue.WATCHLIST and not preview["reserved"]
    assert preview["outside"] == 4 and preview["symbols"] == ["DDD","EEE"]
    assert preview["remaining"] == ["FFF"]
    saved = await queue.plan(db,today,run=True,watchlist=True)
    assert saved["coverage_mode"] == queue.WATCHLIST_FULL and saved["reserved"]
    db.add(PortfolioPosition(ticker="DDD",shares=1))
    (await db.get(Stock,"EEE")).active = False
    await db.commit()
    current = await queue.plan(db,today,run=True,watchlist=True)
    assert current["symbols"] == saved["symbols"] and current["excluded"] == ["DDD","EEE"]
    with pytest.raises(ValueError,match="012 retired"):
        await queue.execute(True)
