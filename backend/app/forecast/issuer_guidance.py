"""Dated issuer outlook excerpts shared by the forecast prompt and its cache key."""
import hashlib
import json
import re
from datetime import date, timedelta

from sqlalchemy import func, select

from app.models.document import Document
from app.models.financial import Financial
from app.models.transcript import EarningsTranscript


_HEADING = re.compile(r"\b(?:(?:cfo|business|financial|quarterly|company|fiscal|full.year)"
                      r"\s+outlook|outlook (?:commentary|for)|(?:financial|earnings|revenue) guidance)\b", re.I)
_OUTLOOK = re.compile(r"\b(?:guidance|(?:withdraw\w*|suspend\w*|rais\w*|revis\w*|updat\w*|"
                      r"reaffirm\w*|lower\w*)\s+(?:our |its |the )?(?:\w+ ){0,3}outlook|"
                      r"(?:revenue|sales|operating margin|capex|capital expenditures|diluted EPS)\s+"
                      r"(?:is|are) (?:now )?(?:expected|projected|forecast) to|"
                      r"we (?:now |currently |continue to )?(?:expect|anticipate|project|forecast)\s+"
                      r"(?:(?:our|the|total|net|adjusted|full.year|annual|first|second|third|fourth|"
                      r"next|quarter|fiscal|capital)\s+){0,4}(?:revenue|sales|expenses|margin|"
                      r"earnings|expenditures|quarter|operating income|tax rate))\b", re.I)


def excerpt(content):
    text = " ".join(content.split())
    spans = []
    for pattern, width in ((_HEADING, 3200), (_OUTLOOK, 1400)):
        for match in pattern.finditer(text):
            boundary = text.rfind(". ", max(0, match.start() - 320), match.start())
            start = boundary + 2 if boundary >= 0 else max(0, match.start() - 100)
            spans.append((start, min(len(text), match.end() + width)))
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return "\n…\n".join(text[a:b] for a, b in merged)[:12000]


class ForecastAwaitingActuals(ValueError):
    """The newly reported quarter must enter the driver history before modeling its successor."""


async def check_forecast_period(db, ticker):
    from app.ingestion.earnings_disclosures import earnings_evidence
    for doc in await earnings_evidence(db, ticker):
        if doc["kind"] == "earnings_release" and doc["period_end"]:
            raise ForecastAwaitingActuals(
                f"The issuer reported the quarter ending {doc['period_end']}. Its financials must enter "
                "the forecast history before applying guidance for the following quarter.")


async def guidance_sources(db, ticker):
    today = date.today()
    last_period = await db.scalar(select(func.max(Financial.period_end_date)).where(
        Financial.ticker == ticker, Financial.period_end_date <= today))
    since = max(today - timedelta(days=140), last_period or date.min)
    docs = await db.scalars(select(Document).where(
        Document.ticker == ticker, Document.date.between(since, today),
        Document.doc_type.in_(("earnings_release", "current_report", "current_exhibit"))
    ).order_by(Document.date.desc(), Document.id.desc()))
    sources = []
    seen = set()
    for doc in docs:
        if not doc.source_url or doc.source_url in seen:
            continue
        block = excerpt(doc.content)
        if block:
            sources.append(dict(date=str(doc.date), source=doc.source_url, excerpt=block))
            seen.add(doc.source_url)
    call = await db.scalar(select(EarningsTranscript).where(
        EarningsTranscript.ticker == ticker, EarningsTranscript.transcript_date.between(since, today)
    ).order_by(EarningsTranscript.transcript_date.desc(), EarningsTranscript.id.desc()).limit(1))
    if call and call.source_url not in seen:
        block = excerpt(call.full_text or call.prepared_remarks or "")
        if block:
            sources.append(dict(date=str(call.transcript_date), source=call.source_url or
                                f"call:{ticker}:{call.year}:Q{call.quarter}", excerpt=block))
    return sorted(sources, key=lambda s: (s["date"], s["source"]), reverse=True)


def guidance_packet(sources):
    packet = {}
    for i, source in enumerate(sources, 1):
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])|\n…\n", source["excerpt"])
        packet[f"G{i}"] = {"date": source["date"], "source": source["source"],
                           "passages": {f"P{j}": sentence for j, sentence in enumerate(sentences, 1)}}
    return packet


def check_guidance(review, packet):
    """Resolve selected passage IDs to the exact dated source text the model received."""
    if not packet and not review:
        return []
    if not isinstance(review, list):
        raise ValueError("Forecast omitted its dated guidance review")
    verified = []
    seen = set()
    for row in review:
        key = row.get("source_id") if isinstance(row, dict) else None
        src = packet.get(key) if isinstance(key, str) else None
        ids = row.get("passage_ids") if src else None
        if not src or not isinstance(ids, list) or not ids:
            raise ValueError(f"Invalid or missing guidance source/passage selection for {key!r}")
        if not all(isinstance(i, str) and i in src["passages"] for i in ids):
            raise ValueError(f"Unknown guidance passage ID for {key}: {ids!r}")
        application = row.get("application")
        if not isinstance(application, str) or not application.strip():
            raise ValueError(f"Missing fiscal-period application for {key}")
        verified.append({**row, "date": src["date"], "source": src["source"],
                         "quotes": [src["passages"][i] for i in ids]})
        seen.add(key)
    if seen != set(packet):
        raise ValueError(f"Forecast omitted dated guidance sources: {sorted(set(packet) - seen)}")
    return verified


async def later_filings(db, ticker, sources):
    from app.ingestion.earnings_disclosures import house_disclosures
    urls = {s["source"] for s in sources}
    start = min((s["date"] for s in sources), default=str(date.today()))
    return [d for d in await house_disclosures(db, ticker)
            if d["kind"] in ("current_report", "current_exhibit") and d["date"] >= start
            and d["source_url"] not in urls]


async def guidance_marker(db, ticker):
    sources = await guidance_sources(db, ticker)
    updates = await later_filings(db, ticker, sources)
    if not sources and not updates:
        return None
    packet = json.dumps([sources, updates], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(packet.encode()).hexdigest()[:16]
