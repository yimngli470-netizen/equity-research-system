"""Fetch quarterly financials and point-in-time valuation metrics from yfinance."""

import asyncio
import logging
import math
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import yfinance as yf
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.financial import Financial
from app.models.valuation import Valuation

logger = logging.getLogger(__name__)


def _safe(value) -> float | None:
    """Convert a value to float, returning None for NaN/None."""
    if value is None:
        return None
    try:
        f = float(value)
        return None if math.isnan(f) else f
    except (TypeError, ValueError):
        return None


def _get(df, label, col):
    """Safely get a value from a DataFrame by row label and column."""
    try:
        if label in df.index:
            return _safe(df.loc[label, col])
    except (KeyError, TypeError):
        pass
    return None


async def ingest_financials(db: AsyncSession, ticker: str) -> int:
    """Fetch quarterly income statement, cash flow, and balance sheet.

    Returns number of quarterly records upserted.
    """
    logger.info("Fetching quarterly financials for %s", ticker)

    stock = yf.Ticker(ticker)

    def _fetch():
        return (
            stock.quarterly_income_stmt,
            stock.quarterly_cashflow,
            stock.quarterly_balance_sheet,
            stock.info,
        )

    income, cashflow, balance, info = await asyncio.to_thread(_fetch)

    if income.empty:
        logger.warning("No income statement data for %s", ticker)
        return 0

    currency = (info or {}).get("financialCurrency")
    if currency != "USD":
        raise ValueError(f"Quarterly statement currency {currency or 'unknown'} requires a verified USD basis.")
    captured = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York")).date()
    fiscal_year_end_month = _fiscal_year_end_month(info)
    rows = []
    for col in income.columns:
        period_end = col.date() if hasattr(col, "date") else col

        rows.append(
            {
                "ticker": ticker,
                "period": _quarter_label(period_end, fiscal_year_end_month),
                "period_end_date": period_end,
                "source": "yfinance",
                "source_url": f"https://finance.yahoo.com/quote/{ticker}/financials/",
                "as_of": captured,
                # Income statement
                "revenue": _get(income, "Total Revenue", col),
                "gross_profit": _get(income, "Gross Profit", col),
                "operating_income": _get(income, "Operating Income", col),
                "net_income": _get(income, "Net Income", col),
                "eps": _get(income, "Diluted EPS", col),
                # Cash flow
                "free_cash_flow": _get(cashflow, "Free Cash Flow", col) if not cashflow.empty else None,
                "operating_cash_flow": _get(cashflow, "Operating Cash Flow", col) if not cashflow.empty else None,
                # Balance sheet
                "total_debt": _get(balance, "Total Debt", col) if not balance.empty else None,
                "cash_and_equivalents": _get(balance, "Cash And Cash Equivalents", col) if not balance.empty else None,
                "total_assets": _get(balance, "Total Assets", col) if not balance.empty else None,
                "total_equity": _get(balance, "Stockholders Equity", col) if not balance.empty else None,
                # Issued shares may include treasury shares.
                "shares_outstanding": _get(income, "Diluted Average Shares", col) or (
                    _get(balance, "Ordinary Shares Number", col) if not balance.empty else None),
            }
        )

    stmt = insert(Financial).values(rows)
    stmt = stmt.on_conflict_do_update(
        constraint="uq_fin_ticker_period",
        where=Financial.source.is_distinct_from("edgar") & Financial.filed_date.is_(None),
        set_={
            "source": stmt.excluded.source,
            "source_url": stmt.excluded.source_url,
            "as_of": stmt.excluded.as_of,
            "period": stmt.excluded.period,
            "revenue": stmt.excluded.revenue,
            "gross_profit": stmt.excluded.gross_profit,
            "operating_income": stmt.excluded.operating_income,
            "net_income": stmt.excluded.net_income,
            "eps": stmt.excluded.eps,
            "free_cash_flow": stmt.excluded.free_cash_flow,
            "operating_cash_flow": stmt.excluded.operating_cash_flow,
            "total_debt": stmt.excluded.total_debt,
            "cash_and_equivalents": stmt.excluded.cash_and_equivalents,
            "total_assets": stmt.excluded.total_assets,
            "total_equity": stmt.excluded.total_equity,
            "shares_outstanding": stmt.excluded.shares_outstanding,
        },
    )
    written = len((await db.scalars(stmt.returning(Financial.id))).all())
    await db.commit()

    logger.info("Upserted %d quarterly financial records for %s", written, ticker)
    return written


