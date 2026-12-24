"""Unit checks on the independent Amazon model, requiring no saved opinions or quotes."""
from decimal import Decimal as D

import pytest

from app.valuation_model.pilot.issuers.amzn_independent import _case, _shorter_terms, _stakes, build


def _leg(name="base", **kw):
    return _case(name, **kw)["legs"][0]


def test_issuer_checks_and_ownership():
    m = build()
    assert m["ticker"] == "AMZN"
    leg = m["cases"]["base"]["legs"][0]
    assert leg["quarter_count"] == 13
    assert leg["cash"] == 55783+58443+12960-1385-30000
    assert leg["debt"] == 180887+380+14495+426+9300+13000
    assert leg["facility"] == 15000
    assert leg["shares"] == 10929
    assert leg["other"] == sum(_stakes(D(".5")))
    low, high = (_leg(deferred_credit=D(i)) for i in (0, 1))
    assert low["rows"] == high["rows"]
    assert high["other"]-low["other"] == D("1547.676309")*83*D(".8")*D(".78")
    assert _leg(extra_shares=D("109.29"))["shares"] == leg["shares"]*D("1.01")
    assert build() == m


@pytest.mark.parametrize("name", ["bear", "base", "bull"])
def test_channel_geographic_tie_and_capex_bridge(name):
    leg = _leg(name)
    rows = leg["rows"]
    assert len(rows) == 20
    q4 = rows[0]
    assert 240000 <= q4["revenue"] <= 247000 and 28500 <= q4["ebit"] <= 33500
    assert q4["capex"]-1500+175670-3482 == 220000
    assert rows[12]["end"] == "2029-12-31" and rows[-1]["end"] == "2036-12-31"
    assert sum(r["other"] for r in rows) == 21473
    assert sum(r["metrics"]["New construction $m"] for r in rows[1:5]) == 145000
    committed = D(48604+57116-8076-9230)
    for row in rows[:13]:
        m = row["metrics"]
        retail = sum(m[k] for k in ("Direct sales $m", "3P fees $m", "Subscriptions and other $m",
                                     "Advertising sales $m"))
        assert abs(m["North America sales $m"]+m["International sales $m"]-retail) < D(".0001")
        assert abs(row["revenue"]-retail-m["AWS sales $m"]) < D(".0001")
        assert abs(row["ebit"]-m["AWS EBIT $m"]-m["North America EBIT $m"]
                   -m["International EBIT $m"]) < D(".0001")
        assert row["capex"] == m["AWS investment $m"]+m["Retail and central investment $m"]
        committed += m["New construction $m"]
        assert row["construction"]+row["commissioned"] == committed
        assert row["commissioned"] >= row["utilized"] >= 0
    final = rows[-1]
    assert leg["margin"] == final["ebit"]/final["revenue"]
    reinvest = (final["ebit"]-final["tax"])*leg["growth"]/leg["roic"]
    assert abs(final["capex"]-final["da"]-reinvest) < D(".0001")


def test_lag_and_cost_stress_do_not_create_spending_capacity():
    base, later, idle, expensive = (_leg(**k)["rows"] for k in
                                    ({}, {"delay": 2}, {"use": D(".70")}, {"power": D(".05")}))
    for i in range(13):
        assert base[i]["metrics"]["New construction $m"] == later[i]["metrics"]["New construction $m"]
        assert base[i]["revenue"] > later[i]["revenue"]
        assert base[i]["commissioned"] == idle[i]["commissioned"]
        assert base[i]["ebit"] > idle[i]["ebit"]
        assert base[i]["revenue"] == expensive[i]["revenue"]
        assert base[i]["ebit"] > expensive[i]["ebit"]
    assert later[0]["commissioned"] == 0
    assert later[0]["capex"] == base[0]["capex"]
    assert sum(r["capex"]-r["da"] for r in base[1:13]) == sum(
        r["capex"]-r["da"] for r in later[1:13])


