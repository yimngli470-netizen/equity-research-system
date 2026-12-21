"""Historical comparisons must stay separate from published calls."""
from datetime import date, timedelta
from types import SimpleNamespace as Obj

import pytest

from app.models.stock import Stock
from app.valuation_model.amazon_lenses import _case, equity_factor
from app.valuation_model.model_replay import (
    Quotes, amazon_panel, anniversary, estimates, evaluate, multiple, ordinary_panel,
    report, shares_in_millions, value_dcf,
)


def synthetic(n=14):
    return [dict(price=10+i, sales=40, gross=20, shares=10, oi=4, ni=3, netdebt=5,
                 period=date(2018, 1, 1) + timedelta(days=90*i),
                 date=date(2018, 2, 2) + timedelta(days=90*i),
                 filed=date(2018, 2, 1) + timedelta(days=90*i), yoy=.1) for i in range(n)]


def test_no_current_or_future_close_in_estimate():
    panel = synthetic()
    q = Quotes([])
    before = evaluate(panel, q, 8)
    panel[4]["price"] = 1000
    panel[5]["sales"] = 9999
    after = evaluate(panel, q, 8)
    assert before[0]["models"]["sales"] == pytest.approx([11.5, 12.65])
    assert after[0]["models"]["sales"] == before[0]["models"]["sales"]
    assert after[0]["models"]["flat"] == [13, 1000]
    assert after[0]["outcomes"] == [None]*3
    assert before[0]["models"]["evSales"][0] == pytest.approx(11.5)


def test_fixed_window_skips_warmup_and_never_refits():
    rows = evaluate(synthetic(), Quotes([]), 0)
    assert len(rows) == 7
    assert {r["models"]["sales"][0] for r in rows} == {13}
    assert {r["models"]["sales"][0] for r in evaluate(synthetic(), Quotes([]), 4)} != {13}


def test_market_gaps_and_leap_anniversaries():
    d = date(2020, 2, 29)
    assert anniversary(d, 1) == date(2021, 2, 28)
    q = Quotes([(date(2021, 3, 1), 5), (date(2022, 3, 7), 10), (d, float("nan"))])
    assert q.at(anniversary(d, 1)) == date(2021, 3, 1)
    assert q.at(anniversary(d, 2)) is None
    assert q.at(d) is None


def test_target_date_stays_fixed_across_pending_weekend_and_missing_closes():
    panel = synthetic(5)
    panel[-1].update(date=date(2025, 10, 31), filed=date(2025, 10, 30))
    target = date(2026, 10, 31)
    monday = date(2026, 11, 2)
    pending, settled, missing = [
        evaluate(panel, Quotes(prices), 4)[0]
        for prices in ([], [(monday, 279)], [(target + timedelta(days=7), 300)])
    ]
    assert pending["targetDate"] == settled["targetDate"] == missing["targetDate"] == target
    assert pending["models"] == settled["models"] == missing["models"]
    assert settled["dates"][0] == monday and settled["outcomes"][0] == 279
    for point in (pending, missing):
        assert point["dates"][0] is None and point["outcomes"][0] is None


def test_chart_closes_do_not_create_extra_outcomes(monkeypatch):
    panel = synthetic(6)
    start = panel[4]["date"]
    latest = panel[5]["date"] + timedelta(days=10)
    monkeypatch.setattr("app.valuation_model.model_replay.ordinary_panel", lambda *_: panel)
    prices = [(latest, 25), (start, 20), (start - timedelta(days=1), 18), (latest - timedelta(days=1), 0)]
    r = report(Obj(ticker="Z", archetype=None, sector=None), [], prices, 4)
    assert r["closes"] == [dict(date=start, price=20), dict(date=latest, price=25)]
    assert r["latest"] == latest and len(r["points"]) == 2
    assert all(p["outcomes"][0] is None for p in r["points"])


def test_missing_metric_is_not_zero_or_a_fabricated_cash_flow():
    sample = synthetic(4)
    sample[1]["ni"] = -1
    assert multiple(sample, "earnings") is None
    r = dict(sample[-1], netdebt=None)
    assert set(estimates(r, sample)) == {"sales"}
    assert estimates(dict(r, shares=None), sample) == {}
    assert estimates(dict(sample[-1], yoy=None), sample)["sales"][1] is None


def test_financials_do_not_get_industrial_cash_models():
    panel = [dict(r, book=25) for r in synthetic(6)]
    result = estimates(panel[-1], panel[:-1], True)
    assert set(result) == {"book", "earnings"}
    assert result["book"][0] == result["book"][1]


def test_share_bases_are_normalized_once_and_unknown_jumps_reset():
    assert [shares_in_millions("NVDA", v*1e6) for v in (600, 2400, 24000)] == [24000]*3
    assert [shares_in_millions("GOOGL", v*1e6) for v in (650, 13000)] == [13000]*2
    panel = synthetic(10)
    for p in panel[5:]:
        p["shares"] *= 2
    rows = evaluate(panel, Quotes([]), 8)
    assert "sales" not in rows[1]["models"]
    assert "sales" in rows[5]["models"]


