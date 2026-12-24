import asyncio
import logging
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.stock import Stock
from app.models.price import DailyPrice
from app.models.score import StockScore
from app.models.analysis import AnalysisReport
from app.models.financial import Financial
from app.models.valuation import Valuation
from app.schemas.stock import (
    AnalysisReportResponse,
    DailyPriceResponse,
    FinancialResponse,
    ValuationResponse,
    StockCreate,
    StockResponse,
    StockScoreResponse,
    StockWithLatestPrice,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/stocks", tags=["stocks"])


@router.get("/", response_model=list[StockWithLatestPrice])
async def list_stocks(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Stock).where(Stock.active.is_(True)).order_by(Stock.ticker))
    stocks = result.scalars().all()

    enriched = []
    for stock in stocks:
        # Get latest two prices for change calculation
        prices_result = await db.execute(
            select(DailyPrice)
            .where(DailyPrice.ticker == stock.ticker)
            .order_by(DailyPrice.date.desc())
            .limit(2)
        )
        prices = prices_result.scalars().all()

        latest_price = prices[0].close if prices else None
        change_pct = None
        if len(prices) >= 2 and latest_price and prices[1].close and prices[1].close > 0:
            change_pct = (prices[0].close - prices[1].close) / prices[1].close

        enriched.append(
            StockWithLatestPrice(
                **StockResponse.model_validate(stock).model_dump(),
                latest_price=latest_price,
                price_date=prices[0].date if latest_price is not None else None,
                price_change_pct=change_pct,
            )
        )

    return enriched


def _register_manual_ir(ticker: str, ir_url: str, overwrite: bool = True) -> None:
    """Write a user-provided IR earnings URL to the registry with a broad fallback regex (no LLM guess).

    Used as the provisional entry when auto-discovery didn't produce a validated one. Pass
    overwrite=False to avoid clobbering a strategy that discovery already verified for this ticker.
    """
    from datetime import date

    from app.ingestion.ir import registry
    registry.add_source(
        registry.IRSource(
            ticker=ticker.upper(),
            ir_url=ir_url.strip(),
            strategy=registry.DiscoveryStrategy(
                type="link_regex",
                pattern=r"(Q{q}|{q}Q|quarter).*{year}.*(earnings|results|call|transcript|webcast)"),
            artifact_type="press_release",
            notes=f"User-provided IR URL ({date.today()}); broad fallback regex (auto-discovery unverified).",
        ),
        overwrite=overwrite,
    )


@router.post("/discover-ir")
async def discover_ir(payload: dict):
    """Crawl from a pasted IR URL, LLM-pick + verify the earnings-release page, and (on success)
    persist the strategy to the registry. Returns the discovery result so the add-stock modal can
    show "✓ found earnings page" / "✗ needs manual config" immediately.

    Body: {"ticker": "NOW", "seed_url": "https://…", "name": "ServiceNow"?}
    """
    ticker = (payload.get("ticker") or "").strip().upper()
    seed_url = (payload.get("seed_url") or "").strip()
    if not ticker:
        raise HTTPException(422, "ticker is required")
    if not seed_url.startswith(("http://", "https://")):
        raise HTTPException(422, "seed_url must be an http(s) URL")

    from app.ingestion.ir.autodiscover import discover_and_register
    try:
        res = await discover_and_register(ticker, seed_url, payload.get("name"))
    except Exception:
        logger.exception("IR auto-discovery crashed for %s", ticker)
        raise HTTPException(500, "auto-discovery failed unexpectedly")
    return res.to_dict()


@router.post("/", response_model=StockResponse, status_code=201)
async def add_stock(stock_in: StockCreate, db: AsyncSession = Depends(get_db)):
    ticker = stock_in.ticker.upper()
    # The IR earnings URL is required (auto-discovery was removed). Validate, then write it to the
    # registry so the transcript scraper can use it.
    ir_url = (stock_in.ir_url or "").strip()
    if not ir_url.startswith(("http://", "https://")):
        raise HTTPException(status_code=422,
                            detail="An IR earnings page URL (https://…) is required when adding a ticker.")
    try:
        # If the modal already ran /discover-ir and it verified a strategy, that entry is in the
        # registry now — don't overwrite it with the broad fallback regex. Only write the provisional
        # entry when discovery hasn't produced one (overwrite=False is a no-op if an entry exists).
        from app.ingestion.ir import registry
        _register_manual_ir(ticker, ir_url, overwrite=registry.get_source(ticker) is None)
    except Exception:
        logger.exception("Failed to register IR URL for %s", ticker)

    existing = await db.get(Stock, ticker)
    if existing and existing.active:
        raise HTTPException(status_code=409, detail=f"Stock {ticker} already exists")

    # Reactivate soft-deleted stock
    if existing and not existing.active:
        existing.active = True
        await db.commit()
        await db.refresh(existing)
        import asyncio
        from app.ingestion.pipeline import ingest_ticker
        asyncio.create_task(ingest_ticker(ticker))
        return existing

    # Auto-resolve name, sector, industry from yfinance if not provided
    name = stock_in.name
    sector = stock_in.sector
    industry = stock_in.industry

    if not sector or not industry or name == ticker:
        try:
            import yfinance as yf
            info = await asyncio.to_thread(lambda: yf.Ticker(ticker).info)
            if info:
                if not sector:
                    sector = info.get("sector")
                if not industry:
                    industry = info.get("industry")
                if name == ticker or not name:
                    name = info.get("longName") or info.get("shortName") or name
        except Exception:
            pass  # proceed with whatever we have

    stock = Stock(
        ticker=ticker,
        name=name,
        sector=sector,
        industry=industry,
    )
    db.add(stock)
    await db.commit()
    await db.refresh(stock)

    # Auto-trigger ingestion in background
    import asyncio
    from app.ingestion.pipeline import ingest_ticker
    asyncio.create_task(ingest_ticker(ticker))

    return stock


