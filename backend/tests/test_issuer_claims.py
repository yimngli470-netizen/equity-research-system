from copy import deepcopy
from datetime import date
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from app.valuation_model import issuer_claims as claims


TODAY = date(2026, 12, 26)


@pytest.fixture
def inputs(monkeypatch, tmp_path):
    # Synthetic equity roll-forward in thousands. The acquisition dwarfs the employee issuance.
    data = dict(ticker="CEG", through="2026-09-30", captured=str(TODAY), source="quarterly", annual_source="annual",
                opening=100, fy2025=dict(employee=12, buybacks=4, closing=108),
                ytd2025=[dict(employee=3, buybacks=1, closing=balance) for balance in (102, 104, 106)],
                ytd2026=[dict(employee=4, buybacks=2, calpine=20, closing=130),
                         dict(employee=2, buybacks=5, calpine=0, closing=127),
                         dict(employee=1, buybacks=4, calpine=1, closing=125)],
                sales_usd=[1e6, 2e6, 3e6, 4e6], filed=["2026-02-24", "2026-05-11", "2026-08-06", "2026-11-09"])
    raw = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode()
    monkeypatch.setattr(claims, "ROOT", tmp_path)
    monkeypatch.setattr(claims, "DIGEST", sha256(raw).hexdigest())
    (tmp_path / "CEG.issuance.json").write_bytes(raw)
    rows = [SimpleNamespace(ticker="CEG", period=period, period_end_date=date.fromisoformat(day),
                            source="edgar", source_url=claims.FACTS, revenue=data["sales_usd"][i],
                            filed_date=date.fromisoformat(data["filed"][i]), stock_based_comp=None)
            for i, (period, day) in enumerate(zip(("Q4 FY2025", "Q1 FY2026", "Q2 FY2026", "Q3 FY2026"),
                                                  ("2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")))]
    return rows[::-1] + [SimpleNamespace(stock_based_comp=None) for _ in range(4)], SimpleNamespace(
        close=20., date=date(2026, 12, 24))


def test_acquisition_cash_awards_and_buybacks_are_not_employee_issuance(inputs):
    rows, px = inputs
    result = claims.ceg_issuance("CEG", rows, px, TODAY)
    assert result["shares"] == 10_000
    assert result["ratio"] == .02
    px.close *= 2
    repriced = claims.ceg_issuance("CEG", rows, px, TODAY)
    assert repriced["ratio"] * repriced["sales"] / px.close == result["shares"]
    assert all(r.stock_based_comp is None for r in rows)
    assert claims.ceg_issuance("XYZ", rows, px, TODAY) is None
    rows[2].stock_based_comp = 0.
    assert claims.ceg_issuance("CEG", rows, px, TODAY) is None


def test_issuance_evidence_is_dated_and_reconciled(inputs):
    rows, px = inputs
    data = claims.ceg_issuance("CEG", rows, px, TODAY)["filing"]
    data["ytd2026"][2]["calpine"] += 1
    with pytest.raises(ValueError):
        claims._issuance(data)
    for day in [date(2026, 12, 25), date(2027, 3, 1)]:
        with pytest.raises(ValueError):
            claims.ceg_issuance("CEG", rows, SimpleNamespace(close=20., date=day), day)
    for field, value in [("revenue", 1.), ("ticker", "XYZ"), ("period_end_date", TODAY),
                         ("source_url", "another"), ("filed_date", TODAY)]:
        changed = deepcopy(rows)
        setattr(changed[0], field, value)
        with pytest.raises(ValueError):
            claims.ceg_issuance("CEG", changed, px, TODAY)
    px.close = float("nan")
    with pytest.raises(ValueError):
        claims.ceg_issuance("CEG", rows, px, TODAY)


def test_reconcile_employee_cost_during_review_and_in_every_case(inputs):
    rows, px = inputs
    proof = claims.ceg_issuance("CEG", rows, px, TODAY)
    method = dict(compensation_evidence=proof, financial_end=proof["end"], price_date=str(px.date),
                  valuation_date=str(TODAY), share_funding=dict(reference_price=px.close, stock_comp_ratio=.02))
    packet = dict(price=px.close, price_date=str(px.date), compensation_evidence=deepcopy(proof))
    cases = {k: dict(annual_sbc_ratio=.02) for k in ("bear", "base", "bull")}
    assert not claims.check_issuance({}, cases, {})
    assert claims.check_issuance(method, cases, packet)
    with pytest.raises(ValueError):
        claims.check_issuance(method, cases, dict(packet, price=21))
    with pytest.raises(ValueError):
        claims.check_issuance(method, dict(cases, bull=dict(annual_sbc_ratio=0)), packet)
    proof["filing"]["opening"] += 1
    with pytest.raises(ValueError):
        claims.check_issuance(method, cases, packet)