def test_no_same_day_or_undated_input_or_missing_quarter():
    rows = [Obj(period_end_date=r["period"], filed_date=r["filed"], revenue=1e8, net_income=1e7,
                total_equity=1e8, shares_outstanding=1e7, total_debt=None, cash_and_equivalents=None,
                gross_profit=3e7, operating_income=1e7, operating_cash_flow=2e7, free_cash_flow=1e7)
            for r in synthetic(8)]
    q = Quotes([(r.filed_date, 10) for r in rows] + [(rows[-1].filed_date+timedelta(days=1), 11)])
    assert ordinary_panel("Z", rows, q)[0]["price"] == 11
    assert not ordinary_panel("Z", rows[:6]+rows[7:], q)
    rows[5].filed_date = None
    assert not ordinary_panel("Z", rows, q)


def test_dcf_roll_excludes_first_cash_flow():
    r = synthetic()[0]
    spot, next_year = value_dcf(r, .20)
    first = 44*.11*.75 - 4/2
    assert next_year*10+5 == pytest.approx((spot*10+5)*1.09 - first)


def test_issuer_panel_source_and_amazon_components():
    prices = Quotes([(date(2026, 11, 2), 245.63)])
    p = amazon_panel(prices)
    r = p[-1]
    assert r["filed"] == date(2026,10,30)
    assert r["basket"] == pytest.approx(8*161382 + 4*84834 + 1.8*(797455-161382-84834))
    assert r["ebitda"] == 183719
    assert r["netdebt"] == 66106
    assert all(x["filed"] < x["date"] and x["url"].startswith("https://www.sec.gov/") for x in p)


def test_equity_hurdle_reprices_at_required_margin():
    factor, terminal, sales = equity_factor(1_000_000, 10_000, .12, .12)
    assert 0 < terminal < 1 and sales > 1_000_000
    assert 0 < 250 / factor < 1
    assert equity_factor(1_000_000, 10_000, .12, .08)[0] > factor
    assert equity_factor(1_000_000, 10_000, .12, .12, 5)[0] > factor
    assert equity_factor(1_000_000, 20_000, .12, .12)[0] == pytest.approx(factor / 2)


def test_amazon_bridge_checks_forecast_identity_and_residual():
    r = amazon_panel(Quotes([(date(2026, 11, 2), 245.63)]))[-1]
    qs = [dict(revenue=230e9, operating_income=32e9, end_approx=str(i)) for i in range(12)]
    cash = [dict(value=0, shares=11e9, reported_fcf=-5e9, repurchase_cash=0,
                 start=str(r["period"]), end=str(i)) for i in range(12)]
    bridge = [dict(note_coupon=0, interest=0, day=str(i)) for i in range(12)]
    inputs = dict(forecast="valid", period=str(r["period"]), terms=dict(face=13e9),
                  net_proceeds=12.96e9, proceeds_cost=1.385e9)
    dcf = dict(cash_flows=cash, financing=dict(inputs=inputs, explicit=dict(gap=0, quarters=bridge)))
    args = ("base", dict(quarters=qs), dcf)
    case = _case(*args, "valid", r, 264, 1.1, 15)
    assert case["net"] == pytest.approx(66106 + 20000 + 1425)
    assert case["parts"] == pytest.approx(sum(case["contrib"])-case["net"]/11000)
    assert case["residual"] + case["aws"] + case["other"] == pytest.approx(920000)
    with pytest.raises(ValueError):
        _case(*args, "wrong", r, 264, 1.1, 15)
    cash[-1]["value"] = 100.
    with pytest.raises(ValueError):
        _case(*args, "valid", r, 264, 1.1, 15)


def test_price_only_history_keeps_latest_month_and_never_invents_filing():
    prices = [(date(2021, 12, 30), 20), (date(2021, 12, 31), 23)]
    r = report(Obj(ticker="Z", archetype=None, sector=None), [], prices)
    assert r["fallback"] == [dict(date=prices[-1][0], price=23)]
    assert not r["points"] and not r["closes"] and r["reason"]


async def test_read_only_endpoint(db, client):
    db.add(Stock(ticker="LENS", name="Lenses"))
    await db.commit()
    url = "/api/decision/lens/valuation-history"
    assert (await client.get(url)).json()["ticker"] == "LENS"
    assert (await client.get(url+"?window=6")).status_code == 422
    assert (await client.get(url.replace("lens", "absent"))).status_code == 404



def test_negative_derived_quarter_cannot_create_a_tiny_positive_sales_base():
    from app.valuation_model.model_replay import usable_revenue
    rows = [Obj(revenue=v, gross_profit=None) for v in (50, 50, 50, -149)]
    assert not usable_revenue(rows)
    rows[-1] = Obj(revenue=2, gross_profit=15)
    assert not usable_revenue(rows)
    rows[-1] = Obj(revenue=50, gross_profit=15)
    assert usable_revenue(rows)


def test_repeated_inconsistent_reported_share_units():
    from app.valuation_model.model_replay import suspect_units
    normal = Obj(eps=1., net_income=1e8, shares_outstanding=1e8)
    issued = Obj(eps=1., net_income=1e8, shares_outstanding=2e8)
    assert not suspect_units([normal, normal, issued, normal])
    assert suspect_units([normal, issued, issued, normal])
