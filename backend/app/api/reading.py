"""Read-only summaries, separate from the namespaces that can run research."""
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Query
from app.database import get_db
from app.assessments.briefing import briefing
from app.assessments.strategy_board import ERRORS, study_board

router = APIRouter(prefix="/api/track-record", tags=["track-record"])


@router.get("/briefing")
async def reading_list(db: Annotated[object, Depends(get_db)],
                       ticker: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9.-]{1,10}$")] = None):
    return await briefing(db, ticker.upper() if ticker else None)


@router.get("/strategies")
def strategies():
    try:
        return study_board()
    except ERRORS as exc:
        raise HTTPException(409, "Waiting for matching verified paper records.") from exc
