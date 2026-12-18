"""Comparison economics, prospective cutoffs, persistence and isolation."""

from datetime import date, timedelta
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from app.accountability.store import utcnow
from app.assessments.history import begin_run, record_report
from app.forecast.model import _add_months as add
from app.house_review import registry as reg
from app.house_review.analysis import decision, diagnostic, operating
from app.house_review.capital import (
    conversion,
    dilution,
    liquidity_path,
    payment_schedule,
)
from app.house_review.loaders import load_bundle
from app.house_review.scoring import (
    business_mark,
    comparison,
    driver_scores,
    mark,
    summarize,
)
from app.house_review.specialists import bank, property_cases, residual, utility
from app.pipeline.technical_coverage import restored_anchors
from tests.conftest import seed_stock

START = date(2025, 1, 2)


def test_interest_and_cash_conversion():
    terms = {
        "face": 1000,
        "coupon": 0.06,
        "conversion": 10,
        "cap": 150,
        "issued": "2025-01-15",
        "first_coupon": "2025-10-15",
        "matures": "2026-04-15",
    }
    assert payment_schedule(terms) == [(date(2025, 10, 15), 45), (date(2026, 4, 15), 30)]
    assert conversion(terms, 125)["hedged_shares"] == 0
    assert conversion(terms, 200)["hedged_shares"] == 2.5
    with pytest.raises(ValueError):
        payment_schedule(dict(terms, matures="2026-05-12"))


def test_draw_window_carry_and_maturity():
    doc = NS(period=date(2024, 9, 30), cash_budget=10, securities=0, net_proceeds=10, proceeds_cost=1)
    terms = {
        "opening_cash": 100,
        "face": 10,
        "coupon": 0.06,
        "issued": "2024-12-15",
        "observed": "2024-12-17",
        "first_coupon": "2025-06-15",
        "matures": "2026-12-15",
        "debt": [0] * 4,
        "leases": [0] * 4,
        "first_draw": "2025-01-01",
        "last_draw": "2025-04-01",
        "facility": 100,
    }
    quarters = [{"end_approx": str(add(doc.period, i * 3)), "revenue": 100} for i in range(1, 13)]

    def model(access):
        return liquidity_path(
            doc, terms, quarters, [(0, 15)] * 12, securities=0.8, access=access, interest=0.05, service=0
        )

    result = model(0.5)
    q = result["quarters"]
    assert q[0]["remaining"] == 4 and q[0]["draw"] == 0
    assert q[1]["draw"] == 11 and q[1]["interest"] == 0
    assert q[2]["interest"] > 0 and q[2]["draw"] == 0
    assert q[8]["redeem"] == 10 and result["outstanding"] == 11
    assert result["gap"] < model(0)["gap"]


def test_treasury_shares_do_not_spend_dividends_twice():
    doc = NS(treasury_start=13, treasury_end=14, purchases=3, issued_end=114, close=10)
    terms = {
        "start": 10,
        "shares": [11, 12, 13, 14],
        "gross": [3] * 4,
        "buybacks": [2] * 4,
        "dividend": 1,
        "fiscal_first": str(START),
    }
    cases = {
        c: {
            "quarters": [
                {"end_approx": str(add(START, i * 3)), "revenue": 200, "net_income": 50, "shares": 100}
                for i in range(12)
            ]
        }
        for c in ("bear", "base", "bull")
    }
    result = dilution(
        doc,
        terms,
        {"projections": cases},
        [{"net_income": 50, "free_cash_flow": 50, "shares_outstanding": 100}] * 4,
    )
    assert result["annual_releases"] == 4 and result["net_offset_cost"] == 40
    assert result["dilution"]["bear"][0]["buyback_spend"] == 0
    assert result["dilution"]["base"][0]["dividend_gap"] == 50
    assert result["dilution"]["bull"][0]["shares"] == 101


def test_funded_specialists():
    inputs = {
        "capital": [17, 19, 22, 22],
        "minima": [0.12, 0.13, 0.15, 0.15],
        "rwa": [100, 95],
        "slr": 0.04,
        "slr_exposure": 300,
        "provision": 0.8,
        "quarter_loans": 90,
        "common_earnings": 1,
    }
    b = bank(NS(common_equity=20, quarterly_roe_annualized=0.2, growth=0.025, common_shares=5), inputs)
    assert b["scenarios"]["base"]["path"][0]["retained"] > 0
    with pytest.raises(ValueError):
        bank(NS(common_equity=20), dict(inputs, capital=[10, 19, 22, 22]))
    p = property_cases(
        NS(
            affo=6,
            dispositions_net_of_tax=1,
            compensation_addback=0.5,
            common_shares_and_units=1,
            close=50,
            calculate=lambda: {"metrics": {}},
        ),
        {"net_debt": 25, "annual_ebitda": 10, "quarter_cash_noi": 1, "prior_noi": 0.95},
    )
    u = utility(
        NS(regulated_eps=2, other_eps=2, adjusted_eps=4, allowed_roe=0.11, regulatory_growth=0.07),
        {"regulated_equity": 20, "shares": 1, "corporate_debt": 15, "investments": 10, "other_cfo": 5},
    )
    for result in (b, u, p):
        cases = result["scenarios"]
        assert cases["bear"]["year1"] < cases["base"]["year1"] < cases["bull"]["year1"]
        for c in cases.values():
            assert c["year3"] == round(residual(c["cash"], c["terminal"], c["discount"], 3), 2)
            assert c["today"] == pytest.approx(
                (c["cash"][0] + c["year1"]) / (1 + c["discount"]), abs=0.011
            )


