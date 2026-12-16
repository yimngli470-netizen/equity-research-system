"""Regressions for filed earnings/cash flows and per-share valuation denominators."""

from datetime import date

import pytest

from app.ingestion import edgar


def record(value, start="2026-04-01", end="2026-06-30", fp="Q2", accn="filing-1", fy=2026):
    return {"start": start, "end": end, "val": value, "fp": fp, "fy": fy,
            "accn": accn, "filed": "2026-07-29", "form": "10-Q"}


def facts(**tags):
    return {"us-gaap": {tag: {"units": {unit: rows}} for tag, (unit, rows) in tags.items()}}


def extract(monkeypatch, data):
    monkeypatch.setattr(edgar, "get_cik", lambda ticker: 1)
    monkeypatch.setattr(edgar, "fetch_companyfacts", lambda cik: {"facts": data})
    return edgar.extract_quarters("TEST")


def test_profitloss_requires_matching_eps_denominator_and_preserves_parent():
    data = facts(
        ProfitLoss=("USD", [record(13_088e6)]),
        EarningsPerShareDiluted=("USD/shares", [record(2.68)]),
        WeightedAverageNumberOfDilutedSharesOutstanding=("shares", [record(4_887e6)]),
    )
    rows = edgar._reconciled_net_income_records(data)
    assert rows[0]["val"] == 13_088e6
    assert "EPS" in rows[0]["_basis"]
    # The same consolidated profit need not all belong to the parent.
    data["us-gaap"]["NetIncomeLoss"] = {"units": {"USD": [record(12_000e6)]}}
    assert [r["val"] for r in edgar._reconciled_net_income_records(data)] == [12_000e6]


@pytest.mark.parametrize("eps,shares,eps_start,shares_accn", [
    (2.50, 4_887e6, "2026-04-01", "filing-1"),  # minority/preferred gap
    (2.68, 4_887e6, "2026-01-01", "filing-1"),  # annual/quarter mismatch
    (2.68, 4_887e6, "2026-04-01", "different-filing"),  # split/restatement mixing
    (2.68, 0, "2026-04-01", "filing-1"),
])
def test_profitloss_is_not_unconditionally_parent_income(eps, shares, eps_start, shares_accn):
    data = facts(
        ProfitLoss=("USD", [record(13_088e6)]),
        EarningsPerShareDiluted=("USD/shares", [record(eps, start=eps_start)]),
        WeightedAverageNumberOfDilutedSharesOutstanding=("shares", [record(shares, accn=shares_accn)]),
    )
    assert edgar._reconciled_net_income_records(data) == []


def test_explicit_same_context_minority_deduction_is_valid_without_eps():
    data = facts(ProfitLoss=("USD", [record(609e6)]),
                 NetIncomeLossAttributableToNoncontrollingInterest=("USD", [record(50e6)]))
    assert edgar._reconciled_net_income_records(data)[0]["val"] == 559e6
    data["us-gaap"].pop("NetIncomeLossAttributableToNoncontrollingInterest")
    assert edgar._reconciled_net_income_records(data) == []


@pytest.mark.parametrize("value,expected", [(100, 100), (99, None)])
def test_proxy_without_fiscal_labels_cannot_mask_annual_profit_or_silently_conflict(value, expected):
    year = dict(start="2025-01-01", end="2025-12-31", fy=2025, fp="FY")
    proxy = dict(record(value, **year), fy=None, fp=None, accn="other", form="DEF 14A")
    data = facts(NetIncomeLoss=("USD", [proxy]),
                 ProfitLoss=("USD", [dict(record(98, **year), form="10-K")]),
                 NetIncomeLossAttributableToNoncontrollingInterest=("USD", [record(-2, **year)]))
    annual = edgar._annual_map(edgar._reconciled_net_income_records(data))
    assert annual.get(2025, {}).get("val") == expected


def test_q4_requires_three_contiguous_quarters_within_the_same_year():
    rows = [record(100, "2025-01-01", "2025-12-31", "FY", fy=2025),
            record(1, "2025-01-01", "2025-03-31", "Q1", fy=2025),
            record(2, "2024-04-01", "2024-06-30", "Q2", fy=2025),
            record(3, "2025-07-01", "2025-09-30", "Q3", fy=2025)]
    assert (2025, "Q4") not in edgar._quarterly_from_records([dict(r, _rank=0) for r in rows])


@pytest.mark.parametrize("fourth,accession,accepted", [
    (968, "year", True), (969, "year", False), (968, "other", False), (None, "year", False),
])
def test_annual_start_on_prior_balance_date_needs_explicit_matching_q4(fourth, accession, accepted):
    rows = [record(2700, "2009-12-31", "2010-12-31", "FY", "year", fy=2010),
            record(233, "2010-01-01", "2010-03-31", "Q1", fy=2010),
            record(707, "2010-04-01", "2010-06-30", "Q2", fy=2010),
            record(792, "2010-07-01", "2010-09-30", "Q3", fy=2010)]
    if fourth is not None:
        rows.append(record(fourth, "2010-10-01", "2010-12-31", "FY", accession, fy=2010))
    q = edgar._quarterly_from_records([dict(r, _rank=0) for r in rows])
    assert ((2010, "Q4") in q) == accepted
    if accepted:
        assert q[2010, "Q4"]["val"] == 968 and not q[2010, "Q4"].get("_derived")


