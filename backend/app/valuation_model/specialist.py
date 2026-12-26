"""Dated specialist checks only. No target, probability or permission to trade."""
from datetime import date, datetime
import hashlib
import math
from pathlib import Path
import re
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, PositiveFloat
from sqlalchemy import select

from app.models.document import Document
from app.models.financial import Financial
from app.models.price import DailyPrice

ROOT = Path(__file__).resolve().parents[2] / "config" / "research" / "specialist-inputs"


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)


class Quarter(Input):
    end: date
    reported: date
    eps: float
    source: HttpUrl


class Observation(Input):
    ticker: str
    captured: date
    price_date: date


class Foreign(Observation):
    kind: Literal["foreign"]
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    ordinary_per_listing: PositiveFloat
    listing_source: HttpUrl
    fx_date: date
    usd_per_local: PositiveFloat
    fx_source: HttpUrl
    eps_basis: Literal["basic", "diluted"]
    quarters: list[Quarter] = Field(min_length=4, max_length=4)


class Fund(Observation):
    kind: Literal["fund"]
    nav_date: date
    nav_usd: PositiveFloat
    sponsor_close_usd: PositiveFloat
    nav_source: HttpUrl
    weights_date: date
    top_issuers_pct: dict[str, PositiveFloat] = Field(min_length=2)
    weights_source: HttpUrl


def usd(n):
    return "$" + format(n, ",.2f")


def foreign(item, close):
    """Translate each reported EPS observation at a single, labeled reference FX rate."""
    q = item.quarters
    if (item.fx_date != item.price_date or item.currency == "USD"
            or not all(x.end <= x.reported <= item.fx_date for x in q)
            or not all(75 <= (b.end - a.end).days <= 100 for a, b in zip(q, q[1:]))
            or (item.price_date - q[-1].end).days > 150):
        raise ValueError("Reconcile the four report dates, reporting currency, FX date and listing close.")
    eps = sum(x.eps for x in q)
    converted = eps * item.ordinary_per_listing * item.usd_per_local
    if not math.isfinite(converted) or converted <= 0:
        raise ValueError("Trailing P/E needs positive converted earnings.")
    return dict(title="Listing and currency check", through=str(item.price_date),
                summary=f"{close / converted:.1f}× trailing {item.eps_basis} earnings at the {usd(close)} close.",
                detail=(f"Four quarters to {q[-1].end} total {eps:.2f} {item.currency} per ordinary share. "
                        f"At {item.usd_per_local:g} USD per {item.currency} and {item.ordinary_per_listing:g} "
                        f"ordinary {'share' if item.ordinary_per_listing == 1 else 'shares'} per listed share, that is {usd(converted)} at the reference rate. "
                        "A forecast still needs consistent financial statements in the reporting currency."),
                trailing_usd=converted, trailing_pe=close / converted,
                sources=list(dict.fromkeys([str(x.source) for x in q] + [str(item.listing_source), str(item.fx_source)])))


def fund(item, close):
    rows = item.top_issuers_pct
    if item.nav_date != item.price_date or abs(close - item.sponsor_close_usd) > .005:
        raise ValueError("The sponsor's price and NAV must match the same dated local close.")
    names = {k.casefold().strip() for k in rows}
    if (len(names) != len(rows) or "" in names or sum(rows.values()) > 100
            or not 0 <= (item.price_date - item.weights_date).days <= 120):
        raise ValueError("Review the issuer weights and their reporting date.")
    top = sorted(rows, key=rows.get, reverse=True)[:2]
    combined = sum(rows[k] for k in top)
    spread = close / item.nav_usd - 1
    return dict(title="Fund holdings and NAV", through=str(item.price_date),
                summary=(f"The {usd(close)} close was {abs(spread):.2%} "
                         f"{'above' if spread >= 0 else 'below'} the {usd(item.nav_usd)} NAV."),
                detail=(f"{top[0]} and {top[1]} accounted for {combined:.2f}% on {item.weights_date}. "
                        "A return outlook also needs distributions, fees, currency assumptions and the remaining holdings."),
                premium=spread, top_two_weight=combined / 100, weights_date=str(item.weights_date),
                sources=[str(item.nav_source), str(item.weights_source)])


_BOOK = re.compile(
    r"\(\$ and shares in thousands, except per share amounts\) ([A-Z][a-z]+ \d+, \d{4}) "
    r"[A-Z][a-z]+ \d+, \d{4} Equity \(GAAP\) \$ ([\d,]+) .{0,550}?"
    r"Common stock outstanding \(as of period end\) ([\d,]+) [\d,]+ "
    r"Book value per common share \(GAAP\) \$ ([\d.]+)(?=\s|\()", re.I)


