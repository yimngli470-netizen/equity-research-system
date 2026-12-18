"""Append-only comparison receipts. No decision reads or consumes these opinions."""

from __future__ import annotations

import json
import logging
import math
from datetime import date
from zoneinfo import ZoneInfo

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select

from app.accountability.contracts import digest
from app.accountability.store import lock, save_evidence, utcnow
from app.forecast.model import _add_months
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentReport, AssessmentRun
from app.models.financial import Financial
from app.models.forecast import Forecast
from app.models.portfolio import PortfolioPosition
from app.models.price import DailyPrice
from app.models.price_target import PriceTarget
from app.models.stock import Stock
from app.valuation_model.economics import MODEL_VERSION
from app.valuation_model.routes import route_for
from app.valuation_model.specialist import specialist_check
from app.valuation_model.target import scenario_summary

from .analysis import POLICY, VERSION, decision, diagnostic, operating, reprice
from .capital import CASES, positive, require
from .loaders import load_bundle, model_bundle

NY = ZoneInfo("America/New_York")
logger = logging.getLogger(__name__)
SECTORS = {
    "Technology": "XLK",
    "Industrials": "XLI",
    "Financial Services": "XLF",
    "Energy": "XLE",
    "Real Estate": "XLRE",
    "Utilities": "XLU",
    "Communication Services": "XLC",
    "Basic Materials": "XLB",
    "Healthcare": "XLV",
    "Consumer Defensive": "XLP",
    "Consumer Cyclical": "XLY",
}
INVALID = (KeyError, ValueError, AttributeError, ArithmeticError, IndexError, TypeError, OSError)


def versioned():
    return select(ResearchEvidence).where(ResearchEvidence.payload["kind"].astext == VERSION)


def bind_model(pt, forecast, body, latest, report_day):
    """Require the exact valuation reviewed by this analyst, including unweighted challenges."""
    m = pt.method
    packet = m["scenario_packet"]
    require(
        "valuation_day" in body
        and "scenarios" in body
        and pt.as_of == report_day
        and body["valuation_day"] == str(report_day)
        and str(latest) == m["financial_end"]
        and pt.horizon_months == 12
        and m["version"] == MODEL_VERSION
        and m["earnings_basis"] in ("GAAP", "normalized mid-cycle")
        and body["status"] == m["status"]
        and m["status"] in ("ready", "review_required")
        and body["price_date"] == packet["price_date"] == m["price_date"]
        and 0 <= (report_day - date.fromisoformat(m["price_date"])).days <= 7
        and packet["target_date"] == m["target_date"] == str(_add_months(report_day, 12))
        and packet["price"] == pt.price_at == body["price_at"]
        and packet["forecast_id"] == body["forecast_id"] == forecast.id
        and body["scenarios"] == scenario_summary(pt.scenarios)
        and body["probabilities"] == pt.probabilities
        and {k: v for k, v in (body.get("method_disagreement") or {}).items() if k != "check"}
        == (m.get("disagreement") or {}),
        "Review does not match the saved valuation.",
    )
    if m["status"] == "ready":
        require(
            body["targets"] == [{"date": m["target_date"], "usd": pt.price_target}]
            and positive(pt.price_target)
            and pt.probabilities.get("source") == "judge"
            and math.isclose(
                pt.price_target,
                sum(pt.scenarios[n]["blended"] * pt.probabilities[n] for n in CASES),
                abs_tol=0.00501,
            ),
            "Target or weights changed.",
        )
    for n in CASES:
        case = pt.scenarios[n]
        line = packet["cases"][n]
        require(
            line["target"] == case["blended"]
            and line["dcf_target"] == case["dcf"]["price_at_horizon"]
            and line["multiple_target"] == case.get("multiple_value")
            and line["forward_gaap_eps"] == round(case["eps_at_horizon"], 4),
            "Scenario evidence changed.",
        )
    return True


