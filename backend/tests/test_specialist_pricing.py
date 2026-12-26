"""Synthetic bank and foreign-listing receipts. No network, private inputs or model calls."""
from copy import deepcopy
from datetime import date, datetime, timezone
import json
from types import SimpleNamespace

import pytest

from app.assessments.history import starting_evidence
from app.assessments.recommendations import linked
from app.decision.engine import entry_support
from app.ingestion import reference_fx
from app.models.document import Document
from app.models.financial import Financial
from app.models.price import DailyPrice
from app.models.stock import Stock
from app.reconciliation.audit import Audit
from app.reconciliation.service import house_checks
from app.reconciliation.valuation import pricing
from app.valuation_model import routes, specialist, specialist_pricing, target
from app.valuation_model.presentation import price_target_payload

AT = date(2026, 12, 26)
DAY = date(2026, 12, 24)
ENDS = ("2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30")
PLAN = dict(period=ENDS[-1], captured="2026-12-14", review_by="2027-01-13",
            rationale="Synthetic data for the tests of the specialist valuation path.")
CASES = ("bear", "base", "bull")
BANK = "https://www.sec.gov/Archives/edgar/data/1818874/fixture"
LINK = "https://example.org/issuer"


class Today(date):
    @classmethod
    def today(cls):
        return AT


def setup(db, tmp_path, monkeypatch, ticker):
    monkeypatch.setitem(specialist_pricing.MODELS, "ASML", specialist_pricing.ASML_V2)
    monkeypatch.setattr(target, "date", Today)
    monkeypatch.setattr(specialist, "ROOT", tmp_path)
    monkeypatch.setattr(routes, "CONFIG", tmp_path / "routes.json")
    route = dict(profile="bank") if ticker == "SOFI" else dict(profile="equipment", reporting_currency="EUR")
    routes.CONFIG.write_text(json.dumps({ticker: dict(route, driver="Synthetic driver")}))
    stock = Stock(ticker=ticker, name=ticker)
    db.add(stock)
    db.add(DailyPrice(ticker=ticker, date=DAY, open=10., high=11., low=10., close=10., adj_close=10., volume=500))
    if ticker == "SOFI":
        for end in ENDS:
            db.add(Financial(ticker=ticker, period=end, period_end_date=date.fromisoformat(end),
                             filed_date=date(2026, 11, 2), source="edgar", total_equity=1e9, net_income=25e6))
        db.add(Document(ticker=ticker, doc_type="earnings_release", date=date(2026, 10, 21),
                        title="Synthetic test", source_url=BANK, content="""
            ($ and shares in thousands, except per share amounts) September 30, 2026 June 30, 2026
            Equity (GAAP) $ 1,000,000 Common stock outstanding (as of period end) 100,000 100,000
            Book value per common share (GAAP) $ 10.00 Loans 4,000,000 3,200,000
            Provision for credit losses 20,000 5,000 Risk-weighted assets 5,000,000 4,000,000
            CET1 risk-based capital $ 750,000 15.0 % $ 500,000 13.0 % 7.0 %"""))
        plan = dict(PLAN, ticker=ticker, kind="bank", source=BANK, loans_avg=4e9, provision=20e6,
                    cet1=750e6, rwa=5e9, minimum=.07, buffer=.04, growth=.03,
                    scenarios={k: dict(profit_growth=.2, extra_loss_rate=loss, rwa_growth=.1, mature_roe=.14,
                                       discount=.115) for k, loss in zip(CASES, [.008, .005, 0.])})
    else:
        snapshot = dict(ticker=ticker, kind="foreign", captured="2026-12-12", price_date="2026-12-11",
                        currency="EUR", ordinary_per_listing=1, fx_date="2026-12-11", usd_per_local=1.,
                        fx_source=LINK, listing_source=LINK, eps_basis="basic",
                        quarters=[dict(end=d, eps=2., reported="2026-10-31", source=LINK) for d in ENDS])
        (tmp_path / "ASML.json").write_text(json.dumps(snapshot))
        plan = dict(PLAN, ticker=ticker, kind="foreign", currency="EUR", sales_m=[100.]*4, profit_m=[20.]*4,
                    annual_range_m=[400., 420.], final_quarter_range_m=[95., 110.],
                    historical_margins=[.13, .14, .15, .21, .23], history_source=LINK,
                    growth=.03, terminal_return=.15, years=5,
                    scenarios={k: dict(sales_growth=.1, earnings_growth=.03, reinvestment_return=.15,
                                       discount=.1, fx_change=0.) for k in CASES})
        xml = ('<Envelope xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">'
               f'<Cube><Cube time="{DAY}"><Cube currency="USD" rate="1.25"/></Cube></Cube></Envelope>')
        reference_fx.save_observation(tmp_path, DAY, xml, datetime(2026, 12, 24, 22, tzinfo=timezone.utc))
    (tmp_path / f"{ticker}.outlook.json").write_text(json.dumps(plan))
    return stock