def bank(content, end, equity, price_day, close):
    """Verify the common-share table. Period-end shares and diluted averages differ."""
    matches = _BOOK.findall(" ".join(content.split()) + " ")
    if len(matches) != 1:
        raise ValueError("An unambiguous common-share book value table is required.")
    when, amount, shares, stated = matches[0]
    common = int(shares.replace(",", "")) * 1000
    capital = int(amount.replace(",", "")) * 1000
    if (not common or not capital or not equity or not math.isfinite(equity) or abs(equity - capital) > 500
            or datetime.strptime(when, "%B %d, %Y").date() != end
            or not 0 <= (price_day - end).days <= 150 or abs(capital / common - float(stated)) > .005):
        raise ValueError("Reconcile book value, common shares and reporting dates before using P/B.")
    book = capital / common
    ratio = close / book
    # Flat book with full payout: P = B + (ROE - k) B / k. This is a sensitivity only.
    hurdle = .10
    return dict(title="Bank residual income check", through=str(price_day),
                summary=f"The {usd(close)} close equals {ratio:.2f}× common book value ({usd(book)} at {end}).",
                detail=(f"With flat book value, full payout and an illustrative 10% cost of equity, "
                        f"the price requires {ratio * hurdle:.1%} sustained return on equity. "
                        "A forecast still needs loan loss provisions, capital requirements and distributions."),
                book_per_share=book, price_book=ratio, implied_roe=ratio * hurdle)


