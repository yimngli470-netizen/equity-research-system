"""Offline fixtures. Forecast evidence must not fill missing historical filings."""
from datetime import date, timedelta
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from app.reconciliation.audit import Audit
from app.reconciliation.valuation import annual_compensation_check
from app.valuation_model import alphabet_cash, compensation, investigation
from app.valuation_model.target import scenario_summary


DAY = date(2026, 12, 26)


@pytest.fixture()
def expense(monkeypatch, tmp_path):
    years = {str(y): dict(awards={k: dict(expense=x, fact=f"{k}-{y}") for k, x in
                                  zip(("restricted", "options", "performance"), (3, 4, 5))},
                          sales=400 * (y - 2023)) for y in (2024, 2025)}
    data = dict(ticker="ETN", through="2026-09-30", filed="2026-02-26", captured=str(DAY), annual=years,
                source="https://www.sec.gov/Archives/edgar/data/1551182/000155118226000007/etn-20251231.htm")
    raw = (json.dumps(data, sort_keys=True, indent=2) + "\n").encode()
    monkeypatch.setattr(compensation, "ROOT", tmp_path)
    monkeypatch.setattr(compensation, "ANNUAL_DIGESTS", {"ETN": sha256(raw).hexdigest()})
    (tmp_path / "ETN.annual.json").write_bytes(raw)
    rows = []
    for i in reversed(range(11)):
        y, q = 2024 + i // 4, 1 + i % 4
        end = date(y, 3*q, 31 if q in (1, 4) else 30)
        rows.append(SimpleNamespace(ticker="ETN", source="edgar", period=f"Q{q} FY{y}",
                    source_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0001551182.json",
                    period_end_date=end, filed_date=end + timedelta(days=34),
                    revenue=100 * (y - 2023), stock_based_comp=None))
    rows[3].filed_date = date(2026, 2, 26)
    return rows


def test_two_year_expense_is_sales_weighted_and_never_imputed(expense):
    proof = compensation.annual_basis("ETN", expense, DAY)
    assert compensation.evidence_marker("ETN") == proof["sha256"]
    assert proof["ratio"] == pytest.approx(24 / 1200)
    assert all(x.stock_based_comp is None for x in expense)
    assert compensation.annual_basis("AAA", expense, DAY) is None
    assert compensation.annual_basis("ETN", expense[:8], DAY) is None
    expense[0].stock_based_comp = 1
    assert compensation.annual_basis("ETN", expense, DAY) is None


def test_annual_expense_rejects_later_evidence_revisions_and_mismatches(expense, tmp_path):
    for at in (DAY - timedelta(days=1), date(2027, 3, 1)):
        with pytest.raises(ValueError):
            compensation.annual_basis("ETN", expense, at)
    for field, value in (("ticker", "AAA"), ("source_url", "another issuer"), ("revenue", 201),
                         ("period", "Q2 FY2026"), ("filed_date", date(2027, 1, 1))):
        previous = getattr(expense[5], field)
        setattr(expense[5], field, value)
        with pytest.raises(ValueError):
            compensation.annual_basis("ETN", expense, DAY)
        setattr(expense[5], field, previous)
    path = tmp_path / "ETN.annual.json"
    path.write_bytes(path.read_bytes().replace(b'"expense": 3', b'"expense": 2'))
    with pytest.raises(ValueError):
        compensation.annual_basis("ETN", expense, DAY)


def test_annual_assumption_checked_in_every_price_and_review_packet(expense):
    proof = compensation.annual_basis("ETN", expense, DAY)
    method = dict(financial_end="2026-09-30", valuation_date=str(DAY), compensation_evidence=proof,
                  share_funding=dict(stock_comp_ratio=.02))
    packet = dict(compensation_evidence=proof)
    cases = scenario_summary({k: dict(dcf=dict(stock_comp_ratio=.02), annual_compensation=True)
                              for k in ("bear", "base", "bull")})
    audit = Audit()
    annual_compensation_check(audit, method, cases, packet)
    assert not audit.findings
    cases["bear"]["annual_sbc_ratio"] = 0.
    annual_compensation_check(audit, method, cases, packet)
    assert audit.findings[0]["level"] == "block"
    with pytest.raises(ValueError):
        annual_compensation_check(audit, method, cases, {})
    proof["filing"]["annual"]["2025"]["sales"] += 1
    with pytest.raises(ValueError):
        annual_compensation_check(audit, method, cases, packet)


def test_capex_compares_only_matching_calendar_years_and_dated_units():
    guide = alphabet_cash.guidance()
    cases = {name: dict(primary=v, fy2027_capex=x) for name, v, x in
             (("bear", 80, 173000), ("base", 100, 191000), ("bull", 120, 212000))}
    market = dict(spot=99., period=alphabet_cash.PERIOD, source=alphabet_cash.SOURCE, quote_date=str(DAY),
                  units="USD millions and millions of shares, except per-share prices", cases=cases)
    packet = dict(cash_plan=dict(guidance=dict(capex_margin=guide)),
                  cases={k: dict(target=c["primary"]) for k, c in cases.items()})
    card = investigation._alphabet_capex(packet, market, 99., DAY, [], "Dated")
    assert "$191.00B" in card["finding"] and "bull only" in card["finding"]
    packet["cases"]["base"]["valuation_inputs"] = dict(fy2027_capex_usd=191000.)
    assert investigation._alphabet_capex(packet, market, 99., DAY, [], "Dated")["kind"] == "evidence"
    packet["cases"]["base"]["valuation_inputs"] = dict(fy2027_capex_usd=215e9)
    market["cases"]["base"]["fy2027_capex"] = 215000.
    assert investigation._alphabet_capex(packet, market, 99., DAY, [], "Dated") is None


def test_cash_settlement_share_equivalent_needs_a_reconciled_quote():
    gap = dict(scenario="bear", shortfall=30e6, shortfalls=[dict(end="2030-09-30", deficit=30e6)],
               final_explicit_year_cash=400e6, final_explicit_year_compensation=440e6)
    packet = dict(price=15., price_date=str(DAY), tail_funding_gap=gap)
    method = dict(share_funding=dict(reference_price=15.), price_date=str(DAY),
                  scenario_packet=packet, tail_funding_gap=gap)
    card = investigation._funding(method, [], DAY, "Dated")
    assert "2.00M shares" in card["finding"] and card["reference_only"]
    packet["price"] = 16.
    assert "2.00M shares" not in investigation._funding(method, [], DAY, "Dated")["finding"]
