"""A new explicit request gets its own run even when its starting evidence is identical."""
from datetime import date, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from fastapi.encoders import jsonable_encoder
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import defer

from app.accountability.store import lock, save_evidence, utcnow
from app.assessments.decision_history import for_row, receipts, register_publication, register_request
from app.backtest.panel import REPORTING_LAG_DAYS
from app.decision.presentation import house_view
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentReport, AssessmentRun
from app.models.financial import Financial
from app.models.price import DailyPrice
from app.models.stock import Stock

NY = ZoneInfo("America/New_York")
# Before this date, explicit runs requested only independent reports.
LINKED_HOUSE_SINCE = date(2026, 12, 11)
FINANCIAL_FIELDS = ("period", "period_end_date", "filed_date", "source", "source_url", "as_of",
                    "revenue", "gross_profit", "operating_income", "net_income", "eps",
                    "operating_cash_flow", "free_cash_flow", "stock_based_comp", "buybacks",
                    "total_assets", "total_debt", "total_equity", "cash_and_equivalents", "shares_outstanding")


async def starting_evidence(db, stock, day):
    quarters = (await db.scalars(select(Financial).where(
        Financial.ticker == stock.ticker, Financial.period_end_date <= day,
        or_(Financial.filed_date <= day, and_(Financial.filed_date.is_(None),
            or_(Financial.as_of <= day, Financial.period_end_date <= day - timedelta(days=REPORTING_LAG_DAYS)))),
        or_(Financial.as_of.is_(None), Financial.as_of <= day)
    ).order_by(Financial.period_end_date.desc()).limit(12))).all()
    # This table has no intraday settlement flag. Use the prior completed date as a dated reference.
    close = await db.scalar(select(DailyPrice).where(DailyPrice.ticker == stock.ticker,
        DailyPrice.date < day, DailyPrice.close > 0, DailyPrice.volume > 0).order_by(DailyPrice.date.desc()).limit(1))
    from app.ingestion.earnings_disclosures import earnings_evidence
    disclosures = await earnings_evidence(db, stock.ticker, day)
    return jsonable_encoder({
        **({"issuer_disclosures": disclosures} if disclosures else {}),
        "format": "company-starting-evidence-v1",
        "company": {key: getattr(stock, key) for key in ("ticker", "name", "industry", "sector")},
        "financials": [{key: getattr(row, key) for key in FINANCIAL_FIELDS} for row in quarters],
        "prior_daily_close": {"date": close.date, "price": close.close} if close else None,
    })


# The scope belongs to the immutable starting receipt. Legacy batches always
# requested both independents. Never reclassify a run after a position changes.
HOUSE_ONLY = "technical_house_only_v1"
MANUAL_HOUSE = "manual_house_refresh_v1"
HOUSE_SCOPES = (HOUSE_ONLY, MANUAL_HOUSE)


def requested_authors(facts):
    return ("house",) if facts.get("coverage_mode") in HOUSE_SCOPES else ("house", "opus", "astra")


async def house_only_ids(db, ids):
    if not ids:
        return set()
    return set(await db.scalars(select(AssessmentRun.id)
        .join(ResearchEvidence, AssessmentRun.evidence_id == ResearchEvidence.id)
        .where(AssessmentRun.id.in_(ids), ResearchEvidence.payload["coverage_mode"].astext.in_(HOUSE_SCOPES))))


async def begin_run(db, ticker: str, request_id: UUID, origin="company_pipeline", *, house_only=False, house_refresh=False):
    """The caller allocates one UUID per click/ticker and preserves it for transport retries."""
    if origin not in {"company_pipeline", "batch_pipeline"}:
        raise ValueError("Unknown explicit assessment origin")
    key, ticker = str(request_id), ticker.strip().upper()
    await lock(db, "assessment-run:" + key)
    if house_refresh and (origin != "company_pipeline" or house_only):
        raise ValueError("Manual House refresh requires a single company")
    if house_only and origin != "batch_pipeline":
        raise ValueError("Single-company research requires independent assessments")
    old = await db.get(AssessmentRun, key)
    if old:
        if (old.ticker, old.origin) != (ticker, origin):
            raise ValueError("Request id already belongs to another assessment run")
        if (house_only or house_refresh) != (key in await house_only_ids(db, [key])):
            raise ValueError("Assessment scope cannot change during a retry")
        return old
    if house_only:
        from app.models.portfolio import PortfolioPosition
        if await db.scalar(select(PortfolioPosition.ticker).where(PortfolioPosition.ticker == ticker)):
            raise ValueError("Holding excluded from technical coverage")
    stock = await db.get(Stock, ticker)
    if not stock:
        raise ValueError("Unknown company")
    now = utcnow()
    day = now.astimezone(NY).date()
    facts = await starting_evidence(db, stock, day)
    if house_only or house_refresh:
        facts["coverage_mode"] = MANUAL_HOUSE if house_refresh else HOUSE_ONLY
    else:
        # This snapshot is retained for House research and later comparisons only.
        from app.assessments.research import INPUT_POLICY
        facts["independent_inputs"] = INPUT_POLICY
    evidence = await save_evidence(db, facts)
    row = AssessmentRun(id=key, ticker=ticker, origin=origin, event_at=now, as_of=day, evidence_id=evidence.id)
    db.add(row)
    await db.flush()
    await register_request(db, row)
    return row


