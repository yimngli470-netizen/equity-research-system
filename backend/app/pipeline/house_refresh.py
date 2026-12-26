"""One explicit subscription House run, isolated from full-pipeline and paper jobs."""
import argparse
import asyncio
import json
from uuid import UUID

from app.assessments.history import AssessmentRun, begin_run, lock
from app.assessments.house import record_failure
from app.config import settings
from app.database import async_session
from app.pipeline.runner import _run_one


async def refresh(ticker: str, request_id: UUID):
    if settings.llm_backend != "claude_code":
        raise RuntimeError("House refresh requires the Claude subscription backend")
    key = str(request_id)
    ticker = ticker.strip().upper()
    async with async_session.begin() as db:
        await lock(db, "assessment-run:" + key)
        if await db.get(AssessmentRun, key):
            raise ValueError("Request already registered. Check its recorded result.")
        await begin_run(db, ticker, request_id, house_refresh=True)
    print(json.dumps(dict(ticker=ticker, run_id=key)), flush=True)
    result = await _run_one(ticker, key, house_only=True)
    if not result.ok:
        await record_failure(async_session, key, result.error, result.usage_limited)
        raise RuntimeError(result.error or "House refresh failed")
    print(json.dumps(dict(ticker=ticker, run_id=key, pipeline_completed=True)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ticker")
    parser.add_argument("request_id", type=UUID)
    args = parser.parse_args()
    asyncio.run(refresh(args.ticker, args.request_id))
