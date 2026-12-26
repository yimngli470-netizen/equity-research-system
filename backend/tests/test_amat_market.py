from copy import deepcopy
from datetime import date, timedelta
from statistics import median
from types import SimpleNamespace

import pytest

from app.forecast.model import _add_months
from app.reconciliation.amat_market import prices
from app.reconciliation.audit import Audit
from app.valuation_model import amat_cash, amat_market

DAY = date(2026, 12, 24)
END = date(2026, 10, 25)


def setup_case():
    rows, quotes, paths, scenarios = [], [], {}, {}
    for i in range(24):
        end = END - timedelta(weeks=13*i)
        filed = end + timedelta(days=47)
        rows.append(SimpleNamespace(period_end_date=end, filed_date=filed,
                    ticker="AMAT", source="edgar", revenue=100e6, operating_income=30e6,
                    gross_profit=50e6, net_income=25e6, shares_outstanding=10e6,
                    cash_and_equivalents=30e6, total_debt=40e6, operating_cash_flow=15e6,
                    free_cash_flow=10e6, total_equity=50e6))
        quotes.append((filed+timedelta(days=1), 125.+i))
    quotes.append((DAY, 150.))
    for key in ("bear", "base", "bull"):
        qs = [dict(end_approx=str(_add_months(END, 3*i)), revenue=120e6, operating_income=40e6,
                   net_income=30e6, shares=11e6) for i in range(1, 13)]
        paths[key] = dict(quarters=qs)
        scenarios[key] = dict(funded_quarters=deepcopy(qs), dcf=dict(target_shares=11e6))
    f = SimpleNamespace(as_of=DAY, ticker="AMAT", content_sha256="sample", projections=paths)
    return rows, quotes, f, scenarios


def test_alignment_basis_and_independence_of_market_inputs():
    rows, quotes, f, scenarios = setup_case()
    m = amat_market.calculate(rows, quotes, f, scenarios, 150., DAY, DAY, END)
    ps = median((125+i)*10/400 for i in range(20))
    ev = median(((125+i)*10+10)/120 for i in range(20))
    assert m["sales"]["base"] == pytest.approx(ps)
    assert m["earnings"]["base"] == pytest.approx(ev)
    assert m["cases"]["base"]["primary"] == round(ps*480/11, 2)
    assert m["cases"]["base"]["check"] == round((ev*160-10)/11, 2)
    quotes[-1] = (DAY, 350.)
    quotes.append((DAY+timedelta(days=1), 500.))
    changed = amat_market.calculate(rows, quotes, f, scenarios, 350., DAY, DAY, END)
    assert changed["cases"] == m["cases"]


def test_requires_complete_dated_history_and_consistent_earnings():
    rows, quotes, f, scenarios = setup_case()
    with pytest.raises(ValueError, match="consecutive"):
        amat_market.calculate(rows, quotes[1:], f, scenarios, 150., DAY, DAY, END)
    with pytest.raises(ValueError, match="consecutive"):
        amat_market.calculate(rows, quotes, f, scenarios, 180., DAY, DAY, END)
    scenarios["base"]["dcf"]["target_shares"] = 10e6
    with pytest.raises(ValueError, match="funded path"):
        amat_market.calculate(rows, quotes, f, scenarios, 150., DAY, DAY, END)
    scenarios["base"]["dcf"]["target_shares"] = 11e6
    scenarios["base"]["funded_quarters"][0]["operating_income"] *= 1.1
    with pytest.raises(ValueError, match="original dated"):
        amat_market.calculate(rows, quotes, f, scenarios, 150., DAY, DAY, END)


def test_independent_ledger_replay_detects_unexplained_price_changes():
    rows, quotes, f, scenarios = setup_case()
    market = amat_market.calculate(rows, quotes, f, scenarios, 150., DAY, DAY, END)
    method = dict(price_date=str(DAY), financial_end=str(END), explicit_reinvestment=True,
                  equipment_cash={"policy": amat_cash.POLICY}, selected=amat_market.PRIMARY,
                  assignment=dict(price_model=amat_market.MODEL, primary=amat_market.PRIMARY, check=amat_market.CHECK))
    amat_market.apply_prices(method, scenarios, market)
    cases = {k: dict(w_dcf=0, multiple=v["multiple_value"], multiple_ps=v["multiple_ps"],
                     check_price=v["check_price"]) for k, v in scenarios.items()}
    value = dict(method=method, price_at=150., horizon_months=12)
    audit = Audit()
    prices(audit, value, cases, deepcopy(method))
    assert not audit.findings and audit.measures["market_cases"] == 3
    market["history"][9]["price"] *= 2
    prices(audit, value, cases, deepcopy(method))
    assert any(f["code"] == "market_multiple" and f["level"] == "block" for f in audit.findings)
