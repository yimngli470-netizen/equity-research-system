"""Synthetic forecasts and book equity, paired with the dated SEC history."""
import csv
from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.forecast.model import _add_months
from app.valuation_model import fundamental as fv


DAY = date(2026, 12, 21)


def _inputs(ticker="MSFT", margin=.28, pace=.02, efficiency=1.):
    policy = fv.POLICIES[ticker]
    with Path(fv.__file__).with_name(policy.file + "_filings.csv").open() as stream:
        rows = [r for r in csv.DictReader(stream) if date.fromisoformat(r["filed"]) <= DAY][-21:]
    # Set historical capital such that each $1 invested earns 'efficiency' in incremental sales.
    book = [SimpleNamespace(period_end_date=date.fromisoformat(r["period"]), source="edgar",
                            filed_date=date.fromisoformat(r["filed"]),
                            total_equity=1e6 * (float(r["sales"]) / efficiency - float(r["netdebt"])))
            for r in rows]
    quarters = []
    for i in range(1, 13):
        sales = float(rows[-1]["sales"]) * 1e6 / 4 * (1 + pace)**i
        quarters.append(dict(end_approx=str(_add_months(book[-1].period_end_date, 3*i)),
                             revenue=sales, operating_income=sales * margin))
    return SimpleNamespace(id=123, ticker=ticker, as_of=DAY, content_sha256="a"*64,
                           projections={"base": {"quarters": quarters}}), book


def _target(value):
    market = dict(version=fv.POLICIES[value["ticker"]].model, forecast=value["forecast_hash"],
                  source=value["source"], period=value["period"], opening_debt=value["opening_debt"],
                  opening_shares=value["shares"])
    return dict(as_of=str(DAY), price_at=100, horizon_months=12, price_target=123,
                method=dict(status="ready", target_date=value["target_date"], financial_end=value["period"],
                            scenario_packet={"forecast_id": value["forecast_id"]}, market_model=market))


@pytest.mark.parametrize("ticker", ["MSFT", "NOW", "NVDA", "AMZN", "GOOGL"])
def test_only_operating_inputs_can_move_the_estimate_before_comparison(ticker):
    forecast, book = _inputs(ticker)
    value = fv.build(ticker, DAY, forecast, book)
    assert value["status"] == "ready" and not value["reconstructed"]
    assert value["target_date"] == "2027-12-21" and "upside" not in value
    assert value["low"] < value["value"] < value["high"]
    assert value["sales_to_capital"] == pytest.approx(1)
    assert value["operating_margin"] == pytest.approx(.28)
    assert value["nopat"] == pytest.approx(value["second_sales"] * .28 * (1 - value["tax_rate"]))
    assert len(set(value["history_periods"])) == 4 and max(value["history_periods"]) < value["period"]
    assert value["starting_growth"] == min(value["history_growth"], value["revenue_growth"], .25)
    assert fv.matches(ticker, _target(value), value)
    for price in (80, 100, 120):
        forecast.projections["base"].update(price_at=price, wacc=price/1000, funded_quarters=[])
        for q in forecast.projections["base"]["quarters"]:
            q.update(eps=price/50, shares=1e9/price, repurchase_reference_price=price)
        assert fv.build(ticker, DAY, forecast, book) == value
        compared = fv.comparison(value, price)
        assert compared.pop("upside") == pytest.approx(value["value"] / price - 1)
        assert compared == value
    assert "upside" not in value
    for quote in (None, 0, -1, float("nan"), True):
        assert fv.comparison(value, quote)["status"] == "unavailable"


@pytest.mark.parametrize("growth", [.01, .03, .10, .25])
def test_growth_at_the_cost_of_capital_has_zero_excess_value(growth):
    policy = fv.POLICIES["MSFT"]
    margin = .35
    after_tax = margin * (1 - policy.tax)
    efficiency = policy.hurdle / after_tax
    enterprise, terminal = fv._enterprise(1000, margin, growth, efficiency, margin, policy, policy.hurdle)
    assert enterprise == pytest.approx(1000 * after_tax / policy.hurdle)
    assert terminal > 0