@pytest.mark.parametrize("confirmation,expected", [(3963, 1291), (3964, None)])
def test_balance_date_start_needs_identical_annual_confirmation_without_q4(confirmation, expected):
    rows = [record(3963, "2009-12-31", "2010-12-31", "FY", "year", fy=2010),
            record(508, "2010-01-01", "2010-03-31", "Q1", fy=2010),
            record(977, "2010-04-01", "2010-06-30", "Q2", fy=2010),
            record(1187, "2010-07-01", "2010-09-30", "Q3", fy=2010),
            dict(record(confirmation, "2010-01-01", "2010-12-31", "FY", "later", fy=2011), form="10-K")]
    q = edgar._quarterly_from_records([dict(r, _rank=0) for r in rows])
    assert q.get((2010,"Q4"), {}).get("val") == expected


def test_q4_earnings_from_reconciled_annual_total_not_eps_subtraction(monkeypatch):
    spans = [("2025-01-01", "2025-03-31", "Q1", 110, 11),
             ("2025-04-01", "2025-06-30", "Q2", 240, 12),
             ("2025-07-01", "2025-09-30", "Q3", 390, 13),
             ("2025-01-01", "2025-12-31", "FY", 1300, 13)]
    profits, eps, shares = [], [], []
    for start, end, fp, income, count in spans:
        kw = dict(start=start, end=end, fp=fp, fy=2025)
        profits.append(record(income, **kw))
        eps.append(record(round(income / count, 2), **kw))
        shares.append(record(count, **kw))
    data = facts(ProfitLoss=("USD", profits), EarningsPerShareDiluted=("USD/shares", eps),
                 WeightedAverageNumberOfDilutedSharesOutstanding=("shares", shares))
    quarters = extract(monkeypatch, data)
    q4 = next(q for q in quarters if q.fp == "Q4")
    assert q4.net_income == 560
    assert q4.eps is None
    # Annual diluted means cannot recover Q4: period-specific dilution tests differ.
    assert q4.shares_outstanding is None


def test_corning_cash_capex_tag_and_diluted_not_treasury_issued_shares(monkeypatch):
    q1 = dict(start="2026-01-01", end="2026-03-31", fp="Q1")
    ytd = dict(start="2026-01-01", end="2026-06-30", fp="Q2")
    data = facts(
        NetIncomeLoss=("USD", [record(371e6, **q1), record(559e6)]),
        NetCashProvidedByUsedInOperatingActivities=("USD", [record(362e6, **q1), record(2079e6, **ytd)]),
        PaymentsForCapitalImprovements=("USD", [record(332e6, **q1), record(754e6, **ytd)]),
        WeightedAverageNumberOfDilutedSharesOutstanding=("shares", [record(871e6, **q1), record(875e6)]),
        CommonStockSharesOutstanding=("shares", [{"end": "2026-06-30", "val": 861e6, "filed": "2026-07-29"}]),
        CommonStockSharesIssued=("shares", [{"end": "2026-06-30", "val": 1900e6, "filed": "2026-07-29"}]),
    )
    q2 = next(q for q in extract(monkeypatch, data) if q.period_end_date == date(2026, 6, 30))
    assert q2.free_cash_flow == 1295e6
    assert q2.shares_outstanding == 875e6
    # An issuance at period end is a real current claim even if the quarter mean is lower.
    data["us-gaap"]["CommonStockSharesOutstanding"]["units"]["shares"][0]["val"] = 900e6
    q2 = next(q for q in extract(monkeypatch, data) if q.fp == "Q2")
    assert q2.shares_outstanding == 900e6
    data["us-gaap"]["CommonStockSharesOutstanding"]["units"]["shares"][0]["val"] = 861e6
    data["us-gaap"].pop("WeightedAverageNumberOfDilutedSharesOutstanding")
    q2 = next(q for q in extract(monkeypatch, data) if q.fp == "Q2")
    assert q2.shares_outstanding == 861e6
    data["us-gaap"].pop("CommonStockSharesOutstanding")
    q2 = next(q for q in extract(monkeypatch, data) if q.fp == "Q2")
    assert q2.shares_outstanding is None


def test_consolidated_sales_take_priority_over_customer_contract_subset(monkeypatch):
    data = facts(Revenues=("USD", [record(7504)]),
                 RevenueFromContractWithCustomerExcludingAssessedTax=("USD", [record(5843)]))
    assert extract(monkeypatch, data)[0].revenue == 7504


def test_lender_net_revenue_excludes_fee_only_and_industrial_ratios(monkeypatch):
    q = record(1385099, start="2026-01-01", end="2026-03-31", fp="Q1")
    data = facts(
        RevenuesNetOfInterestExpense=("USD", [q]),
        RevenueFromContractWithCustomerExcludingAssessedTax=("USD", [dict(q, val=163396)]),
        CostOfRevenue=("USD", [dict(q, val=209740)]),
        NetCashProvidedByUsedInOperatingActivities=("USD", [dict(q, val=-3000)]),
        PaymentsToAcquirePropertyPlantAndEquipment=("USD", [dict(q, val=100)]),
    )
    row = extract(monkeypatch, data)[0]
    assert row.revenue == 1385099 and row.gross_profit is None
    assert row.operating_cash_flow == -3000 and row.free_cash_flow is None


def test_lender_missing_quarter_cannot_be_filled_with_contract_fees(monkeypatch):
    annual = record(6000, start="2026-01-01", end="2026-12-31", fp="FY")
    data = facts(RevenuesNetOfInterestExpense=("USD", [annual]),
                 RevenueFromContractWithCustomerExcludingAssessedTax=("USD", [record(90)]),
                 NetIncomeLoss=("USD", [record(42)]))
    assert extract(monkeypatch, data)[0].revenue is None