def test_term_and_financing_stresses_are_incremental():
    base = _leg()["rows"]
    terms = _leg(credit_days=D(10))["rows"]
    draw = _leg(funding_draw=D(15000))["rows"]
    assert terms[1]["wc"] > base[1]["wc"]
    assert terms[0] == base[0]
    assert [r["other"] for r in terms] == [r["other"] for r in base]
    lost = D(0)
    for i, (normal, stress) in enumerate(zip(base, terms, strict=True)):
        lost += stress["wc"] - normal["wc"]
        if i >= 3:
            sales = (sum(r["metrics"]["Direct sales $m"] for r in base[i-3:i+1])
                     if i < 13 else normal["metrics"]["Direct sales $m"])
            assert abs(lost - sales*10/365) < D(".000001")
        if i == 12:
            assert round(lost, 2) == D("10148.63")
        assert stress["capex"] == normal["capex"]
    assert sum(r["other"] for r in draw) - sum(r["other"] for r in base) == 15000
    assert all(a["ebit"] == b["ebit"] for a, b in zip(draw, base, strict=True))


@pytest.mark.parametrize("kw", [{"delay": -2}, {"use": D("1.01")}, {"deferred_credit": D("1.1")},
                                {"credit_days": D(-1)}, {"credit_days": D(73)}])
def test_reject_unsupported_inputs(kw):
    with pytest.raises(ValueError):
        _leg(**kw)


@pytest.mark.parametrize("change", [0, 365, -365])
def test_supplier_credit_tracks_flat_growing_and_declining_sales(change, monkeypatch):
    from app.valuation_model.pilot.issuers import amzn_independent as amzn

    monkeypatch.setattr(amzn, "_HISTORY", [(3650,)]*4)
    rows = [dict(metrics={"Direct sales $m": D(sales)}, wc=D(0))
            for sales in (3650, 3650, 3650+change, 3650+change)]
    balance = _shorter_terms(rows, D(10))
    delta = D(change)*10/365
    assert [r["wc"] for r in rows] == [0, 400, delta, delta]
    assert balance == 400+2*delta


def test_sustained_terms_fund_only_the_growth_in_mature_supplier_credit():
    from app.valuation_model.pilot.portfolio_fundamental import operating

    base = operating(_leg())
    stress = operating(_leg(credit_days=D(10)))
    sales = base["rows"][-1]["metrics"]["Direct sales $m"]
    assert abs(base["next_fcff"]-stress["next_fcff"]-sales*10/365*D(".03")) < D(".000001")


def test_annual_working_capital_change_charges_sales_growth_once():
    q = _leg()["rows"]
    first = sum(x["metrics"]["Direct sales $m"] for x in q[5:9])-sum(
        x["metrics"]["Direct sales $m"] for x in q[1:5])
    total = sum(x["revenue"] for x in q[5:9])-sum(x["revenue"] for x in q[1:5])
    expected = ((52-72)*first+22*(total-first))/365
    assert abs(sum(x["wc"] for x in q[5:9])-expected) < D(".0001")


def test_conditional_liquidity_never_increases_opening_equity():
    from app.valuation_model.pilot.portfolio_fundamental import evaluate

    base = evaluate(_case("base"), "AMZN")
    extra = evaluate(_case("base", supplier_tranche=True), "AMZN")
    assert base["legs"][0]["funding_gap"] > 0
    assert extra["funded"] and extra["legs"][0]["terms"]["facility"] == 55000
    assert extra["values"]["today"]["price"] < base["values"]["today"]["price"]
    rows = extra["legs"][0]["rows"]
    lowest = min(rows, key=lambda row: row["closing"])
    assert "2027-03-31" <= lowest["end"] <= "2028-09-30"
    assert rows[12]["closing"] > 0
    assert evaluate(_case("base", volume_shift=D("-.2")), "AMZN")["funded"]
    assert not evaluate(_case("bear"), "AMZN")["funded"]
