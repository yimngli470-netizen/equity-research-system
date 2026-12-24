"""Public Micron inputs only. The historical valuation system is not required."""
from datetime import date
from decimal import Decimal as D, localcontext

import pytest

from app.valuation_model.pilot.issuers import mu_independent as mu


def _cash(row):
    return row["ebit"]-row["tax"]+row["da"]-row["capex"]-row["wc"]-row["other"]


def test_filed_anchors_guidance_and_existing_claims():
    model = mu.build()
    assert model["ticker"] == "MU" and len(model["cases"]) == 3
    for case in model["cases"].values():
        leg, = case["legs"]
        assert leg["anchor"] == "2026-12-03"
        assert leg["cash"] == 119133-19120-26690-21140-11000
        assert leg["debt"] == 356+4388
        assert leg["shares"] == 1135-25+12
        assert leg["annual_service"] == 4744*D(".045")*D(".82")+1122*D(".60")
        rows = leg["rows"]
        q2 = rows[0]
        assert 66500 <= q2["revenue"] <= 69500
        assert abs(q2["metrics"]["Gross margin %"] - 87) < D(".5")
        assert abs(q2["ebit"]+2640-q2["revenue"]*q2["metrics"]["Gross margin %"]/100) < D("1e-18")
        assert 13210-1446-31+q2["capex"] == 24000
        assert rows[1]["capex"]+rows[2]["capex"] > 24000


def test_quarterly_product_indices_and_nonduplicated_hbm():
    cases = mu.build()["cases"]
    for case in cases.values():
        leg, = case["legs"]
        rows = leg["rows"]
        n = leg["quarter_count"]
        assert n == 20 and len(rows) == n+5
        prior = date.fromisoformat(leg["anchor"])
        for row in rows[:n]:
            end = date.fromisoformat(row["end"])
            assert (end-prior).days == 91
            prior = end
            x = row["metrics"]
            sales = x["Other sales $m"]
            for product, dollars in (("Commodity DRAM", 46497-6000), ("HBM", 6000), ("NAND", 16595)):
                p = x[product+" ASP index"]/100
                b = x[product+" bits index"]/100
                assert abs(x[product+" sales $m"]-dollars*p*b) < D("1e-18")
                sales += x[product+" sales $m"]
            assert abs(sales-row["revenue"]) < D("1e-18")
            assert x["Maintenance $m"]+x["Expansion $m"] == x["Gross capex $m"]
            assert x["Gross capex $m"]-x["Grant receipts $m"] == row["capex"]
            assert row["tax"] >= 0
        assert abs(rows[-1]["ebit"]/rows[-1]["revenue"]-leg["margin"]) < D("1e-18")
        assert leg["margin"] < D(".40") and leg["growth"] < min(leg["roic"], leg["rate"])
        year = rows[-1]
        funded = year["ebit"]*(1-leg["tax"])*(1-leg["growth"]/leg["roic"])
        assert abs(funded-_cash(year)) < D("1e-18")
    assert any(r["ebit"] < 0 and r["tax"] == 0 for r in cases["bear"]["legs"][0]["rows"])
    base = cases["base"]["legs"][0]["rows"]
    assert sum(map(_cash, base[:4])) > sum(map(_cash, base[16:20])) > 0


def test_same_sales_lower_unit_cost_improves_cash_and_volume_price_effects():
    base = mu._make_rows(mu.PATHS["base"])
    cheap = mu._make_rows(mu.PATHS["base"], cheaper=D(".005"))
    early = mu._make_rows(mu.PATHS["base"], early=True)
    hbm = mu._make_rows(mu.PATHS["base"], longer=True)
    assert [q["revenue"] for q in cheap] == [q["revenue"] for q in base]
    assert sum(map(_cash, cheap)) > sum(map(_cash, base))
    assert early[0] == base[0] and early[2]["revenue"] < base[2]["revenue"]
    assert hbm[:4] == base[:4]
    assert hbm[5]["revenue"] > base[5]["revenue"]
    assert hbm[5]["metrics"]["Commodity DRAM sales $m"] == base[5]["metrics"]["Commodity DRAM sales $m"]
    with pytest.raises(ValueError, match="mix"):
        mu._make_rows(mu.PATHS["base"], hbm_sales=mu.DRAM)


def test_capacity_lag_grant_delay_and_inventory():
    p = mu.PATHS["base"]
    rows = mu._make_rows(p)
    smaller = mu._make_rows(p, expansion=D(".8"))
    delayed = mu._make_rows(p, delay=4)
    extra = mu._make_rows(p, stock_days=20)
    assert sum(q["metrics"]["Commissioned $m"] for q in rows[:4]) == 13646+8380
    assert [q["revenue"] for q in smaller[:4]] == [q["revenue"] for q in rows[:4]]
    assert smaller[0]["capex"] < rows[0]["capex"]
    assert smaller[4]["revenue"] < rows[4]["revenue"]
    assert rows[4]["metrics"]["Commissioned $m"] == rows[0]["capex"]-rows[0]["da"]
    assert delayed[0]["capex"]-rows[0]["capex"] == 1500
    assert [q["revenue"] for q in delayed] == [q["revenue"] for q in rows]
    assert sum(q["capex"] for q in delayed) == sum(q["capex"] for q in rows)
    assert _cash(extra[0]) < _cash(rows[0])
    assert extra[0]["revenue"] == rows[0]["revenue"]
    mu._extend(rows, p)
    mu._extend(delayed, p)
    assert rows[20:] == delayed[20:]
    discount = D("1.03")
    assert sum(_cash(q)/discount**i for i, q in enumerate(delayed)) < sum(
        _cash(q)/discount**i for i, q in enumerate(rows))


def test_repeatable_under_review_edits_and_different_decimal_precision():
    model = mu.build()
    original = model["cases"]["base"]
    with localcontext() as ctx:
        ctx.prec = 9
        assert mu.build()["cases"]["base"] == original
    model["sources"].clear()
    original["legs"][0]["rows"][1]["revenue"] = 0
    again = mu.build()
    assert again["sources"] and again["cases"]["base"]["legs"][0]["rows"][1]["revenue"] > 0
