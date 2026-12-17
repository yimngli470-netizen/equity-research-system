"""Filed retail calendars and exact cumulative cash-flow windows."""
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.ingestion import edgar
from app.reconciliation.audit import Audit, FinancialConflict
from app.reconciliation.forecast import anchors
from app.valuation_model.target import cash_conversion, _stock_comp_ratio
from app.valuation_model.stress import conversion_history


def records(fy=2026, weeks=(12, 12, 12, 16)):
    first = date(fy-1, 9, 1)
    start = first
    income, cash = [], []
    for i, n in enumerate(weeks):
        end = start + timedelta(weeks=n) - timedelta(days=1)
        fp = ("Q1", "Q2", "Q3", "FY")[i]
        r = dict(fy=fy, fp=fp, filed=str(end + timedelta(days=30)), end=str(end),
                 accn=f"{fy}-{i}", form="10-K" if fp == "FY" else "10-Q")
        income.append(dict(r, start=str(first if fp == "FY" else start), val=[100, 115, 125, 500][i]))
        cash.append(dict(r, start=str(first), val=[47, 63, 75, 90][i]))
        if i in (1, 2):
            # Same filing, a standalone expense inside the YTD disclosure.
            cash.append(dict(r, start=str(start), val=[None,16,12][i]))
        start = end + timedelta(days=1)
    return income, cash


def extract(monkeypatch, income, cash):
    facts = {name: {"units": {"USD": values}} for name, values in (
        ("Revenues", income), ("NetIncomeLoss", income), ("ShareBasedCompensation", cash),
        ("NetCashProvidedByUsedInOperatingActivities", cash),
        ("PaymentsToAcquirePropertyPlantAndEquipment", [dict(r, val=0) for r in cash]))}
    monkeypatch.setattr(edgar, "get_cik", lambda _: 1)
    monkeypatch.setattr(edgar, "fetch_companyfacts", lambda _: {"facts": {"us-gaap": facts}})
    rows = edgar.extract_quarters("TEST")
    for row in rows:
        row.period = row.label
    return rows


@pytest.mark.parametrize("weeks", [(12,12,12,16), (12,12,12,17), (13,13,13,13)])
def test_annual_residual_and_ytd_use_actual_periods(monkeypatch, weeks):
    rows = extract(monkeypatch, *records(weeks=weeks))
    assert [r.revenue for r in rows] == [160,125,115,100]
    assert [r.stock_based_comp for r in rows] == [15,12,16,47]
    assert [r.free_cash_flow for r in rows] == [15,12,16,47]
    assert _stock_comp_ratio(rows) == cash_conversion(rows)[0] == .18
    assert conversion_history(rows)[0]["conversion"] == .18
    audit = Audit()
    anchors(audit, [dict(end=str(r.period_end_date), period=r.label, revenue=r.revenue)
                    for r in reversed(rows)], [], date(2026,12,17))
    audit.require_consistent()


def test_bad_or_missing_ytd_never_uses_standalone_or_mixed_values(monkeypatch):
    income, cash = records()
    rows = extract(monkeypatch, income, [r for r in cash if r["fp"] != "Q2" or r["val"] == 16])
    assert [r.stock_based_comp for r in rows] == [15,None,None,47]
    cash[2]["val"] += 10  # conflicting standalone line from this filing
    rows = extract(monkeypatch, income, cash)
    assert rows[2].stock_based_comp is None
    assert rows[3].stock_based_comp == 47


def test_non_retail_gap_is_not_an_annual_residual(monkeypatch):
    assert all(r.fp != "Q4" for r in extract(monkeypatch, *records(weeks=(13,12,12,16))))


@pytest.mark.parametrize("gap,period,allowed", [(112,"Q4 FY2026",True), (119,"Q4 FY2026",True),
    (112,"Q4 FY2025",False), (112,"Q1 FY2027",False), (113,"Q4 FY2026",False),
    (168,"Q4 FY2026",False), (112,None,False)])
def test_rolling_retail_window_still_rejects_missing_and_unproven_quarters(gap,period,allowed):
    ends = [date(2026,2,15)+timedelta(days=k) for k in (0,84,84+gap,168+gap)]
    rows = [SimpleNamespace(period_end_date=end, period=p, net_income=5, free_cash_flow=2)
            for end,p in zip(ends, ["Q2 FY2026","Q3 FY2026",period,"Q1 FY2027"])]
    audit = Audit()
    anchors(audit, [dict(end=str(r.period_end_date),period=r.period,revenue=1) for r in rows],
            [], ends[-1])
    if allowed:
        audit.require_consistent()
    else:
        with pytest.raises(FinancialConflict):
            audit.require_consistent()
    assert (cash_conversion(rows[::-1])[0] == .4) is allowed