@router.get("/earnings-alerts")
async def earnings_alerts(db: AsyncSession = Depends(get_db)):
    """Which watchlist names have reported since their earnings agent last ran.

    Notification only — the pull model is intact, nothing here triggers an LLM call. Declared
    ABOVE /{ticker} so "earnings-alerts" isn't captured as a ticker path param.
    """
    from app.earnings_watch import earnings_alerts as build

    return await build(db)


@router.get("/{ticker}", response_model=StockWithLatestPrice)
async def get_stock(ticker: str, db: AsyncSession = Depends(get_db)):
    stock = await db.get(Stock, ticker.upper())
    if not stock:
        raise HTTPException(status_code=404, detail=f"Stock {ticker} not found")

    prices_result = await db.execute(
        select(DailyPrice)
        .where(DailyPrice.ticker == stock.ticker)
        .order_by(DailyPrice.date.desc())
        .limit(2)
    )
    prices = prices_result.scalars().all()

    latest_price = prices[0].close if prices else None
    change_pct = None
    if len(prices) >= 2 and latest_price and prices[1].close and prices[1].close > 0:
        change_pct = (prices[0].close - prices[1].close) / prices[1].close

    return StockWithLatestPrice(
        **StockResponse.model_validate(stock).model_dump(),
        latest_price=latest_price,
        price_date=prices[0].date if latest_price is not None else None,
        price_change_pct=change_pct,
    )


@router.delete("/{ticker}", status_code=204)
async def remove_stock(ticker: str, db: AsyncSession = Depends(get_db)):
    stock = await db.get(Stock, ticker.upper())
    if not stock:
        raise HTTPException(status_code=404, detail=f"Stock {ticker} not found")
    stock.active = False
    await db.commit()


@router.get("/{ticker}/prices", response_model=list[DailyPriceResponse])
async def get_prices(
    ticker: str,
    start: date | None = None,
    end: date | None = None,
    limit: int = 252,
    db: AsyncSession = Depends(get_db),
):
    query = select(DailyPrice).where(DailyPrice.ticker == ticker.upper())
    if start:
        query = query.where(DailyPrice.date >= start)
    if end:
        query = query.where(DailyPrice.date <= end)
    query = query.order_by(DailyPrice.date.desc()).limit(limit)

    result = await db.execute(query)
    return result.scalars().all()


@router.get("/{ticker}/financials", response_model=list[FinancialResponse])
async def get_financials(ticker: str, limit: int = 8, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Financial)
        .where(Financial.ticker == ticker.upper())
        .order_by(Financial.period_end_date.desc())
        .limit(limit)
    )
    return result.scalars().all()


@router.get("/{ticker}/independent-valuation")
def independent_valuation(ticker: str, response: Response):
    """Research snapshot only. User requests cannot choose an archive or start a run."""
    from app.config import settings
    from app.valuation_model.pilot.web import TICKERS, review

    name = ticker.upper()
    if name not in TICKERS:
        raise HTTPException(status_code=404, detail="No independent valuation for this company")
    response.headers["Cache-Control"] = "private, no-store"
    return review(name, settings.independent_valuation_baseline)


