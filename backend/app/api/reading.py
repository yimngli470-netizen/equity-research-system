"""Read-only summaries, separate from the namespaces that can run research."""
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from app.database import get_db
from app.models.portfolio import PortfolioPosition
from app.assessments.briefing import briefing
from app.assessments.strategy_board import ERRORS, study_board

router = APIRouter(prefix="/api/track-record", tags=["track-record"])


@router.get("/briefing")
async def reading_list(db: Annotated[object, Depends(get_db)],
                       ticker: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9.-]{1,10}$")] = None,
                       coverage: bool = False):
    return await briefing(db, ticker.upper() if ticker else None, coverage=coverage)


@router.get("/opportunities")
async def opportunities(db: Annotated[object, Depends(get_db)]):
    from app.assessments.opportunities import read_shortlists
    return await read_shortlists(db)


@router.get("/strategies")
async def strategies(db: Annotated[object, Depends(get_db)]):
    try:
        result = await run_in_threadpool(study_board)
        coverage = result.get("coverage")
        if coverage:
            # Include estimated-weight holdings as in 016. Edits cannot change paper eligibility.
            held = set(await db.scalars(select(PortfolioPosition.ticker)))
            coverage.update(holdings=len(held), covered=len(held.intersection(coverage["registered"])),
                            original_covered=len(held.intersection(coverage["original"])),
                            missing=sorted(held.difference(coverage["registered"])))
        return result
    except ERRORS as exc:
        raise HTTPException(409, "Waiting for matching verified paper records.") from exc
