"""No calls to production calculators or writers. Database tests use the disposable fixture."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json

import pytest
from sqlalchemy import text

from app.accountability.store import save_evidence
from app.models.assessment import AssessmentRun, AssessmentReport
from app.models.financial import Financial
from app.models.forecast import Forecast
from app.models.price import DailyPrice
from app.valuation_model.pilot import receipts, study
from app.valuation_model.pilot.capture import TICKERS, capture_baseline
from app.valuation_model.pilot.claims import flex_check, flex_terms
from app.valuation_model.pilot.receipts import metadata, read, register, rules, seal
from tests.test_valuation_pilot_now import DAY, forecast


def test_atomic_seal_replay_revision_and_corrupt_receipt(tmp_path):
    directory = tmp_path / "private"
    payload = {"date": "2026-12-21", "quote": 10}
    with ThreadPoolExecutor(max_workers=6) as pool:
        keys = list(pool.map(lambda _: seal(directory, "baseline", payload), range(12)))
    assert len(set(keys)) == 1
    first = metadata(directory, keys[0])
    assert datetime.fromisoformat(first["sealed_at"]).utcoffset() == timedelta()
    assert seal(directory, "baseline", dict(reversed(list(payload.items())))) == keys[0]
    assert metadata(directory, keys[0]) == first
    assert len({keys[0], seal(directory, "baseline", dict(payload, quote=11)),
                seal(directory, "calculation", payload)}) == 3
    assert read(directory, keys[0]) == payload
    with pytest.raises(ValueError, match="kind"):
        read(directory, keys[0], kind="calculation")
    with pytest.raises(ValueError, match="identifier"):
        read(directory, "../escape")
    with pytest.raises(ValueError):
        seal(directory, "baseline", {"amount": float("nan")})
    file = directory / (keys[0] + ".json")
    assert file.stat().st_mode & 0o077 == 0
    record = json.loads(file.read_text())
    record["payload"]["quote"] = 15
    file.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="content"):
        seal(directory, "baseline", payload)


def test_flex_never_infers_completion_or_writes_a_price_drop():
    before, record = date(2026, 12, 10), date(2026, 12, 21)
    when_issued, expected = date(2026, 12, 30), date(2027, 1, 4)
    assert "child" not in flex_terms(before)
    assert flex_terms(record)["expected_when_issued"]["ex_parent"] == "FLEXV"
    assert flex_check(record, record, when_issued)["status"] == "ready"
    assert flex_terms(expected)["status"] == "needs_confirmation"
    for day in (record, expected, expected + timedelta(days=60)):
        assert flex_check(day, record, expected)["status"] == "unavailable"
    with pytest.raises(ValueError):
        flex_check(record, expected, when_issued)


@pytest.fixture
def packets(tmp_path, monkeypatch):
    class Clock(datetime):
        instant = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.instant.astimezone(tz)

    monkeypatch.setattr(receipts, "datetime", Clock)
    issuer = dict(ticker="NOW", forecast=dict(forecast(), content_sha256="a" * 64),
                  shares={"weighted_average": {"diluted": 1_043_011_000}},
                  financials=[dict(period_end_date="2026-09-30", shares_outstanding=1_043_011_000,
                                   revenue=4106000000, operating_income=420000000,
                                   operating_cash_flow=839000000, stock_based_comp=630000000,
                                   free_cash_flow=748000000)])
    baseline = dict(mode="reconstructed", rules=rules(), cutoff=f"{DAY}T22:00:00+00:00",
                    as_of=str(DAY), issuers={"NOW": issuer})
    baseline_id = seal(tmp_path, "baseline", baseline)
    ids, _, _, _ = study.run(tmp_path, baseline_id)
    return baseline_id, ids["calculation"], Clock


def test_registration_is_for_future_operations_only_and_bound_to_saved_inputs(tmp_path, packets):
    baseline_id, calculation_id, clock = packets
    identifiers = dict(baseline_id=baseline_id, calculation_id=calculation_id)
    quarters = read(tmp_path, calculation_id)["registration_quarters"]
    key = register(tmp_path, **identifiers)
    first = metadata(tmp_path, key)
    assert key == register(tmp_path, **identifiers, quarters=quarters)
    record = read(tmp_path, key, kind="registration")
    assert [t["quarter"] for t in record["targets"]] == [1, 4, 8, 12]
    assert all(t["status"] == "pending" for t in record["targets"])
    assert record["targets"][1]["prior_year"]["owner_cash_proxy"] == 118000000
    assert record["targets"][0]["forecast"]["owner_cash_proxy"] == quarters[0]["owner_cash_proxy"]
    quarters[0]["owner_cash_proxy"] = 9
    with pytest.raises(ValueError, match="original"):
        register(tmp_path, **identifiers, quarters=quarters)
    clock.instant = datetime(2026, 12, 31, 5, tzinfo=timezone.utc)
    assert register(tmp_path, **identifiers) == key
    assert metadata(tmp_path, key) == first


def test_registration_stops_at_fiscal_close(tmp_path, packets):
    baseline_id, calculation_id, clock = packets
    clock.instant = datetime(2026, 12, 31, 5, tzinfo=timezone.utc)  # Midnight in New York
    with pytest.raises(ValueError, match="fiscal close"):
        register(tmp_path, baseline_id=baseline_id, calculation_id=calculation_id)


def test_registration_rejects_newly_sealed_incomplete_or_mismatched_calculations(tmp_path, packets):
    baseline_id, calculation_id, _ = packets

    def reject(calculation, reason):
        changed_id = seal(tmp_path, "calculation", calculation)
        with pytest.raises(ValueError, match=reason):
            register(tmp_path, baseline_id=baseline_id, calculation_id=changed_id)

    original = read(tmp_path, calculation_id)
    reject(dict(baseline_id=baseline_id, registration_quarters=original["registration_quarters"]), "matching")
    for key in ("ticker", "mode", "status", "version", "as_of", "forecast_id", "packet", "cases"):
        reject({k: v for k, v in original.items() if k != key}, "matching|forecast")
    for key, replacement in (("mode", "synthetic"), ("version", "other"), ("status", "withheld"),
                             ("baseline_id", "b" * 64), ("as_of", "2026-12-20")):
        reject(dict(original, **{key: replacement}), "matching")
    reject(dict(original, forecast_id=2), "forecast")
    for key, replacement in (("id", 2), ("content_sha256", "b" * 64)):
        reject(dict(original, packet=dict(original["packet"], **{key: replacement})), "forecast")
    changed = read(tmp_path, calculation_id)
    changed["packet"]["projections"]["base"]["quarters"][1]["revenue"] += 1
    reject(changed, "forecast")
    # Check every quarter, even those which do not become scored targets.
    for key in ("end", "revenue", "operating_income", "owner_cash_proxy"):
        changed = read(tmp_path, calculation_id)
        changed["registration_quarters"][1][key] = "2027-02-28" if key == "end" else "9"
        reject(changed, "original")
    changed = read(tmp_path, calculation_id)
    changed["cases"]["base"]["quarters"][0]["owner_cash_proxy"] = "NaN"
    reject(changed, "original")
    changed["registration_quarters"][0]["owner_cash_proxy"] = "NaN"
    reject(changed, "finite")
    assert not any(json.loads(p.read_text())["kind"] == "registration" for p in tmp_path.glob("*.json"))


async def test_read_only_capture_obeys_vintages_and_preserves_sealed_house(db):
    cutoff = datetime(2026, 12, 21, 22, tzinfo=timezone.utc)
    day = cutoff.date()
    before, later = cutoff - timedelta(hours=3), cutoff + timedelta(hours=1)
    source = await save_evidence(db, {"valuation": {"price_target": 123}})
    source.created_at = before
    for ticker in TICKERS:
        for i, created in enumerate((before, later)):
            db.add(Forecast(ticker=ticker, as_of=day, created_at=created, evidence_id=source.id,
                            assumptions={"revision": i}, projections={}, outcome={"leak": 1}))
        db.add(Financial(ticker=ticker, period="Q3 FY2026", period_end_date=date(2026, 9, 30),
                         filed_date=date(2026, 10, 28), as_of=day))
        db.add(Financial(ticker=ticker, period="Q4 FY2026", period_end_date=day,
                         filed_date=day + timedelta(days=1), as_of=day))
    for ticker in ("NOW", "SPY"):
        for i in (-3, 0, 1):
            db.add(DailyPrice(ticker=ticker, date=day + timedelta(days=i), close=100 + i,
                              adj_close=90, open=90, low=80, high=110, volume=10))
    run = AssessmentRun(id="run", ticker="NOW", origin="company_pipeline", as_of=day,
                        event_at=before, recorded_at=before, evidence_id=source.id)
    db.add(run)
    await db.flush()
    for author, recorded in (("house", before), ("opus", later)):
        db.add(AssessmentReport(id=author, run_id="run", author=author, attempt=1,
                                event_at=before, recorded_at=recorded, status="published",
                                evidence_id=source.id, body={"targets": [{"usd": 123}]}))
    await db.commit()
    db.expunge_all()
    async with db.begin():
        data = await capture_baseline(db, cutoff)
        assert await db.scalar(text("SHOW transaction_read_only")) == "on"
        assert not db.new and not db.dirty and not db.deleted
    assert set(data["issuers"]) == set(TICKERS)
    assert data["benchmark"]["close"] == 100
    assert data["flex"]["comparison"]["status"] == "unavailable"
    for issuer in data["issuers"].values():
        assert issuer["forecast"]["assumptions"]["revision"] == 0
        assert "outcome" not in issuer["forecast"]
        assert len(issuer["financials"]) == 1
    now = data["issuers"]["NOW"]
    assert now["house"]["valuation"]["price_target"] == 123
    shares = now["shares"]["weighted_average"]
    assert shares["basic"] == 1_034_942_000
    assert shares["diluted"] == 1_043_011_000
    assert data["issuers"]["MU"]["shares"]["weighted_average"] is None
    assert "opus" not in now["reports"]
    assert now["quote"]["date"] == str(day)
    assert data["mode"] == "reconstructed"
    json.dumps(data, allow_nan=False)
    db.expunge_all()
    async with db.begin():
        early = await capture_baseline(db, before)
        assert early["benchmark"]["close"] == 97
    # A versioned forecast with a mismatched content digest is quarantined
    # without blocking capture for the other issuers.
    db.add(Forecast(ticker="NOW", as_of=day, created_at=cutoff, evidence_id=source.id,
                    content_sha256="0" * 64, assumptions={}, projections={}))
    await db.commit()
    db.expunge_all()
    async with db.begin():
        bad = (await capture_baseline(db, cutoff))["issuers"]
        assert bad["NOW"]["forecast"] is None
        assert any("sealed inputs" in issue for issue in bad["NOW"]["issues"])
        assert bad["AMZN"]["forecast"] is not None
    with pytest.raises(ValueError, match="timezone"):
        await capture_baseline(db, cutoff.replace(tzinfo=None))