async def record_report(db, run_id, author, *, status, model, verdict, event_at, body, evidence, attempt=1):
    """One publication per author and run. Failed attempts remain available alongside any later success."""
    if event_at.utcoffset() is None:
        raise ValueError("Assessment timestamps require a timezone")
    if status == "published" and not body:
        raise ValueError("A published assessment needs its original report")
    if status == "failed" and (not body.get("error") or verdict is not None):
        raise ValueError("A failed attempt needs an error and cannot carry a verdict")
    await lock(db, f"assessment-report:{run_id}:{author}")
    if author in ("opus", "astra") and str(run_id) in await house_only_ids(db, [str(run_id)]):
        raise ValueError("Independent assessment was not requested")
    source = await save_evidence(db, evidence)
    values = dict(status=status, model=model, verdict=verdict, event_at=event_at, body=body, evidence_id=source.id)
    previous = (await db.scalars(select(AssessmentReport).where(
        AssessmentReport.run_id == run_id, AssessmentReport.author == author)
        .order_by(AssessmentReport.attempt.desc()))).all()
    for old in previous:
        if old.attempt == attempt:
            if any(getattr(old, k) != v for k, v in values.items()):
                raise ValueError("Attempt already recorded with different content")
            return old
    if previous and previous[0].status == "published":
        raise ValueError("This author has already published for this run")
    if attempt != (previous[0].attempt + 1 if previous else 1):
        raise ValueError("Attempt sequence is incomplete")
    row = AssessmentReport(id=str(uuid4()), run_id=run_id, author=author, attempt=attempt, **values)
    db.add(row)
    await db.flush()
    await register_publication(db, row)
    if author == "house":
        from app.house_review.registry import capture_after_report

        await capture_after_report(db, run_id, row)
    return row


def run_info(run):
    return {k: getattr(run, k) for k in ("id", "ticker", "origin", "as_of", "event_at", "recorded_at", "evidence_id")}


def report_info(row):
    return {k: getattr(row, k) for k in ("id", "author", "attempt", "status", "model", "verdict",
                                        "event_at", "recorded_at", "evidence_id")}


async def list_history(db, ticker, limit, offset):
    runs = (await db.scalars(select(AssessmentRun).where(AssessmentRun.ticker == ticker)
        .order_by(AssessmentRun.event_at.desc(), AssessmentRun.id.desc()).offset(offset).limit(limit))).all()
    results = {r.id: {**run_info(r), "reports": []} for r in runs}
    for key in await house_only_ids(db, list(results)):
        results[key]["house_only"] = True
    if results:
        rows = await db.scalars(select(AssessmentReport).options(defer(AssessmentReport.body)).where(AssessmentReport.run_id.in_(list(results)))
            .order_by(AssessmentReport.event_at, AssessmentReport.id))
        for row in rows:
            results[row.run_id]["reports"].append(report_info(row))
    return list(results.values())


async def read_run(db, ticker, key):
    run = await db.get(AssessmentRun, key)
    if not run or run.ticker != ticker:
        return None
    rows = (await db.scalars(select(AssessmentReport).where(AssessmentReport.run_id == key)
                             .order_by(AssessmentReport.event_at, AssessmentReport.id))).all()
    from app.assessments.differences import differences
    result = {**run_info(run), "evidence": (await db.get(ResearchEvidence, run.evidence_id)).payload,
            "reports": [{**report_info(r), "body": r.body,
                         "house_view": house_view(r.verdict, r.body.get("judge_leaning"),
                                                  r.body.get("report_markdown"))
                         if r.author == "house" and r.status == "published" else None}
                        for r in rows]}
    result["house_only"] = result["evidence"].get("coverage_mode") in HOUSE_SCOPES
    # Read the issued entry decision rather than inferring permission from the
    # rating or a price. The archived report body is returned verbatim.
    published = {r.author: r for r in rows if r.status == "published"}
    if "house" in published and run.origin != "archived_vintage":
        from app.assessments.performance import distribution_review, issued_forecast
        house = published["house"]
        detail = next(r for r in result["reports"] if r["id"] == house.id)
        _, publications = await receipts(db, [key])
        decision = for_row(publications.get(house.id))
        if decision and detail["house_view"]:
            detail["house_view"]["entry"] = decision["entry"]
        if (forecast := issued_forecast(house)) and not distribution_review(published):
            detail["conditional_forecast"] = forecast
    from app.valuation_model.notice import valuation_notice
    for report in result["reports"]:
        if report["author"] == "house" and report["status"] == "published" and not report["body"].get("targets"):
            # The dated analyst record is immutable. Derive the display fields from its own evidence.
            saved = (await db.get(ResearchEvidence, report["evidence_id"])).payload
            method = (saved.get("valuation") or {}).get("method") or report["body"]
            report["valuation_notice"] = valuation_notice(method, saved.get("judge"))
    reference = (result["evidence"].get("prior_daily_close") or {}).get("price")
    result["differences"] = differences(result["reports"], reference) if run.origin != "archived_vintage" else []
    return result


async def author_statuses(db, run_ids):
    """Small status reads for both a single pipeline and a watchlist batch."""
    results = {key: {"opus": "pending", "astra": "pending"} for key in run_ids}
    for key in await house_only_ids(db, list(results)):
        results[key] = {"opus": "not_requested", "astra": "not_requested"}
    if results:
        rows = await db.execute(select(AssessmentReport.run_id, AssessmentReport.author, AssessmentReport.status)
            .where(AssessmentReport.run_id.in_(list(results)), AssessmentReport.author.in_(("opus", "astra")))
            .order_by(AssessmentReport.attempt))
        for key, author, status in rows:
            results[key][author] = status
    return results