def accepted(packet):
    cases = {k: dict(target=c["target"], implied_forward_pe=c["implied_forward_pe"], reason="Test case")
             for k, c in packet["cases"].items()}
    return dict(reviewed_scenarios=deepcopy(packet), scenario_probabilities={"bear": .2, "base": .5, "bull": .3},
                scenario_review=dict(status="accepted", cases=cases, reconciliation="Test of the complete packet."))


@pytest.mark.parametrize("ticker", ["SOFI", "ASML"])
async def test_specialist_prices_require_the_exact_review_and_replay_offline(db, tmp_path, monkeypatch, ticker):
    stock = setup(db, tmp_path, monkeypatch, ticker)
    await db.commit()
    facts = await starting_evidence(db, stock, AT)
    preview = await target.compute_price_target(db, ticker, None, persist=False)
    assert preview.price_target is None and preview.probabilities == {"source": "awaiting reconciled scenario review"}
    packet = preview.method["scenario_packet"]
    assert packet["forecast_id"] is None and packet["specialist_id"]
    base = packet["cases"]["base"]
    if ticker == "SOFI":
        # Only incremental losses are charged. Book is $11 after year one and year-two ROE is 11%.
        assert base["forward_eps_proxy"] == pytest.approx(11 * .11)
        assert base["check_price"] == round(11 * (.14 - .03) / (.115 - .03), 2)
    else:
        # Local EPS uses guidance intersection midpoint, pre-Q3 pooled margin and one conversion.
        local = 405 * 1.1 * .20 / 10
        assert base["forward_eps_proxy"] == pytest.approx(local * 1.03 * 1.25)
        assert base["target"] == round(local * 1.03 * .8 / .07 * 1.25, 2)
        assert base["check_price"] == round(local / .2 * .15 * 1.03 * .8 / .07 * 1.25, 2)
    rejected = accepted(packet)
    rejected["reviewed_scenarios"]["specialist_id"] = "other"
    held = await target.compute_price_target(db, ticker, rejected)
    assert held.price_target is None and held.method["status"] == "review_required"
    judge = accepted(packet)
    row = await target.compute_price_target(db, ticker, judge)
    await db.refresh(row)
    expected = round(sum(judge["scenario_probabilities"][k] * packet["cases"][k]["target"] for k in CASES), 2)
    assert row.price_target == expected, row.method["issues"]
    assert row.fair_value is None and row.method["reconciliation"]["measures"]["weighted_target"] == expected
    value = price_target_payload(row, today=AT)
    assert entry_support(value) == (expected > 10)
    assert price_target_payload(row, today=date(2027, 1, 13))["price_target"] == expected
    expired = price_target_payload(row, today=date(2027, 1, 14))
    assert expired["method"]["status"] == "refresh_required"
    assert expired["price_target"] is None and not expired["scenarios"]
    assert row.method["status"] == "ready"  # current-use expiry leaves the stored decision intact
    (tmp_path / f"{ticker}.outlook.json").write_text("{}")
    method = value["method"]
    model = method["specialist_model"]
    assert specialist_pricing.replay(model) == model
    body = dict(specialist_id=packet["specialist_id"], specialist_basis=model["basis"], forecast_id=None,
                targets=[dict(date=method["target_date"], usd=expected)], target_date=method["target_date"],
                status="ready", selected_method=method["selected"], assignment=method["assignment"],
                price_at=10., price_date=str(DAY), valuation_day=str(AT), scenarios=value["scenarios"],
                probabilities=value["probabilities"])
    run = SimpleNamespace(as_of=AT, ticker=ticker)
    assert linked(body, AT, row)
    assert not linked(dict(body, specialist_id="different"), AT, row)
    audit = await house_checks(None, run, facts, "HOLD", body, judge, value, replay=True)
    assert audit.findings == [] and audit.measures["weighted_target"] == expected
    assert "dcf_paths" not in audit.measures and audit.measures["coverage"]["category"] == "approved"
    for change in (dict(forecast_id=42), dict(specialist_id="other"), dict(valuation_day="2025-01-01")):
        broken = await house_checks(None, run, facts, "HOLD", dict(body, **change), judge, value, replay=True)
        assert any(f["level"] == "block" for f in broken.findings) and "weighted_target" not in broken.measures
    revised = deepcopy(facts)
    revised["prior_daily_close"]["price"] += .01
    invalid = await house_checks(None, run, revised, "HOLD", body, judge, value, replay=True)
    assert any(f["code"] == "specialist_identity" for f in invalid.findings)
    for path, key in ((["method", "specialist_model", "cases", "base"], "target"),
                      (["scenarios", "base"], "check_price"), ([], "price_target"), (["probabilities"], "base")):
        mutation = deepcopy(value)
        target_row = mutation
        for keypart in path:
            target_row = target_row[keypart]
        target_row[key] += .01
        audit = Audit()
        pricing(audit, mutation, judge)
        assert any(f["level"] == "block" for f in audit.findings) and "weighted_target" not in audit.measures