def test_economics_drive_multiple_and_price_and_first_year_shortfall_is_funded():
    def estimate(**kw):
        return fv.build("MSFT", DAY, *_inputs(**kw))

    base = estimate()
    assert base["net_debt"] == base["opening_debt"]
    assert estimate(margin=.35)["value"] > base["value"]
    assert estimate(pace=.04)["multiple"] != base["multiple"]
    assert estimate(efficiency=.6)["multiple"] < base["multiple"]
    tight = estimate(margin=.10, pace=.04)
    shortfall = (tight["second_sales"] - tight["first_sales"]) - tight["first_sales"] * .10 * (1-tight["tax_rate"])
    assert shortfall > 0
    assert tight["net_debt"] == pytest.approx(tight["opening_debt"] + shortfall)
    assert fv.matches("MSFT", _target(tight), tight)


@pytest.mark.parametrize("problem", ["stale", "future", "unfiled", "source", "gap", "unit", "book", "negative",
                                     "missing", "stalled", "wrong_ticker", "unversioned"])
def test_unusable_inputs_withhold_the_estimate(problem):
    forecast, book = _inputs()
    quarters = forecast.projections["base"]["quarters"]
    if problem == "stale":
        forecast.as_of = DAY - timedelta(days=36)
    elif problem == "future":
        forecast.as_of = DAY + timedelta(days=1)
    elif problem == "unfiled":
        forecast.as_of = book[-1].filed_date - timedelta(days=1)
        assert fv.build("MSFT", forecast.as_of, forecast, book)["status"] == "unavailable"
        return
    elif problem == "source":
        book[-1].source = "unverified"
    elif problem == "gap":
        book.pop(-5)
    elif problem == "unit":
        book[-1].total_equity = float("inf")
    elif problem == "book":
        book[-1].total_equity = 1
    elif problem == "negative":
        quarters[5]["operating_income"] = -1
    elif problem == "missing":
        quarters[4].pop("revenue")
    elif problem == "stalled":
        forecast, book = _inputs(pace=-.01)
    elif problem == "wrong_ticker":
        forecast.ticker = "NOW"
    elif problem == "unversioned":
        forecast.content_sha256 = None
    result = fv.build("MSFT", DAY, forecast, book)
    assert result["status"] == "unavailable" and result["reason"] and "value" not in result


async def test_display_reconstructs_without_storing_or_replacing_dated_result():
    forecast, book = _inputs()
    value = fv.build("MSFT", DAY, forecast, book)
    target = _target(value)
    original = deepcopy(target)
    db = SimpleNamespace(get=AsyncMock(return_value=forecast),
                         scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: book)))
    preview = await fv.display(db, "MSFT", target, DAY)
    assert preview["reconstructed"] and preview["value"] == value["value"]
    assert target == original
    db.get.assert_awaited_once()
    target["method"]["fundamental_value"] = value
    assert await fv.display(None, "MSFT", target, DAY) == fv.comparison(value, 100)
    target["method"]["status"] = "review_required"
    assert (await fv.display(None, "MSFT", target, DAY))["status"] == "unavailable"


@pytest.mark.parametrize("change", [
    {"forecast_hash": "wrong"}, {"forecast_id": 2}, {"source": "other"}, {"period": "2025-09-30"},
    {"ticker": "NOW"}, {"version": "unknown"}, {"shares": 3000}, {"multiple": 1.1}, {"low": -1},
    {"value": float("nan")}, {"target_date": "2027-12-20"},
])
def test_bad_receipt_cannot_be_replaced_with_a_reconstruction(change):
    value = fv.build("MSFT", DAY, *_inputs())
    target = _target(value)
    assert fv.matches("MSFT", target, value)
    assert not fv.matches("MSFT", target, {**value, **change})