def compare_ordinary(pt, forecast, report, latest, day, report_day, position):
    b = report.body
    bind_model(pt, forecast, b, latest, report_day)
    gap = diagnostic(pt, b)
    windows = reprice(pt)
    findings = b["reconciliation"]["findings"]
    disputed = bool(pt.method.get("disagreement"))
    checks = [
        f["code"]
        for f in findings
        if f["level"] in ("block", "existing") and f["code"] != "method_review"
    ]
    prior = (report.verdict or "").upper().replace("_", " ")
    reviewed = (
        b["status"] == "ready"
        and not checks
        and bool(b.get("judge_leaning"))
        and report_day == day
        and prior in ("BUY", "STRONG BUY", "HOLD", "REDUCE", "SELL", "STRONG SELL")
    )
    # A disagreement remains visible and prevents entry, but does not invalidate
    # a numeric forecast if the only issue is the competing valuation method.
    priced = b["status"] == "ready" and not checks and report_day == day
    action = decision(
        gap,
        windows,
        original=report.verdict,
        reviewed=reviewed,
        disputed=disputed,
        held=position is not None,
        weight=position.estimated_weight if position else None,
    )
    if report_day != day:
        status = "Historical"
    elif not priced:
        status = "Diagnostic"
    else:
        status = "Forecast test"
    return {
        "status": status,
        "gap": gap,
        "windows": windows,
        "decision": action,
        "disputed": disputed,
        "forecast_test": priced,
        "decision_test": reviewed and not disputed,
        "checks": sorted(set(checks)),
        "official": pt.price_target if pt.method["status"] == "ready" else None,
        "title": (
            "Primary value retained. Entry deferred." if disputed else "Conditional price comparison"
        )
        if priced
        else "No new actionable opinion.",
        "reason": (b.get("gap_review") or {}).get("resolution_test")
        or gap["test"]
        or "Check the next filing against the recorded business assumptions.",
    }


async def _latest(db, model, ticker, day):
    return await db.scalar(
        select(model).where(model.ticker == ticker, model.as_of == day).order_by(model.id.desc()).limit(1)
    )


