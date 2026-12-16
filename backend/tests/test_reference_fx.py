"""Foreign issuer checks use the exact listed close and corresponding FX observation."""
from datetime import date, datetime, timedelta, timezone
import json
from types import SimpleNamespace

import pytest

from app.ingestion import reference_fx as fx
from app.models.price import DailyPrice
from app.valuation_model import specialist, routes


DAY = date(2026, 12, 15)
NOW = datetime(2026, 12, 15, 22, tzinfo=timezone.utc)
SOURCE = "https://example.org/issuer"


def feed(day=DAY, quote='<Cube currency="USD" rate="1.25"/>'):
    return ('<Envelope xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">'
            f'<Cube><Cube time="{day}">{quote}</Cube></Cube></Envelope>')


def test_exact_day_one_rate_and_immutable_capture(tmp_path):
    assert fx.usd_per_euro(feed(), DAY) == 1.25
    for bad in (feed(DAY-timedelta(days=1)), feed(quote=""), feed().replace("USD","GBP"),
                feed().replace("1.25","NaN"), feed().replace("1.25","-1"),
                feed(quote='<Cube currency="USD" rate="1"/>'*2), "<!DOCTYPE test>"):
        with pytest.raises(ValueError):
            fx.usd_per_euro(bad, DAY)
    first = fx.save_observation(tmp_path, DAY, feed(), NOW)
    assert fx.save_observation(tmp_path, DAY, feed(), NOW+timedelta(days=1)) == first
    with pytest.raises(ValueError, match="conflicting"):
        fx.save_observation(tmp_path, DAY, feed().replace("1.25","1.35"), NOW)
    path = next((tmp_path/"fx").glob("*.json"))
    path.write_text(path.read_text().replace("1.25","1.35"))
    with pytest.raises(ValueError, match="verification"):
        fx.matched_rate(tmp_path, DAY, DAY)


def quote(day):
    return DailyPrice(ticker="XYZ", date=day, open=100, high=105, low=97, close=100, adj_close=100, volume=100)


async def test_matched_fx_updates_both_legs_and_leaves_original_snapshot_and_expiry(db, tmp_path, monkeypatch):
    monkeypatch.setattr(specialist, "ROOT", tmp_path)
    snapshot = dict(ticker="XYZ", kind="foreign", captured="2026-12-12", price_date="2026-12-11",
                    currency="EUR", ordinary_per_listing=1, fx_date="2026-12-11", usd_per_local=1.,
                    fx_source=SOURCE, listing_source=SOURCE, eps_basis="basic",
                    quarters=[dict(end=d, eps=2., reported="2026-10-31", source=SOURCE)
                              for d in ["2025-12-31","2026-03-31","2026-06-30","2026-09-30"]])
    plan = dict(ticker="XYZ", kind="foreign", captured="2026-12-14", review_by="2026-12-16",
                period="2026-09-30", rationale="Hypothetical sensitivities for a local-currency business.",
                currency="EUR", sales_m=[100.]*4, profit_m=[20.]*4, annual_range_m=[400.,420.],
                final_quarter_range_m=[95.,110.], historical_margins=[.15,.25,.20,.23,.17],
                history_source=SOURCE, growth=.03, terminal_return=.15, years=5,
                scenarios={k:dict(sales_growth=.1, earnings_growth=.03, reinvestment_return=.15,
                                  discount=.1, fx_change=0.) for k in ("bear","base","bull")})
    (tmp_path/"XYZ.json").write_text(json.dumps(snapshot))
    (tmp_path/"XYZ.outlook.json").write_text(json.dumps(plan))
    route = dict(profile="equipment", reporting_currency="EUR")
    db.add_all([quote(date(2026,12,11)), quote(DAY)])
    await db.commit()
    async def check(day=DAY+timedelta(days=1)):
        return await specialist.specialist_check(db, "XYZ", route, today=day)
    old = await check()
    assert old["outlook"]["historical"] and old["trailing_usd"] == 8
    fx.save_observation(tmp_path, DAY, feed(), NOW)
    current = await check()
    assert current["through"] == str(DAY) and current["matched_fx"]["date"] == str(DAY)
    assert current["source_hash"] == old["source_hash"] and current["trailing_usd"] == 10
    assert current["outlook"]["historical"] is False and current["outlook"]["role"] == "sensitivity_only"
    assert current["outlook"]["cases"]["base"]["price"] == pytest.approx(
        old["outlook"]["cases"]["base"]["price"] * 1.25, abs=.02)
    assert "outlook" not in await check(DAY+timedelta(days=2))
    assert (await check(DAY))["through"] == "2026-12-11"


async def test_only_configured_eur_ingestion_fetches_once_for_completed_close(db, tmp_path, monkeypatch):
    monkeypatch.setattr(specialist, "ROOT", tmp_path)
    monkeypatch.setattr(routes, "route_for", lambda t: {"reporting_currency":"EUR"} if t=="XYZ" else {})
    (tmp_path/"XYZ.json").write_text("{}")
    day = datetime.now(fx.NY).date()
    old = day-timedelta(days=1)
    db.add_all([quote(day), quote(old)])
    await db.commit()
    seen = []
    async def fake_get(self, url):
        seen.append(url)
        return SimpleNamespace(content=feed(old).encode(), raise_for_status=lambda: None)
    monkeypatch.setattr(fx.httpx.AsyncClient, "get", fake_get)
    for ticker in ("ABC", "XYZ", "XYZ"):
        await fx.refresh_euro_reference(db, ticker)
    assert seen == [fx.URL]
    assert fx.matched_rate(tmp_path, old, day)["usd_per_local"] == 1.25
    assert fx.matched_rate(tmp_path, day, day) is None