@pytest.mark.parametrize("ticker", ["SOFI", "ASML"])
async def test_old_or_inconsistent_evidence_is_never_promoted(db, tmp_path, monkeypatch, ticker):
    setup(db, tmp_path, monkeypatch, ticker)
    await db.commit()
    route = routes.route_for(ticker)
    async def build(**changes):
        kwargs = dict(at=AT, quote_day=DAY, close=10.)
        return await specialist_pricing.build(db, ticker, route, **{**kwargs, **changes})
    for invalid in (dict(close=20.), dict(quote_day=AT), dict(horizon_months=18), dict(at=date(2027, 1, 20))):
        with pytest.raises(ValueError):
            await build(**invalid)
    if ticker == "ASML":
        rate = next((tmp_path / "fx").glob("*.json"))
        rate.write_text(rate.read_text().replace("1.25", "1.10"))
    else:
        path = tmp_path / "SOFI.outlook.json"
        plan = json.loads(path.read_text())
        plan["scenarios"]["bear"]["rwa_growth"] = 1.
        path.write_text(json.dumps(plan))
    with pytest.raises(ValueError):
        await build()


async def test_asml_margin_bridge_is_seasonal_price_blind_and_replays_the_old_review(db, tmp_path, monkeypatch):
    setup(db, tmp_path, monkeypatch, "ASML")
    await db.commit()
    source, path = tmp_path / "ASML.json", tmp_path / "ASML.outlook.json"
    issuer, plan = json.loads(source.read_text()), json.loads(path.read_text())
    plan.update(sales_m=[90., 100., 100., 100.], profit_m=[18., 21., 22., 35.])
    for q, profit in zip(issuer["quarters"], plan["profit_m"]):
        q["eps"] = profit / 10
    plan["scenarios"]["bear"].update(earnings_growth=.02, sales_growth=-.1, discount=.12, fx_change=-.05)
    plan["scenarios"]["bull"].update(earnings_growth=.08, sales_growth=.2, discount=.09, fx_change=.05)
    source.write_text(json.dumps(issuer))
    path.write_text(json.dumps(plan))
    fresh = await target.compute_price_target(db, "ASML", None, persist=False)
    model = fresh.method["specialist_model"]
    assert model["version"] == "asml-eur-2" and fresh.price_target is None
    bridge = fresh.method["scenario_packet"]["specialist"]["evidence"]["margin_bridge"]
    assert bridge["primary_net_margins"] == pytest.approx(dict(bear=.20, base=61/290, bull=.22))
    assert bridge["h1_margin"] == pytest.approx(.215)
    assert bridge["quarter_net_margins"]["2026-09-30"] == .35
    assert json.loads(path.read_text()) == model["reference"]["outlook"]["assumptions"] == plan
    # Holding every other input fixed isolates each change, including the cost of growth.
    tests = bridge["base_sensitivities"]
    current = tests["base_target"]
    assert current == model["cases"]["base"]["target"]
    changes = tests["changes"]
    assert changes["margin"][0]["target"] == round(405 * 1.1 * .215 / 10 * 1.03 * .8 / .07 * 1.25, 2)
    assert changes["margin"][1]["target"] == round(405 * 1.1 * 96/390 / 10 * 1.03 * .8 / .07 * 1.25, 2)
    assert changes["discount"][0]["target"] < current < changes["discount"][1]["target"]
    assert changes["sales_growth"][0]["target"] < current < changes["sales_growth"][1]["target"]
    # When the explicit stage matches the perpetuity, duration should have no impact.
    assert all(v["target"] == current for v in changes["years"])
    assert all(round(v["target"] - current, 2) == v["delta_usd"] for pair in changes.values() for v in pair)
    changed = specialist_pricing._calculate("ASML", AT, dict(model["inputs"], price=765.))
    assert changed["evidence"]["margin_bridge"] == bridge
    for name in CASES:
        assert changed["cases"][name]["upside_pct"] != model["cases"][name]["upside_pct"]
        for k in ("target", "check_price", "forward_eps_proxy"):
            assert changed["cases"][name][k] == model["cases"][name][k]
    old = specialist_pricing._calculate("ASML", AT, model["inputs"], version="asml-eur-1")
    assert specialist_pricing.replay(json.loads(json.dumps(old))) == old
    assert all(model["cases"][k]["check_price"] == old["cases"][k]["target"] for k in CASES)
    route = specialist_pricing.pricing_route("ASML", routes.route_for("ASML"), version=old["version"])
    prior = specialist_pricing.packet(dict(fresh.method, assignment=route), old)
    assert "margin_bridge" not in prior["specialist"]["evidence"]
    assert not (await target.compute_price_target(db, "ASML", accepted(prior))).price_target
    with pytest.raises(ValueError):
        specialist_pricing.replay(dict(old, version=model["version"]))
    # An annual plan cannot silently transfer to a different sequence of issuer quarters.
    issuer["quarters"][0]["end"] = "2025-12-30"
    source.write_text(json.dumps(issuer))
    result = await target.compute_price_target(db, "ASML", None, persist=False)
    assert not result.scenarios and "seasonal" in result.method["issues"][0]


