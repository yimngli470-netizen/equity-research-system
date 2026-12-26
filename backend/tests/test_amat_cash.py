"""Independent annual sums and investment paths for the equipment cash bridge."""
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.valuation_model import amat_cash
from app.valuation_model.routes import cash_path

DAY = date(2026, 12, 24)
ANNUALS = [(34446, 10088, 8868, 6196, 719), (28368, 6998, 7958, 5698, 668),
           (27176, 7177, 8677, 7487, 577), (26517, 6856, 8700, 7594, 490),
           (25785, 6525, 5399, 4612, 413), (23063, 5888, 5442, 4774, 346)]
SBC = (719+668)/(34446+28368)


def history():
    rows = []
    for i in range(24):
        end = date(2026, 10, 25) - timedelta(weeks=i*13)
        rev, ni, op, fcf, sbc = (x*1e6/4 for x in ANNUALS[i//4])
        rows.append(SimpleNamespace(period_end_date=end, period=f"Q{4-i%4} FY{2026-i//4}",
                                    filed_date=end+timedelta(days=47), ticker="AMAT", source="edgar",
                                    revenue=rev, net_income=ni, operating_cash_flow=op,
                                    free_cash_flow=fcf, stock_based_comp=sbc))
    return rows


def paths():
    def case(sales):
        return {"quarters": [dict(revenue=x*1e9/4, net_income=x*1e9*.25/4) for x in sales for _ in range(4)]}
    return dict(base=case((40, 32, 43)), bear=case((30, 33, 32)), bull=case((49, 55, 64)))


def test_reinvestment_and_dilution_are_charged_once():
    forecast = paths()
    inputs = {k: dict(maturity_year=7) for k in forecast}
    out, plan = amat_cash.budget(history(), DAY, DAY, forecast, inputs, SBC)
    assert inputs["base"] == dict(maturity_year=7)
    assert plan["fy26_net_cash_use_usd_m"] == 2555
    assert plan["cycle_fcf_conversion"] == pytest.approx(sum(r[3] for r in ANNUALS)/sum(r[1] for r in ANNUALS))
    recent = (2672+2260)/(34446+28368)
    cycle = sum(r[2]-r[3] for r in ANNUALS)/sum(r[0] for r in ANNUALS)
    intensity = 5606/34446
    assert out["base"]["capex_margin"] == pytest.approx([recent, (recent+cycle)/2, cycle])
    assert plan["working_capital_use_usd"]["base"] == pytest.approx([5.554e9*intensity, 0., 3e9*intensity])
    assert plan["working_capital_use_usd"]["bear"] == [0., 0., 0.]
    assert plan["working_capital_use_usd"]["bull"][0] > plan["working_capital_use_usd"]["base"][0]
    cash = cash_path(forecast["base"]["quarters"], out["base"])
    assert "capex_margin" not in forecast["base"]["quarters"][0]
    total = sum(q["revenue"]*(q["operating_cash_margin"]-q["capex_margin"]) for q in cash[:4])
    assert total == pytest.approx(40e9*(.25+SBC+1398/89990-recent)-5.554e9*intensity)


def test_wrong_or_stale_evidence_stops_the_bridge():
    assert amat_cash.applies("AMAT", "equipment", "2026-10-25")
    assert not amat_cash.applies("AMAT", "equipment", "2027-01-25")
    assert not amat_cash.applies("LRCX", "equipment", "2026-10-25")
    rows = history()
    with pytest.raises(ValueError, match="six consecutive"):
        amat_cash.budget(rows[:23], DAY, DAY, {}, {}, SBC)
    with pytest.raises(ValueError, match="sequential"):
        amat_cash.budget(rows, date(2026, 12, 10), DAY, {}, {}, SBC)
    with pytest.raises(ValueError, match="SBC"):
        amat_cash.budget(rows, DAY, DAY, {}, {}, .015)
    rows[0].free_cash_flow += 1e6
    with pytest.raises(ValueError, match="free_cash_flow differs"):
        amat_cash.budget(rows, DAY, DAY, {}, {}, SBC)


def test_flat_conversion_sensitivity_reprices_the_same_income_path():
    from app.forecast.model import _add_months
    from app.valuation_model.economics import ValuationPolicy
    from app.valuation_model.scale import scale_inputs

    raw = paths()["base"]["quarters"]
    for n, q in enumerate(raw, 1):
        q.update(end_approx=str(_add_months(date(2026, 10, 25), 3*n)), shares=790e6, eps=q["net_income"]/790e6)
    scale = scale_inputs(raw, {}, "equipment", .25)
    tests = amat_cash.sensitivities({"cycle_fcf_conversion": .835}, raw, .696, .13,
                                    ValuationPolicy(7, .02, 1., "test"), DAY, _add_months(DAY, 12),
                                    790e6, 300., SBC, scale)
    assert len(tests) == 4
    assert tests[0]["base_price_at_horizon"] < tests[1]["base_price_at_horizon"]
    assert tests[2]["base_price_at_horizon"] > tests[3]["base_price_at_horizon"]
    assert all("operating_cash_margin" not in q for q in raw)