async def specialist_check(db, ticker, route, today=None, *, receipt=None):
    """Use a captured snapshot or a matched filing. No network or inference on page reads."""
    today = today or datetime.now(ZoneInfo("America/New_York")).date()
    profile = (route or {}).get("profile")
    currency = (route or {}).get("reporting_currency")
    if profile not in ("bank", "fund") and not currency:
        return None
    try:
        if not re.fullmatch(r"[A-Z0-9.-]{1,10}", ticker):
            raise ValueError("Invalid listing.")
        item = doc = rows = matched = None
        if profile == "bank":
            rows = (await db.scalars(select(Financial).where(
                Financial.ticker == ticker, Financial.source == "edgar", Financial.filed_date <= today,
                Financial.period_end_date <= Financial.filed_date).order_by(Financial.period_end_date.desc()).limit(4))).all()
            statement = rows[0] if rows else None
            doc = await db.scalar(select(Document).where(
                Document.ticker == ticker, Document.doc_type == "earnings_release", Document.date <= today
            ).order_by(Document.date.desc(), Document.id.desc()).limit(1))
            if (not doc or not statement or not statement.period_end_date <= doc.date
                    or not (doc.source_url or "").startswith("https://www.sec.gov/Archives/")):
                raise ValueError("A filed common-equity table and the matching earnings release are required.")
            day = None
        else:
            path = ROOT / (ticker + ".json")
            if not path.exists():
                raise ValueError("A dated instrument snapshot with sources is required.")
            raw = path.read_bytes()
            item = (Fund if profile == "fund" else Foreign).model_validate_json(raw)
            if item.ticker != ticker or not item.price_date <= item.captured <= today:
                raise ValueError("The snapshot belongs to a different listing or date.")
            if profile != "fund" and item.currency != currency:
                raise ValueError("Snapshot and configured statement currencies differ.")
            day = item.price_date
        query = select(DailyPrice).where(DailyPrice.ticker == ticker, DailyPrice.date < today,
                                         DailyPrice.volume > 0, DailyPrice.close > 0)
        latest = await db.scalar(query.order_by(DailyPrice.date.desc()).limit(1))
        if (isinstance(item, Foreign) and currency == "EUR" and latest
                and (day < latest.date or (receipt is not None and day == latest.date))
                and (today-latest.date).days <= 7):
            from app.ingestion.reference_fx import matched_rate
            matched = matched_rate(ROOT, latest.date, today)
            if matched:
                day = latest.date
        if day and (today-day).days > 31:
            raise ValueError("The stored market reference is over 31 days old.")
        price = await db.scalar(query.where(DailyPrice.date == day)) if day else latest
        if not price or not math.isfinite(price.close):
            raise ValueError("A matching completed market close is required.")
        if profile == "bank":
            if (today - price.date).days > 7 or max(doc.date, statement.filed_date) > price.date:
                raise ValueError("The close must be recent and follow both sources.")
            result = bank(doc.content, statement.period_end_date, statement.total_equity, price.date, price.close)
            result.update(sources=[doc.source_url], filing_date=str(statement.filed_date),
                          source_hash=hashlib.sha256(doc.content.encode()).hexdigest())
        else:
            # Preserve the financial snapshot date and the separate observation
            # time of the new FX rate. Neither changes the plan's review date.
            reference = item
            if matched:
                if item.price_date != item.fx_date:
                    raise ValueError("Verify the original currency reference.")
                reference = item.model_copy(update=dict(price_date=day, fx_date=day,
                    usd_per_local=matched["usd_per_local"], fx_source=matched["source"]))
            result = fund(item, price.close) if profile == "fund" else foreign(reference, price.close)
            if matched:
                result["matched_fx"] = matched
            result.update(captured=str(item.captured), source_hash=hashlib.sha256(raw).hexdigest())
        path = ROOT / (ticker + ".outlook.json")
        if path.exists():
            from .specialist_models import attach
            try:
                if (currency or (profile == "bank" and receipt is not None)) and await db.scalar(select(Financial.period_end_date).where(
                        Financial.ticker == ticker, Financial.period_end_date > (
                            item.quarters[-1].end if currency else statement.period_end_date),
                        Financial.period_end_date <= today).limit(1)):
                    raise ValueError("Refresh the specialist statements for the newest period.")
                plan = path.read_bytes()
                attach(result, plan, "bank" if profile == "bank" else item.kind,
                       ticker, today, latest.date, item=item, close=price.close, doc=doc, rows=rows,
                       receipt=receipt)
                # Only a prospective House run requests the compact replay material.
                # Keep original bytes for source hashes. Never copy the entire SEC release.
                if receipt is not None:
                    receipt.update(plan=plan.decode(), price=price.close, price_date=str(price.date))
                    if profile == "bank":
                        receipt.update(book=_BOOK.search(" ".join(doc.content.split()) + " ").group(),
                            release_date=str(doc.date), release_url=doc.source_url, source_hash=result["source_hash"],
                            quarters=[dict(end=str(q.period_end_date), filed=str(q.filed_date),
                                           income=q.net_income, equity=q.total_equity) for q in rows])
                    elif isinstance(item, Foreign):
                        receipt.update(snapshot=raw.decode(), matched_fx=matched)
            except (ValueError, OSError, ArithmeticError, TypeError) as exc:
                result["outlook_issue"] = (str(exc) if type(exc) is ValueError and str(exc).endswith(".")
                                           else "Recheck the scenario inputs and dates.")
        return result
    except (OSError, ValueError, ArithmeticError, TypeError) as exc:
        # Never expose private paths or raw input records through validation messages.
        detail = str(exc) if type(exc) is ValueError and str(exc).endswith(".") else "Check the dated source inputs."
        return dict(title="Specialist check unavailable", summary=detail, unavailable=True)


def instrument_basis(reference, ticker, route, today):
    """Describe verified source dates separately from any illustrative price cases."""
    if not reference or reference.get("unavailable"):
        return None
    kind = "foreign" if route.get("reporting_currency") else route.get("profile")
    if kind not in ("fund", "bank", "foreign"):
        return None
    outlook = reference.get("outlook") or {}
    assumptions = outlook.get("assumptions") or {}
    through = date.fromisoformat(reference["through"])
    # A dated concentration observation can still describe an ETF's holdings
    # even when a more recent exchange close has made its NAV premium historical.
    basis = dict(ticker=ticker, kind=kind, through=str(through), captured=reference.get("captured"),
                 source=reference.get("source_hash"), plan=outlook.get("inputs_hash"),
                 historical=outlook.get("historical", True), period=assumptions.get("period"),
                 latest_close=outlook.get("latest_close"), valid=False)
    if (outlook.get("role") != "sensitivity_only" or assumptions.get("ticker") != ticker
            or assumptions.get("kind") != kind or not basis["source"] or not basis["plan"]
            or not basis["period"] or not 0 <= (today-through).days <= 31):
        return basis
    period = date.fromisoformat(basis["period"])
    if kind == "fund":
        weight = reference.get("top_two_weight")
        if (reference.get("weights_date") != str(period) or not 0 <= (today-period).days <= 120
                or not weight or not 0 < weight <= 1):
            return basis
        basis["concentration"] = weight
    elif not 0 <= (today-period).days <= 150 or basis["historical"]:
        return basis
    basis["valid"] = True
    return basis