async def test_asml_operating_income_excludes_gain_holds_discount_and_fx_fixed(db, tmp_path, monkeypatch):
    setup(db, tmp_path, monkeypatch, "ASML")
    await db.commit()
    monkeypatch.setitem(specialist_pricing.MODELS, "ASML", specialist_pricing.ASML_V3)
    source, path = tmp_path / "ASML.json", tmp_path / "ASML.outlook.json"
    issuer, plan = json.loads(source.read_text()), json.loads(path.read_text())
    for q, eps in zip(issuer["quarters"], [7.35, 7.15, 7.59, 12.95]):
        q["eps"] = eps
    plan.update(sales_m=[9718, 8767, 9326, 11662], profit_m=[2840, 2757, 2918, 4960],
                annual_range_m=[44000, 45000], final_quarter_range_m=[14200, 15200])
    plan["scenarios"]["bear"].update(sales_growth=-.1, discount=.12, fx_change=-.08)
    plan["scenarios"]["bull"].update(sales_growth=.25, discount=.09, fx_change=.08)
    source.write_text(json.dumps(issuer))
    path.write_text(json.dumps(plan))
    result = await target.compute_price_target(db, "ASML", None, persist=False)
    model = result.method["specialist_model"]
    assert specialist_pricing.replay(json.loads(json.dumps(model))) == model
    bridge = model["evidence"]["margin_bridge"]
    assert bridge["q3_m"]["reported"] == pytest.approx(4960.4)
    assert bridge["q3_m"]["operating"] == pytest.approx(5172.8)
    for name, growth, gross, annual in zip(CASES, [-.1, .1, .25], [.54, .56, .57], [44000, 44477.5, 44955]):
        eps = (annual * (1+growth)*gross - 6400*max(1, 1+growth)) * .83 / 383.1
        assert model["cases"][name]["target"] == round(eps * 1.03 * .8 / .07 * 1.25, 2)
    old = specialist_pricing._calculate("ASML", AT, model["inputs"], version="asml-eur-2")
    assert specialist_pricing.replay(old) == old
    assert old["cases"] != model["cases"]
    plan["profit_m"][-1] += 1
    path.write_text(json.dumps(plan))
    invalid = await target.compute_price_target(db, "ASML", None, persist=False)
    assert not invalid.scenarios and "operating bridge" in invalid.method["issues"][0]
