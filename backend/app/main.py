import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.assessments import router as assessments_router
from app.api.analysis import router as analysis_router
from app.api.decision import router as decision_router
from app.api.ingestion import router as ingestion_router
from app.api.kill_signals import router as kill_signals_router
from app.api.notes import router as notes_router
from app.api.pipeline import router as pipeline_router
from app.api.portfolio import router as portfolio_router
from app.api.track_record import router as track_record_router
from app.api.reading import router as reading_router
from app.timing.api import router as timing_router
from app.house_review.api import router as house_comparison_router
from app.api.scoring import router as scoring_router
from app.api.stocks import router as stocks_router
from app.api.universe import router as universe_router
from app.config import settings

# Configure app-level logging so logger.info() calls in app.* modules
# (agents, ingestion, transcript_utils, etc.) actually appear in container logs.
logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logging.getLogger("app").setLevel(
    getattr(logging, settings.log_level.upper(), logging.INFO)
)
logging.getLogger("httpx").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup — the daily DATA refresh (no LLM; see ingestion/daily_job.py). All LLM analysis
    # stays pull-model; this only keeps filings current so staleness can be detected.
    from app.ingestion.daily_job import start_scheduler, stop_scheduler

    from app.assessments.worker import AUTHORS, drain

    start_scheduler()
    workers = [asyncio.create_task(drain(author)) for author in AUTHORS]
    try:
        yield
    finally:
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        stop_scheduler()


app = FastAPI(
    title="AI Equity Research System",
    description="AI-Augmented Equity Research — multi-agent analysis, quant scoring, and decision engine",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(assessments_router)
app.include_router(stocks_router)
app.include_router(ingestion_router)
app.include_router(analysis_router)
app.include_router(scoring_router)
app.include_router(decision_router)
app.include_router(notes_router)
app.include_router(track_record_router)
app.include_router(reading_router)
app.include_router(timing_router)
app.include_router(house_comparison_router)
app.include_router(universe_router)
app.include_router(kill_signals_router)
app.include_router(portfolio_router)
app.include_router(pipeline_router)


@app.get("/api/health")
async def health_check():
    return {"status": "ok", "env": settings.env}