def test_pack_hash_fail_closed(tmp_path):
    (tmp_path / "ZZ.check.json").write_text("{}")
    (tmp_path / "ZZ.capital.json").write_text('{"check_sha":"wrong"}')
    with pytest.raises(ValueError, match="changed"):
        load_bundle("ZZ", START, "bank", tmp_path)


def test_disagreement_and_ownership_are_distinct():
    windows = [{"prices": {"base": 125}}, {"prices": {"base": 160}}]
    gap = {"quote": 100, "primary": 120, "income_change": 0.1, "direction": "split"}
    kwargs = {"original": "HOLD", "reviewed": True, "held": True, "weight": 0.04}
    assert not decision(gap, windows, disputed=True, **kwargs)["invest"]
    clean = decision(gap, windows, disputed=False, **kwargs)
    assert clean["invest"] and clean["holder_invest"]
    windows[0]["prices"]["base"] = 96
    weak = decision(gap, windows, disputed=False, **kwargs)
    assert not weak["invest"] and weak["holder_invest"]


def test_bridge_is_additive():
    case = {"multiple": 180, "dcf": 100, "eps_at_horizon": 10}
    pt = NS(
        method={"price_date": "2025-01-02"},
        price_at=120,
        scenarios={
            "base": {
                "w_dcf": 1,
                "dcf": {"fair_value_per_share": 90, "ni_years": [3, 4, 5, 6], "maturity_year": 4},
                "multiple_eps": 12,
                "multiple_pe": 15,
            }
        },
    )
    gap = diagnostic(pt, {"scenarios": {"base": case}})
    assert gap["direction"] == "split" and gap["basis_effect"] == 20 and gap["pricing_effect"] == 60


def test_next_filing_compares_only_matching_period_once():
    q = [
        {
            "end": str(add(START, -i * 3)),
            "revenue": 100,
            "net_income": 10,
            "eps": 1,
            "operating_income": 15,
        }
        for i in range(4)
    ]
    p = {
        c: {
            "quarters": [
                {
                    "end_approx": str(add(START, 3)),
                    "revenue": v,
                    "operating_income": v / 5,
                    "eps": v / 100,
                }
            ]
        }
        for c, v in zip(("bear", "base", "bull"), (90, 110, 120))
    }
    row = {"ticker": "X", "day": str(START), "business": operating(q, p)}
    f = NS(
        period_end_date=add(START, 3), filed_date=add(START, 4), eps=1.1, revenue=130, operating_income=26
    )
    assert business_mark(row, [f], add(START, 3))["state"] == "Awaiting filing"
    row["observed"] = business_mark(row, [f], add(START, 4))
    assert row["observed"]["errors"]["revenue"]["inside"] is False
    scores = driver_scores([row, row])
    assert scores["eps"]["n"] == 1 and scores["revenue"]["forecast"] == pytest.approx(20 / 130)


def prepared():
    days = [START + timedelta(days=i) for i in range(370) if (START + timedelta(days=i)).weekday() < 5]
    tape = {t: {d: NS(close=100, adj_close=100) for d in days} for t in ("AAA", "SPY", "XLK")}
    row = {
        "ticker": "AAA",
        "sector": "XLK",
        "day": str(START),
        "price_day": str(START),
        "reference": 100,
        "official": 90,
        "decision_test": True,
        "decision": {"invest": False, "held": False, "prior": "BUY"},
        "windows": [
            {
                "months": 12,
                "due": str(add(START, 12)),
                "flat": 100,
                "constant_pe": 110,
                "prices": {"base": 120, "bear": 70, "bull": 140},
            }
        ],
    }
    return row, tape, days


