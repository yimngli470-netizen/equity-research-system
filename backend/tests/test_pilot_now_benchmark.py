"""Synthetic paths only. The private comparison retains the actual forecast."""
from copy import deepcopy
from datetime import date
from decimal import Decimal as D

import pytest

from app.valuation_model.pilot.horizon import roll_flows
from app.valuation_model.pilot.issuers.now import prepare, run_case
from app.valuation_model.pilot.now_benchmark import benchmark
from tests.test_valuation_pilot_now import DAY, forecast


def test_retained_cash_at_stub_and_dated_payments():
    # One dollar per day, no yield on what has accrued. Debt falling due
    # after the operating horizon still belongs to the equity holder.
    args = dict(cash=100, reserve=20, anchor="2027-01-01", terminal=1000,
                terminal_date="2027-01-31", shares=10, rate=D(".10"),
                flows=[(None, "2028-01-16", -105, D(".05")),
                       ("2027-01-11", "2027-01-31", 20, None),
                       (None, "2027-01-16", -40, D(".01")),
                       (date(2027, 1, 1), date(2027, 1, 11), D(10), None)])
    before = roll_flows(**args, as_of="2027-01-15")
    on = roll_flows(**args, as_of=date(2027, 1, 16))
    assert before["cash"] == 114
    assert on["cash"] == 75
    assert on["surplus"] == 55
    assert [f["cash"] for f in on["flows"]] == [15, -105]
    assert on["pv_dated"] == -100
    assert on["net_claims"] == -45
    assert on["operating_pv"] + on["net_claims"] == on["equity"]
    assert on["per_share"] == on["equity"]/10
    assert roll_flows(**args, as_of="2027-01-31")["operating_pv"] == 1000
    assert on == roll_flows(**(args | {"flows": list(reversed(args["flows"]))}),
                            as_of="2027-01-16")


@pytest.mark.parametrize("changes", [
    {"as_of": "2026-12-31"}, {"as_of": "2027-02-01"},
    {"reserve": 101}, {"rate": "-.01"},
    {"flows": [("2027-01-02", "2027-01-31", 29, None)]},
    {"flows": [("2027-01-01", "2027-01-30", 29, None)]},
    {"flows": [("2027-01-01", "2027-01-31", 30, None),
               (None, "2027-01-01", -10, ".05")]},
])
def test_bad_roll_inputs(changes):
    args = dict(cash=100, reserve=20, anchor="2027-01-01", terminal=1000,
                terminal_date="2027-01-31", shares=10, rate=D(".10"), as_of="2027-01-16",
                flows=[("2027-01-01", "2027-01-31", 30, None)])
    with pytest.raises(ValueError):
        roll_flows(**(args | changes))


def test_benchmark_preserves_forecast_and_extends_the_same_cash_path():
    f = forecast()
    snapshot = deepcopy(f)
    inputs = prepare(f, DAY)
    case = run_case(inputs, "base")
    result = benchmark(f, str(DAY))
    assert f == snapshot
    orig, revised = result["original"], result["revised"]
    for k in ("today", "month_12"):
        assert orig[k]["per_share"] == case["value"][k]["per_share"]

    # Cover the stub in the first annual extension and all payments due
    # through the horizon. Only future debt service remains discounted.
    end = date(2029, 12, 21)
    annual = case["value"]["years"][3]
    paid = sum(i["amount"] for i in case["options"]["post_year3_cash"] if i["date"] <= str(end))
    accrued = annual["cash"] * (end-date(2029, 9, 30)).days / 365
    expected_cash = case["quarters"][-1]["funding"]["closing_cash"] + paid + accrued
    assert abs(orig["month_36"]["cash"] - expected_cash) < D(".01")
    assert orig["month_36"]["as_of"] == str(end)
    assert all(f["date"] > str(end) for f in orig["month_36"]["flows"])
    assert revised["month_36"]["pv_dated"] == orig["month_36"]["pv_dated"]
    assert revised["today"]["per_share"] < orig["today"]["per_share"]
    assert revised["assumptions"]["mature_margin"] == D(".134")
    assert revised["assumptions"]["rate"] == D(".11")
    year = revised["year_3"]
    assert year["period_end"] == "2029-09-30"
    assert year["sales"] == orig["year_3"]["sales"]
    assert abs(year["pre_deal"] - year["cash"] - year["sales"]*D(".03")) <= D(".02")
    assert (year["pre_deal"] - year["proxy"]
            == orig["year_3"]["pre_deal"] - orig["year_3"]["proxy"])
    with pytest.raises(ValueError, match="December 21"):
        benchmark(f, "2026-12-22")
