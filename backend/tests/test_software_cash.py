"""Guard the issuer-specific bridges from dated filings into forward cash estimates."""
from datetime import date
from types import SimpleNamespace

import pytest

from app.valuation_model import software_cash as cash
from app.valuation_model.cash_budget import allocate
from app.valuation_model.software_market import CASES, MODELS


DAY = date(2026, 12, 18)
AT = date(2026, 12, 21)


def test_software_forecast_contract_and_cash_evidence(monkeypatch):
    from app.forecast.assumptions import system_prompt
    from app.valuation_model import routes

    profiles = {"NOW": "subscription", "MSFT": "reinvestment", "OTHER": "subscription"}
    monkeypatch.setattr(routes, "route_for", lambda t: dict(
        profile=profiles[t], primary="DCF", check="PE", driver="Assess retention."))
    for ticker in profiles:
        prompt = system_prompt(ticker)
        guide = routes.forecast_directions(ticker, routes.route_for(ticker), cash.PERIOD, AT)
        if ticker == "OTHER":
            assert "OPTIONAL context" in prompt and "cash arrays" not in guide
            continue
        assert "OPTIONAL" not in prompt
        assert "REQUIRED consolidated GAAP" in prompt and '"capex_margin": [3 annual' in prompt
        assert "All three cases require" in guide and "both three-year cash arrays" in guide
        if ticker == "NOW":
            assert "Both arrays are required" in guide and "Omit both" not in guide
            assert "eight reported cash-flow quarters" in guide and "34%" in guide
        else:
            assert "finance leases" in guide


def filing():
    return SimpleNamespace(period_end_date=date(2026, 9, 30), filed_date=date(2026, 10, 28),
                           source="edgar", cash_and_equivalents=20281e6)


def history(q):
    rows = [dict(revenue=r*1e6, operating_cash_margin=c*1e6, capex_margin=k*1e6,
                 end=cash.PERIOD) for r,c,k in [(4106, 700, 100), (3987, 900, 100), (3770, 1496, 146)]]
    return dict(history=rows+[{} for _ in range(5)], next_quarter=q, weights={}, guidance={}, basis="")


def test_now_guided_quarter_respects_forward_budget_and_excludes_addbacks():
    budget = history(4)
    cash.prepare("NOW", budget, filing(), DAY, AT)
    rows = [dict(revenue=4.4e9, end_approx="2026-12-31") for _ in range(12)]
    terms = dict(operating_cash_margin=[.36]*3, capex_margin=[.04]*3)
    base = allocate(rows, terms, budget, name="base")
    first = base[0]
    sales = 11863e6 + first["revenue"]
    ocf = first["revenue"]*first["operating_cash_margin"] + 3096e6
    capex = first["revenue"]*first["capex_margin"] + 346e6
    assert (ocf-capex)/sales == pytest.approx(.34)
    for key in terms:
        assert sum(x["revenue"]*x[key] for x in base[:4]) == pytest.approx(4*4.4e9*terms[key][0])
        assert allocate(rows, terms, budget, name="bear")[0][key] == pytest.approx(terms[key][0])
        assert key not in rows[0]
    with pytest.raises(ValueError, match="does not cover"):
        allocate(rows, dict(terms, operating_cash_margin=[.08]*3), budget, name="base")
    budget["history"][1]["capex_margin"] += 5e6
    with pytest.raises(ValueError, match="YTD"):
        cash.prepare("NOW", budget, filing(), DAY, AT)


@pytest.mark.parametrize("ticker,q", [("NOW",4), ("MSFT",2)])
def test_software_inputs_expire_or_change(ticker, q):
    row = filing()
    assert cash.guidance(ticker, row.period_end_date, AT)
    cash.prepare(ticker, history(q), row, DAY, AT)
    for at in (date(2026, 10, 27), date(2027, 2, 16)):
        assert not cash.guidance(ticker, row.period_end_date, at)
        with pytest.raises(ValueError):
            cash.prepare(ticker, history(q), row, DAY, at)
    row.source = "estimate"
    with pytest.raises(ValueError):
        cash.prepare(ticker, history(q), row, DAY, AT)


def test_msft_liquidity_rejects_changed_cash_and_unreviewed_draws():
    row = filing()
    row.cash_and_equivalents += 1e6
    with pytest.raises(ValueError, match="liquidity"):
        cash.prepare("MSFT", history(2), row, DAY, AT)
    version = MODELS["MSFT"][0]
    model = dict(version=version, ticker="MSFT", period=cash.PERIOD, filed=cash.FILED,
                 source=cash.MSFT_FILING, quote_date=str(DAY),
                 cases={k: dict(reserve_peak=1e9) for k in CASES})
    reserves = {k: dict(cash.liquidity(), peak=1e9) for k in CASES}
    packet = dict(assignment=dict(price_model=version), market_model=model, reserve_tests=reserves)
    assert reserves["bear"]["limit"] == pytest.approx(10494.7e6)
    assert cash.reviewed_liquidity(packet)
    reserves["bear"]["peak"] = 2e9
    assert not cash.reviewed_liquidity(packet)
    model["cases"]["bear"]["reserve_peak"] = reserves["bear"]["peak"] = 11e9
    assert not cash.reviewed_liquidity(packet)
    reserves["bear"]["limit"] = 12e9
    assert not cash.reviewed_liquidity(packet)
