"""Read the independent research archive by company, run and original report."""
from datetime import date, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.assessments.history import author_statuses, begin_run, list_history, read_run, report_info, run_info
from app.database import async_session, get_db
from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentReport, AssessmentRun

router = APIRouter(prefix="/api/independent-assessments", tags=["independent-assessments"])


class ReportSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    author: str
    attempt: int
    status: str
    model: str | None
    verdict: str | None
    event_at: datetime
    recorded_at: datetime
    evidence_id: str


class ReportDetail(ReportSummary):
    body: dict
    conditional_forecast: dict | None = None
    valuation_notice: dict | None = None
    house_view: dict[str, str | None] | None = None


class RunSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    ticker: str
    origin: str
    house_only: bool = False
    as_of: date
    event_at: datetime
    recorded_at: datetime
    evidence_id: str
    reports: list[ReportSummary]


class RunDetail(RunSummary):
    evidence: dict
    differences: list[str]
    reports: list[ReportDetail]


@router.get("/{ticker}/runs", response_model=list[RunSummary])
async def history(ticker: str, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
                  db: AsyncSession = Depends(get_db)):
    return await list_history(db, ticker.upper(), limit, offset)


@router.get("/{ticker}/runs/{run_id}", response_model=RunDetail)
async def run(ticker: str, run_id: UUID, db: AsyncSession = Depends(get_db)):
    result = await read_run(db, ticker.upper(), str(run_id))
    if result is None:
        raise HTTPException(404, "Assessment run not found for this company")
    return result


@router.get("/{ticker}/runs/{run_id}/reconciliation")
async def reconciliation(ticker: str, run_id: UUID, db: AsyncSession = Depends(get_db)):
    """Read-only recalculation using the chosen vintage's own evidence."""
    from app.reconciliation.service import replay_run
    item = await db.get(AssessmentRun, str(run_id))
    if not item or item.ticker != ticker.upper() or item.origin == "archived_vintage":
        raise HTTPException(404, "Pipeline run not found for this company")
    return await replay_run(db, item)


@router.get("/{ticker}/runs/{run_id}/reports/{report_id}/evidence", response_model=dict)
async def report_evidence(ticker: str, run_id: UUID, report_id: UUID, db: AsyncSession = Depends(get_db)):
    source = await db.scalar(select(ResearchEvidence.payload).select_from(AssessmentRun)
        .join(AssessmentReport, AssessmentReport.run_id == AssessmentRun.id)
        .join(ResearchEvidence, ResearchEvidence.id == AssessmentReport.evidence_id)
        .where(AssessmentRun.ticker == ticker.upper(), AssessmentRun.id == str(run_id), AssessmentReport.id == str(report_id)))
    if source is None:
        raise HTTPException(404, "Assessment report not found for this company and run")
    return source

class AssessmentRequest(BaseModel):
    request_id: UUID


@router.post("/{ticker}/runs", response_model=RunSummary, status_code=202)
async def start(ticker: str, request: AssessmentRequest, db: AsyncSession = Depends(get_db)):
    try:
        row = await begin_run(db, ticker, request.request_id)
    except ValueError as exc:
        raise HTTPException(404 if str(exc) == "Unknown company" else 409, str(exc)) from exc
    await db.commit()
    reports = await db.scalars(select(AssessmentReport).where(AssessmentReport.run_id == row.id)
                               .order_by(AssessmentReport.event_at, AssessmentReport.id))
    return {**run_info(row), "reports": [report_info(r) for r in reports]}


@router.get("/{ticker}/runs/{run_id}/status", response_model=dict[str, str])
async def status(ticker: str, run_id: UUID, db: AsyncSession = Depends(get_db)):
    row = await db.get(AssessmentRun, str(run_id))
    if row is None or row.ticker != ticker.upper():
        raise HTTPException(404, "Unknown company assessment run")
    return (await author_statuses(db, [row.id]))[row.id]


class HouseFailure(BaseModel):
    error: str
    limited: bool = False


@router.post("/{ticker}/runs/{run_id}/house-failure")
async def failed(ticker: str, run_id: UUID, failure: HouseFailure, db: AsyncSession = Depends(get_db)):
    from app.assessments.house import record_failure
    row = await db.get(AssessmentRun, str(run_id))
    if not row or row.ticker != ticker.upper() or row.origin != "company_pipeline":
        raise HTTPException(404, "Unknown company pipeline request")
    await record_failure(async_session, str(run_id), failure.error, failure.limited)
    return {"recorded": True}