async def build(db, ticker, now, *, report=None, run=None, technical=False):
    day = now.astimezone(NY).date()
    route = route_for(ticker) or {}
    position = await db.scalar(select(PortfolioPosition).where(PortfolioPosition.ticker == ticker))
    sector = await db.scalar(select(Stock.sector).where(Stock.ticker == ticker))
    if not run:
        run = await db.scalar(
            select(AssessmentRun)
            .where(
                AssessmentRun.ticker == ticker,
                AssessmentRun.origin.in_(["batch_pipeline", "company_pipeline"]),
                AssessmentRun.as_of <= day,
                AssessmentRun.recorded_at <= now,
            )
            .order_by(AssessmentRun.recorded_at.desc(), AssessmentRun.id.desc())
            .limit(1)
        )
        if run:
            report = await db.scalar(
                select(AssessmentReport)
                .where(
                    AssessmentReport.run_id == run.id,
                    AssessmentReport.author == "house",
                    AssessmentReport.recorded_at <= now,
                )
                .order_by(AssessmentReport.attempt.desc())
                .limit(1)
            )
    st = (
        await db.scalars(
            select(Financial)
            .where(
                Financial.ticker == ticker,
                Financial.source == "edgar",
                Financial.period_end_date <= Financial.filed_date,
                Financial.filed_date <= day,
            )
            .order_by(Financial.period_end_date.desc())
            .limit(4)
        )
    ).all()
    statements = [
        {
            "end": str(r.period_end_date),
            "filed": str(r.filed_date),
            "revenue": r.revenue,
            "net_income": r.net_income,
            "operating_income": r.operating_income,
            "eps": r.eps,
            "free_cash_flow": r.free_cash_flow,
            "shares_outstanding": r.shares_outstanding,
        }
        for r in st
    ]
    body = report.body if report and report.status == "published" else {}
    f = await db.get(Forecast, body["forecast_id"]) if body.get("forecast_id") else None
    if f and (f.ticker != ticker or f.as_of > run.as_of):
        f = None
    forecast = (
        {
            "as_of": str(f.as_of),
            "digest": f.content_sha256,
            "projections": f.projections,
            "scenarios": (f.assumptions or {}).get("scenarios"),
        }
        if f
        else None
    )
    result = {
        "ticker": ticker,
        "day": str(day),
        "status": "Abstained",
        "forecast_test": False,
        "decision_test": False,
        "technical": technical,
        "held": position is not None,
        "sector": SECTORS.get(sector),
        "run": run.id if run else None,
        "author_day": str(run.as_of) if run else None,
        "report_id": report.id if report else None,
        "reference": None,
        "price_day": None,
        "title": "No matching house report",
        "reason": "Await the next house run. Historical baselines are separate.",
    }
    inputs = {
        "route": route,
        "statements": statements,
        "report_evidence": report.evidence_id if report else None,
        "forecast_id": f.id if f else None,
        "forecast_sha": f.content_sha256 if f else None,
        "weight": position.estimated_weight if position else None,
    }
    profile = route.get("profile")
    if profile not in ("bank", "fund", "reit", "utility") and not route.get("reporting_currency"):
        try:
            require(0 <= (day - st[0].period_end_date).days <= 150, "Stale reporting period.")
            result["business"] = operating(
                statements, f.projections if f and (day - f.as_of).days <= 35 else None
            )
        except INVALID:
            result["business_issue"] = "Refresh or reconcile quarterly operations."
    # A current quote is never allowed to replace a prior analyst's reference.
    if report and report.status == "failed":
        result.update(
            title="House run failed", reason="Keep this attempt. A new successful run is required."
        )
    elif body:
        result.update(
            title="Valuation unavailable",
            reason=str(
                next(iter(body.get("issues") or []), "Check the filing dates and the latest forecast.")
            )[:280],
            price_day=body.get("price_date"),
            reference=body.get("price_at"),
        )
    if body and not body.get("reconciliation"):
        result.update(
            status="Historical",
            title="Earlier report without reconciliation",
            reason="Wait for the scheduled refresh. No new decision or target is inferred.",
        )
    try:
        bundle = load_bundle(ticker, day, profile)
        if bundle:
            doc, terms = bundle
            extra = model_bundle(bundle, forecast, statements)
            inputs["specialist"] = {"document": doc.model_dump(mode="json"), "terms": terms}
            if forecast:
                inputs["funding_projection"] = forecast
            result.update(
                status="Specialist" if "scenarios" in extra else "Funding",
                capital=extra,
                title=extra["title"],
                reason=extra["limit"],
                reference=extra["reference"],
                price_day=extra["price_day"],
            )
            if extra.get("scenarios"):
                result["windows"] = [
                    {
                        "months": m,
                        "due": str(_add_months(day, m)),
                        "flat": extra["reference"],
                        "prices": {n: c["year" + str(m // 12)] for n, c in extra["scenarios"].items()},
                    }
                    for m in POLICY["horizons"]
                ]
            return result, inputs
        if profile in ("bank", "fund", "utility", "reit") or route.get("reporting_currency"):
            check = await specialist_check(db, ticker, route, today=day)
            trial = (check or {}).get("outlook")
            if trial:
                inputs["specialist"] = trial
                result.update(
                    title=trial["model"],
                    status="Historical" if trial["historical"] else "Specialist",
                    reason=trial["rationale"],
                    legacy_trial={n: v["price"] for n, v in trial["cases"].items()},
                    legacy_date=trial["as_of"],
                    legacy_due=trial["through"],
                    reference=None,
                    price_day=None,
                )
            return result, inputs
        if (
            not body.get("reconciliation")
            or not f
            or body.get("status") not in ("ready", "review_required")
        ):
            return result, inputs
        require(
            st
            and (day - st[0].period_end_date).days <= 150
            and result.get("business")
            and result["business"]["origin"] == "Saved projection",
            "Business forecast needs refresh.",
        )
        pt = await _latest(db, PriceTarget, ticker, run.as_of)
        details = compare_ordinary(pt, f, report, st[0].period_end_date, day, run.as_of, position)
        anchor = await db.scalar(
            select(DailyPrice.close).where(
                DailyPrice.ticker == ticker, DailyPrice.date == date.fromisoformat(result["price_day"])
            )
        )
        require(
            positive(anchor) and math.isclose(pt.price_at, anchor, abs_tol=0.005),
            "Quote or share basis changed.",
        )
        inputs["valuation"] = {
            "id": pt.id,
            "method": pt.method,
            "scenarios": pt.scenarios,
            "probabilities": pt.probabilities,
            "official": pt.price_target,
        }
        result.update(details)
        if details["forecast_test"]:
            result["earnings_path"] = [
                {"end": q["end_approx"], "income": q["net_income"], "shares": q["shares"]}
                for q in pt.scenarios["base"]["funded_quarters"]
            ]
    except INVALID as exc:
        logger.info("House comparison withheld for %s (%s)", ticker, exc)
        result.update(
            title="Inputs need review",
            reason=str(exc)
            if type(exc) is ValueError and str(exc).endswith(".")
            else "Check the dated calculation and currency basis.",
        )
    return result, inputs


async def register(db, ticker, *, report=None, run=None, technical=False, initial=False):
    key = "opening:" + ticker if initial else "report:" + report.id
    await lock(db, VERSION + ":" + key)
    existing = await db.scalar(versioned().where(ResearchEvidence.payload["key"].astext == key))
    if existing:
        return existing
    now = utcnow()
    result, inputs = await build(db, ticker, now, report=report, run=run, technical=technical)
    # A reader can verify the same source cut without querying mutable forecasts.
    if result.get("report_id"):
        source = report or await db.get(AssessmentReport, result["report_id"])
        inputs["house"] = {
            "body": source.body,
            "verdict": source.verdict,
            "status": source.status,
            "recorded_at": source.recorded_at.isoformat(),
        }
    evidence = await save_evidence(
        db, jsonable_encoder({"kind": VERSION + "-inputs", "snapshot": inputs})
    )
    return await save_evidence(
        db,
        jsonable_encoder(
            {
                "kind": VERSION,
                "key": key,
                "policy": POLICY,
                "at": now.isoformat(),
                "inputs": evidence.id,
                "result": result,
            }
        ),
    )


async def capture_after_report(db, run_id, row):
    try:
        async with db.begin_nested():
            run = await db.get(AssessmentRun, run_id)
            if not run or run.origin not in ("company_pipeline", "batch_pipeline"):
                return
            opening = await get_opening(db)
            study = opening.payload["technical"] if opening else []
            await register(db, run.ticker, report=row, run=run, technical=run.ticker in study)
    except Exception:
        # Research must never roll back an actual opinion. This log identifies
        # missing receipts without silently pretending an attempt was scored.
        logger.exception("Comparison not recorded for report %s", row.id)


async def universe(db):
    from app.pipeline.technical_coverage import MANIFEST

    rules = json.loads(MANIFEST.read_text())["rules"]
    require(
        rules["id"] == "technical-010" and len(rules["universe"]) == 23,
        "Unexpected technical registration.",
    )
    study = set(rules["universe"])
    return study | set(await db.scalars(select(PortfolioPosition.ticker))), study


async def get_opening(db):
    return await db.scalar(
        select(ResearchEvidence).where(ResearchEvidence.payload["kind"].astext == VERSION + "-opening")
    )


async def start(db):
    """One atomic inception cohort, including missing and failed observations."""
    await lock(db, VERSION + "-opening")
    existing = await get_opening(db)
    if existing:
        require(
            digest(existing.payload) == existing.id and existing.payload["policy"] == POLICY,
            "Opening registration changed.",
        )
        return existing
    names, study = await universe(db)
    started = utcnow()
    receipts = {}
    for ticker in sorted(names):
        r = await register(db, ticker, technical=ticker in study, initial=True)
        require(
            r.payload["result"]["day"] == str(started.astimezone(NY).date()),
            "Registration crossed the market day boundary.",
        )
        receipts[ticker] = r.id
    return await save_evidence(
        db,
        {
            "kind": VERSION + "-opening",
            "at": started.isoformat(),
            "policy": POLICY,
            "technical": sorted(study),
            "receipts": receipts,
        },
    )


async def benchmark_symbols(db):
    values = ResearchEvidence.payload["result"]["sector"].astext
    sectors = await db.scalars(
        select(values)
        .where(
            ResearchEvidence.payload["kind"].astext == VERSION,
            ResearchEvidence.payload["result"]["decision_test"].astext == "true",
        )
        .distinct()
    )
    return set(sectors) & set(SECTORS.values())