def test_price_vs_return_and_first_only():
    r, tape, days = prepared()
    end = add(START, 12)
    assert mark(r, 12, tape, days, end - timedelta(days=1))["state"] == "Pending"
    tape["AAA"][days[2]].adj_close = 80
    tape["AAA"][end] = NS(close=120, adj_close=125)
    result = mark(r, 12, tape, days, end)
    assert result["errors"]["candidate"] == 0 and result["errors"]["original"] == pytest.approx(0.25)
    assert result["inside"] and result["start"] == str(days[1])
    assert result["strategies"]["candidate"]["gain"] == 0
    assert result["strategies"]["original"]["gain"] == pytest.approx(1.25 * 0.999 / 1.001 - 1)
    assert result["strategies"]["buy_hold"]["drawdown"] < -0.20
    assert "errors" not in mark(r, 3, tape, days, end)
    records = [{"marks": [dict(result, price_sample=v, entry_sample=v)]} for v in (True, False)]
    assert summarize(records)[1]["graded"] == 1 and summarize(records)[1]["evaluated"] == 1


def test_price_bridge_excludes_same_day_and_future_earnings():
    from app.house_review.scoring import explain_move

    r, _tape, _days = prepared()
    f = NS(period_end_date=add(START, 3), filed_date=add(START, 4), net_income=105, shares_outstanding=10)
    r["earnings_path"] = [{"end": str(f.period_end_date), "income": 100, "shares": 10}]
    trial = {"months": 12, "end": str(f.filed_date), "close": 118}
    assert explain_move(r, trial, [f]) is None
    trial["end"] = str(f.filed_date + timedelta(days=1))
    v = explain_move(r, trial, [f])
    assert v["earnings"] == pytest.approx(6)
    assert v["remainder"] == pytest.approx(-8)


def test_missing_benchmark_and_changed_basis():
    r, tape, days = prepared()
    end = add(START, 12)
    tape.pop("XLK")
    assert mark(r, 12, tape, days, end)["strategies"]["sector"] is None
    tape["AAA"].pop(days[4])
    assert mark(r, 12, tape, days, end)["strategies"] is None
    tape["AAA"][START].close = 50
    assert mark(r, 12, tape, days, end)["state"] == "Check share basis"
    assert mark(r, 12, tape, days[:-9], end)["state"] == "Missing benchmark"


def test_long_quarter_repair_is_specific():
    now = [
        NS(
            period=f"Q{i} FY2025",
            period_end_date=date(2025, 1, 1) + timedelta(days=n),
            revenue=120,
            free_cash_flow=3,
            stock_based_comp=0,
            buybacks=0,
        )
        for i, n in [(4, 280), (3, 168), (2, 84), (1, 0)]
    ]
    old = [
        {
            "period_end_date": str(r.period_end_date),
            "revenue": r.revenue,
            "free_cash_flow": 3,
            "stock_based_comp": 0,
            "buybacks": 0,
        }
        for r in now
    ]
    error = (
        "forecast: Financial reconciliation failed. Check the quarterly revenue anchors ending "
        + old[0]["period_end_date"]
        + " against filing."
    )
    assert not restored_anchors(error, old, now)
    old[0]["buybacks"] = None
    assert restored_anchors(error, old, now)
    assert not restored_anchors("usage limited", old, now)
    now[0].revenue = 11
    assert not restored_anchors(error, old, now)


@pytest.mark.asyncio
async def test_capture_and_api_are_append_only(db, client, monkeypatch):
    await seed_stock(db, "ZZ")

    async def sample(db):
        return {"ZZ"}, {"ZZ"}

    monkeypatch.setattr(reg, "universe", sample)
    original = await reg.start(db)
    assert (await reg.start(db)).id == original.id
    run = await begin_run(db, "ZZ", uuid4())
    fields = {
        "status": "failed",
        "model": "House",
        "verdict": None,
        "event_at": utcnow(),
        "body": {"error": "failed"},
        "evidence": {},
    }
    one = await record_report(db, run.id, "house", **fields)
    assert (await record_report(db, run.id, "house", **fields)).id == one.id
    await db.commit()
    path = "/api/track-record/house-comparison?ticker=ZZ"
    r = await client.get(path)
    assert r.status_code == 200 and r.json()["attempts"] == 2 and r.json()["technical"] == 1
    assert r.json()["rows"][0]["title"] == "House run failed"
    assert r.json()["rows"][1]["initial"] and not r.json()["summary"][1]["graded"]
    assert "evidence" not in r.json()["rows"][0]
    assert (await client.get(path)).json() == r.json()


@pytest.mark.asyncio
async def test_shadow_failure_never_blocks_publication(db, monkeypatch):
    await seed_stock(db, "ZZ")
    run = await begin_run(db, "ZZ", uuid4())

    async def crash(*args, **kwargs):
        raise RuntimeError("shadow only")

    monkeypatch.setattr(reg, "register", crash)
    row = await record_report(
        db,
        run.id,
        "house",
        status="published",
        model="House",
        verdict="BUY",
        event_at=utcnow(),
        body={"text": "published"},
        evidence={},
    )
    await db.commit()
    assert row.status == "published" and not (await comparison(db))["rows"]
