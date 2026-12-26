"""A failed generic currency conversion is never a verified USD statement."""
from datetime import date, datetime, timedelta, timezone
import json
from uuid import uuid4

from app.accountability.store import save_evidence
from app.earnings_watch import earnings_alerts
from app.ingestion.pipeline import IngestionResult
from app.ingestion.reference_fx import save_observation
from app.models.accountability import ResearchEvidence
from app.models.analysis import AnalysisReport
from app.models.assessment import AssessmentReport, AssessmentRun
from app.models.financial import Financial
from app.models.price import DailyPrice
from app.models.stock import Stock
from app.monitoring import record_check, monitoring_summary
from app.valuation_model import routes, specialist, specialist_pricing

NOW = datetime(2026, 12, 26, 14, tzinfo=timezone.utc)
DAY = date(2026, 12, 24)
Q3 = date(2026, 9, 30)
REFUSAL = "financials: Quarterly statement currency EUR requires a verified USD basis."
ROUTE = {"profile": "equipment", "reporting_currency": "EUR", "driver": "Replacement cycle"}


async def inputs(db, tmp_path, monkeypatch):
    monkeypatch.setitem(specialist_pricing.MODELS, "ASML", specialist_pricing.ASML_V2)
    db.add_all([Stock(ticker="ASML", name="Issuer"),
                DailyPrice(ticker="ASML", date=DAY, close=100., open=99., high=101., low=98.,
                           volume=1000, adj_close=100.),
                Financial(ticker="ASML", period="Q3", period_end_date=Q3, net_income=100.),
                AnalysisReport(ticker="ASML", agent_type="earnings", run_date=date(2026, 8, 1),
                               input_fingerprint={"financials": "2026-06-30"}, report={})])
    await db.commit()
    monkeypatch.setattr(routes, "CONFIG", tmp_path / "routes.json")
    monkeypatch.setattr(specialist, "ROOT", tmp_path)
    routes.CONFIG.write_text(json.dumps({"ASML": ROUTE}))
    source = "https://example.com/issuer"
    observations = dict(ticker="ASML", captured="2026-12-12", price_date="2026-12-11", kind="foreign",
                        currency="EUR", ordinary_per_listing=1., listing_source=source, fx_source=source,
                        fx_date="2026-12-11", usd_per_local=1.1, eps_basis="basic",
                        quarters=[dict(end=day, reported="2026-11-01", source=source, eps=2.)
                                  for day in ("2025-12-31", "2026-03-31", "2026-06-30", str(Q3))])
    scenarios = {key: dict(sales_growth=.1, earnings_growth=.03, reinvestment_return=.15,
                           discount=.1, fx_change=0.) for key in ("bear", "base", "bull")}
    plan = dict(ticker="ASML", captured="2026-12-13", review_by="2027-01-01", period=str(Q3),
                rationale="Test an upside and downside hypothesis for a synthetic company.",
                kind="foreign", currency="EUR", sales_m=[100.]*4, profit_m=[20.]*4, annual_range_m=[400.,420.],
                final_quarter_range_m=[95.,110.], historical_margins=[.15,.25,.20,.23,.17], history_source=source,
                growth=.03, terminal_return=.15, years=5, scenarios=scenarios)
    (tmp_path / "ASML.json").write_text(json.dumps(observations))
    (tmp_path / "ASML.outlook.json").write_text(json.dumps(plan))


def ecb(folder, day=DAY):
    xml = (f'<root xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">'
           f'<Cube><Cube time="{day}"><Cube currency="USD" rate="1.1"/></Cube></Cube></root>')
    save_observation(folder, day, xml, NOW)


async def test_foreign_inputs_need_the_exact_day_and_only_supersede_currency_refusals(db, tmp_path, monkeypatch):
    await inputs(db, tmp_path, monkeypatch)
    result = IngestionResult("ASML", prices=10, financials=0, valuation=True, errors=[REFUSAL])
    ecb(tmp_path, DAY - timedelta(days=1))

    async def run(i):
        return await record_check(db, f"euro-{i}", "ASML", result, checked=NOW + timedelta(minutes=i))

    assert (await run(0))["status"] == "blocked"
    ecb(tmp_path)
    verified = await run(1)
    assert verified["status"] == "degraded", verified["reason"]
    assert verified["feeds"]["financials"]["state"] == "currency"
    assert not verified["feeds"]["financials"]["required"]
    assert verified["feeds"]["eur_statements"]["fx_date"] == str(DAY)
    assert verified["period"] == str(Q3)
    snap = (await db.get(ResearchEvidence, verified["observation_id"])).payload
    assert snap["foreign_inputs"]["period"] == str(Q3)
    assert snap["financials"] == []
    for i, msg in enumerate(["financials: conflict", "prices: outage", "Exchange rate unavailable.",
                             "SEC earnings release lookup: failed"], 2):
        result.errors = [msg, REFUSAL]
        check = await run(i)
        assert check["status"] == "blocked" and check["observation_id"] == verified["observation_id"]
    result.errors = [REFUSAL]
    result.prices = 0
    assert (await run(6))["status"] == "blocked"
    result.prices = 10
    db.add(Financial(ticker="ASML", period="newer", period_end_date=date(2026, 10, 31)))
    await db.flush()
    assert (await run(7))["status"] == "blocked"


async def test_verified_publication_covers_specialist_quarter_only(db, tmp_path, monkeypatch):
    await inputs(db, tmp_path, monkeypatch)
    ecb(tmp_path)
    model = await specialist_pricing.build(db, "ASML", ROUTE, at=NOW.date(), quote_day=DAY, close=100.)
    assert (await earnings_alerts(db, ["ASML"]))[0]["stale"]
    evidence = await save_evidence(db, {"valuation": {"method": {"specialist_model": model}}})
    run = AssessmentRun(id=str(uuid4()), ticker="ASML", event_at=NOW, as_of=NOW.date(),
                        origin="company_pipeline", evidence_id=evidence.id)
    db.add(run)
    await db.flush()
    db.add(AssessmentReport(id=str(uuid4()), run_id=run.id, status="published", author="house", event_at=NOW,
                            body={"status": "ready", "specialist_id": specialist_pricing.digest(model),
                                  "specialist_basis": model["basis"], "reconciliation": {"findings": []}},
                            evidence_id=evidence.id, attempt=1))
    await db.commit()
    current = (await monitoring_summary(db, ["ASML"], now=NOW))["tickers"]["ASML"]["earnings"]
    assert not current["stale"] and current["analyzed_period"] == str(Q3)
    db.add(Financial(ticker="ASML", period="Q4", period_end_date=date(2026, 12, 31)))
    await db.flush()
    assert (await earnings_alerts(db, ["ASML"]))[0]["stale"]