async def ingest_valuation(db: AsyncSession, ticker: str) -> bool:
    """Capture a point-in-time valuation snapshot from yfinance .info.

    Returns True if a row was upserted, False otherwise.
    """
    logger.info("Fetching valuation metrics for %s", ticker)

    stock = yf.Ticker(ticker)
    info = await asyncio.to_thread(lambda: stock.info)

    if not info:
        logger.warning("No info data for %s", ticker)
        return False

    row = {
        "ticker": ticker,
        "date": date.today(),
        # Multiples
        "forward_pe": _safe(info.get("forwardPE")),
        "trailing_pe": _safe(info.get("trailingPE")),
        "peg_ratio": _safe(info.get("pegRatio")),
        "price_to_sales": _safe(info.get("priceToSalesTrailing12Months")),
        "price_to_book": _safe(info.get("priceToBook")),
        "ev_to_revenue": _safe(info.get("enterpriseToRevenue")),
        "ev_to_ebitda": _safe(info.get("enterpriseToEbitda")),
        # Per-share
        "trailing_eps": _safe(info.get("trailingEps")),
        "forward_eps": _safe(info.get("forwardEps")),
        # Growth
        "earnings_growth": _safe(info.get("earningsGrowth")),
        "revenue_growth": _safe(info.get("revenueGrowth")),
        # Margins
        "gross_margins": _safe(info.get("grossMargins")),
        "operating_margins": _safe(info.get("operatingMargins")),
        "profit_margins": _safe(info.get("profitMargins")),
        # Size
        "market_cap": _safe(info.get("marketCap")),
        "enterprise_value": _safe(info.get("enterpriseValue")),
        "shares_outstanding": _safe(info.get("sharesOutstanding")),
        # Analyst price targets (low-weight divergence anchor — often way off)
        "target_mean_price": _safe(info.get("targetMeanPrice")),
        "target_median_price": _safe(info.get("targetMedianPrice")),
        "target_high_price": _safe(info.get("targetHighPrice")),
        "target_low_price": _safe(info.get("targetLowPrice")),
        "num_price_target_analysts": _safe(info.get("numberOfAnalystOpinions")),
    }

    stmt = insert(Valuation).values([row])
    stmt = stmt.on_conflict_do_update(
        constraint="uq_val_ticker_date",
        set_={k: getattr(stmt.excluded, k) for k in row if k not in ("ticker", "date")},
    )
    await db.execute(stmt)
    await db.commit()

    logger.info("Upserted valuation snapshot for %s on %s", ticker, date.today())
    return True


def _fiscal_year_end_month(info: dict | None) -> int | None:
    """Infer fiscal year-end month from yfinance metadata."""
    if not info:
        return None
    for key in ("lastFiscalYearEnd", "nextFiscalYearEnd"):
        ts = info.get(key)
        if ts:
            try:
                return datetime.utcfromtimestamp(int(ts)).date().month
            except (TypeError, ValueError, OSError):
                continue
    return None


def _quarter_label(d: date, fiscal_year_end_month: int | None = None) -> str:
    """Convert a period-end date to a fiscal quarter label like 'Q2 2026'."""
    if fiscal_year_end_month is None:
        q = (d.month - 1) // 3 + 1
        return f"Q{q} {d.year}"

    fiscal_start_month = fiscal_year_end_month % 12 + 1
    month_offset = (d.month - fiscal_start_month) % 12
    q = month_offset // 3 + 1
    fiscal_year = d.year if d.month <= fiscal_year_end_month else d.year + 1
    return f"Q{q} {fiscal_year}"