@router.get("/{ticker}/valuation", response_model=ValuationResponse | None)
async def get_latest_valuation(ticker: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Valuation)
        .where(Valuation.ticker == ticker.upper())
        .order_by(Valuation.date.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


@router.get("/{ticker}/scores", response_model=list[StockScoreResponse])
async def get_scores(ticker: str, limit: int = 30, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(StockScore)
        .where(StockScore.ticker == ticker.upper())
        .order_by(StockScore.date.desc())
        .limit(limit)
    )
    return result.scalars().all()


@router.get("/{ticker}/scores/latest", response_model=StockScoreResponse | None)
async def get_latest_score(ticker: str, db: AsyncSession = Depends(get_db)):
    from app.scoring.weights import weights_for_archetype

    row = (
        await db.execute(
            select(StockScore)
            .where(StockScore.ticker == ticker.upper())
            .order_by(StockScore.date.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if row is None:
        return None

    # Attach the archetype + the actual archetype-conditioned weights used (1.4/1.5) so the UI
    # can present the score as a peer-relative screen rather than a fixed-weight verdict.
    stock = await db.get(Stock, ticker.upper())
    archetype = stock.archetype if stock else None
    resp = StockScoreResponse.model_validate(row)
    resp.archetype = archetype
    resp.weights = weights_for_archetype(archetype).as_dict()
    return resp


@router.get("/{ticker}/analysis", response_model=list[AnalysisReportResponse])
async def get_analysis_reports(
    ticker: str,
    agent_type: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    query = select(AnalysisReport).where(AnalysisReport.ticker == ticker.upper())
    if agent_type:
        query = query.where(AnalysisReport.agent_type == agent_type)
    query = query.order_by(AnalysisReport.run_date.desc()).limit(10)

    result = await db.execute(query)
    rows = result.scalars().all()
    responses = [AnalysisReportResponse.model_validate(row) for row in rows]
    if any(row.agent_type == "valuation" for row in rows):
        from app.valuation_model.presentation import valuation_report_payload
        from app.models.price_target import PriceTarget
        current_target = (await db.execute(select(PriceTarget)
            .where(PriceTarget.ticker == ticker.upper()).order_by(PriceTarget.as_of.desc()).limit(1))).scalar_one_or_none()
        latest_end = (await db.execute(select(Financial.period_end_date)
            .where(Financial.ticker == ticker.upper(), Financial.period_end_date <= date.today())
            .order_by(Financial.period_end_date.desc()).limit(1))).scalar_one_or_none()
        for response in responses:
            if response.agent_type == "valuation":
                response.report = valuation_report_payload(response.report, price_target=current_target,
                    report_date=response.run_date, latest_financial_end=latest_end)
    return responses


@router.get("/{ticker}/freshness")
async def get_freshness(ticker: str, db: AsyncSession = Depends(get_db)):
    """Deterministic freshness report — pure code, no LLM.

    Tells you per-category (price, financials, valuation, news, transcripts,
    analyst_estimates, transcript_summary) whether the data we have is the
    latest, stale, missing, or unknown. Agents prepend warnings to their
    prompts so they don't call stale data 'current'.
    """
    from app.data_freshness import build_freshness_report

    # 404 if the ticker isn't tracked, so the caller knows
    stock = await db.get(Stock, ticker.upper())
    if stock is None:
        raise HTTPException(404, f"Stock {ticker} not found")

    report = await build_freshness_report(db, ticker.upper())
    return report.to_dict()


@router.get("/{ticker}/transcript-debug")
async def debug_transcript_filters(ticker: str, db: AsyncSession = Depends(get_db)):
    """Inspect what each consumer sees from the latest transcript.

    Shows two distinct views:
    - The LLM-generated structured summary (what earnings/industry/valuation
      agents actually consume — see transcript_summarizer.py)
    - The keyword-filtered raw text (what the validator consumes so it can
      cross-check against source quotes)
    """
    from app.agents.transcript_summarizer import format_summary_for_agent
    from app.agents.transcript_utils import prepare_earnings_context
    from app.models.transcript import EarningsTranscript

    result = await db.execute(
        select(EarningsTranscript)
        .where(EarningsTranscript.ticker == ticker.upper())
        .order_by(EarningsTranscript.year.desc(), EarningsTranscript.quarter.desc())
        .limit(1)
    )
    transcript = result.scalar_one_or_none()
    if not transcript:
        raise HTTPException(404, f"No transcript found for {ticker}")

    full_text = transcript.full_text or ""
    prepared = transcript.prepared_remarks or ""
    qa = transcript.qa_section or ""

    summary = transcript.summary
    return {
        "ticker": ticker.upper(),
        "transcript": {
            "year": transcript.year,
            "quarter": transcript.quarter,
            "transcript_date": transcript.transcript_date.isoformat() if transcript.transcript_date else None,
            "full_text_chars": len(full_text),
            "prepared_remarks_chars": len(prepared),
            "qa_section_chars": len(qa),
            "estimated_tokens_full": len(full_text) // 4,
            "has_llm_summary": summary is not None,
        },
        "llm_summary_raw": summary,
        "agent_views": {
            "earnings_agent (LLM summary)": format_summary_for_agent(summary, focus="earnings") if summary else None,
            "industry_agent (LLM summary)": format_summary_for_agent(summary, focus="industry") if summary else None,
            "valuation_agent (LLM summary)": format_summary_for_agent(summary, focus="valuation") if summary else None,
            "validation_agent (keyword-filtered raw)": prepare_earnings_context(prepared, qa, max_tokens=8000),
        },
    }
