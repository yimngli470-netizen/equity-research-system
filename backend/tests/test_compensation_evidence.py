from datetime import date, timedelta
import json
from types import SimpleNamespace

import pytest

from app.valuation_model import compensation as comp
from app.valuation_model.target import _stock_comp_ratio


def sample():
    source = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000000123.json"
    evidence = dict(ticker="ABC", captured="2026-08-01", source=source)
    evidence[comp.TOTAL] = []
    evidence[comp.EXPENSE] = []
    rows = []
    for year in range(2024, 2027):
        start = date(year, 1, 1)
        prior = start
        for i, (m, d) in enumerate([(3,31), (6,30), (9,30), (12,31)], 1):
            if year == 2026 and i > 2:
                break
            end = date(year, m, d)
            filed = end + timedelta(days=24)
            rows.append(SimpleNamespace(ticker="ABC", period=f"Q{i} FY{year}", period_end_date=end,
                        filed_date=filed, revenue=1000, stock_based_comp=None, source="edgar", source_url=source))
            fact = dict(start=str(start), end=str(end), filed=str(filed), form="10-K" if i==4 else "10-Q",
                        accn=f"{year}-{i}", val=i*10)
            evidence[comp.EXPENSE].append(fact)
            if i == 4:
                evidence[comp.TOTAL].append(dict(fact))
            elif i > 1:
                evidence[comp.EXPENSE].append(dict(fact, start=str(prior), val=10))
            prior = end + timedelta(days=1)
    return list(reversed(rows))[:8], evidence


TODAY = date(2026,8,2)


def test_only_dated_reconciled_quarters_can_supplement_dilution(tmp_path,monkeypatch):
    rows, evidence = sample()
    monkeypatch.setattr(comp, "ROOT", tmp_path)
    assert comp.supplement("ABC", rows, TODAY) == (rows, None)
    (tmp_path / "ABC.compensation.json").write_text(json.dumps(evidence))
    copy, proof = comp.supplement("ABC", rows, TODAY)
    assert _stock_comp_ratio(copy) == .01
    assert len(proof["quarters"]) == 8 and proof["sha256"]
    assert all(r.stock_based_comp is None for r in rows)
    rows[1].stock_based_comp = 5.
    assert comp.supplement("ABC", rows, TODAY) == (rows, None)


@pytest.mark.parametrize("problem", ["annual", "quarter", "future", "source", "revised", "gap", "accession", "stale"])
def test_mismatches_fail_closed(problem):
    rows, evidence = sample()
    if problem == "annual":
        evidence[comp.TOTAL][0]["val"] -= 1
    if problem == "quarter":
        evidence[comp.EXPENSE][-1]["val"] -= 1
    if problem == "future":
        evidence["captured"] = "2026-08-03"
    if problem == "stale":
        rows[0].period_end_date += timedelta(days=90)
    if problem == "source":
        rows[2].source_url = "other"
    if problem == "revised":
        evidence[comp.EXPENSE].append(dict(evidence[comp.EXPENSE][-2], val=25, filed="2026-07-30"))
    if problem == "gap":
        evidence[comp.EXPENSE].pop(-2)
    if problem == "accession":
        evidence[comp.TOTAL][-1]["accn"] = "other"
    with pytest.raises(ValueError):
        comp.reconcile(rows, evidence, TODAY)
