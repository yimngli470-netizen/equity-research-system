"""Dated research comparisons. No network, model calls or writes on page load."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from app.database import get_db

from .scoring import comparison

router = APIRouter(prefix="/api/track-record", tags=["track-record"])


@router.get("/house-comparison")
async def house_comparison(
    db: Annotated[object, Depends(get_db)],
    ticker: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9.-]{1,10}$")] = None,
):
    try:
        return await comparison(db, ticker.upper() if ticker else None)
    except ValueError as exc:
        raise HTTPException(409, "Comparison needs an integrity review.") from exc
