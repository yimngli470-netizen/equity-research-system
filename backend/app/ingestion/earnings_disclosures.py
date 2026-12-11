"""Collect dated issuer disclosures alongside the periodic financial statements."""
import asyncio
import re
from datetime import date, datetime, timedelta
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select

from app.accountability.store import lock
from app.ingestion.edgar import SEC_UA, get_cik
from app.models.document import Document

KINDS = ("earnings_release", "filing_delay")


def recent_disclosures(recent, cutoff):
    seen = set()
    for form, items, filed, accession, primary in zip(*(recent[k] for k in
            ("form", "items", "filingDate", "accessionNumber", "primaryDocument"))):
        day = date.fromisoformat(filed)
        if day < cutoff:
            break
        item_codes = {item.strip() for item in items.split(",") if item.strip()}
        if form in {"8-K", "8-K/A"}:
            if item_codes - {"2.02", "9.01"}:
                yield "current_report", form, day, accession, primary
            if "2.02" not in item_codes:
                continue
            kind = "earnings_release"
        elif form in {"6-K", "6-K/A"}:
            yield "current_report", form, day, accession, primary
            continue
        elif form in {"NT 10-Q", "NT 10-K"}:
            kind = "filing_delay"
        else:
            continue
        if kind == "earnings_release" or kind not in seen:
            seen.add(kind)
            yield kind, form, day, accession, primary


def release_period(text):
    # An earnings table may put both quarter and year headers before the dates.
    text = " ".join(text.split())
    match = re.search(r"(?:quarter|three months)\s+(?:of\s+[^.]{0,25}?\s+)?ended\s+"
                      r"(?:(?:six|nine|twelve) months ended\s+)?(?:\(in (?:millions|thousands)[^)]{0,80}\)\s+)?"
                      r"([A-Z][a-z]+\s+\d{1,2},\s+\d{4})", text[:40000], re.I)
    if match:
        for fmt in ("%B %d, %Y", "%b %d, %Y"):
            try:
                return datetime.strptime(match[1], fmt).date()
            except ValueError:
                continue
    return None


def _press_release_url(soup, base):
    for link in soup.select("a[href]"):
        label = link.get_text(" ", strip=True)
        if not re.search(r"\b(?:(?:press|news)\s+release|earnings (?:release|results)|"
                         r"financial (?:results|outlook)|guidance update)\b", label, re.I):
            row = link.find_parent("tr")
            if not (row and re.fullmatch(r"(?:ex(?:hibit)?[. -]*)?99\.0?1", label, re.I)
                    and re.search(r"release|results|outlook|guidance", row.get_text(" ", strip=True), re.I)):
                continue
        if not link["href"]:
            continue
        url = urljoin(base, link["href"]).split("#")[0]
        if url.startswith(base) and url.lower().endswith((".htm", ".html")):
            return url
    return None


def _filing_html(client, url):
    response = client.get(url).raise_for_status()
    soup = BeautifulSoup(response.content, "html.parser")
    for tag in soup.select("script,style,ix\\:header"):
        tag.decompose()
    return soup


def _fetch(ticker, previous):
    cik = get_cik(ticker)
    if cik is None:
        return []
    rows = []
    with httpx.Client(headers={"User-Agent": SEC_UA}, timeout=25) as client:
        recent = client.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json").raise_for_status().json()["filings"]["recent"]
        for kind, form, day, acc, primary in recent_disclosures(recent, date.today() - timedelta(days=140)):
            base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"
            if any(saved_kind == kind and url.startswith(base) for saved_kind, url in previous):
                continue
            if kind == "earnings_release":
                index = client.get(base + acc + "-index.htm").raise_for_status()
                soup = BeautifulSoup(index.content, "html.parser")
                link = next((tr.select_one("a[href]") for tr in soup.select("table.tableFile tr")
                             if any(td.get_text(strip=True).upper() in {"EX-99.1", "EX-99.01", "EX-99"}
                                    for td in tr.select("td"))), None)
                # Some issuers give the outlook in the primary filing itself.
                url = urljoin(base, link["href"]) if link is not None else base + primary
            else:
                url = base + primary
            if not url.startswith(base) or not url.lower().endswith((".htm", ".html")):
                continue
            soup = _filing_html(client, url)
            content = " ".join(soup.stripped_strings)
            if len(content) < 150:
                continue
            rows.append(dict(ticker=ticker, doc_type=kind, date=day, title=f"{ticker} · {form} · {day}",
                             content=content, source_url=url))
            if kind == "current_report":
                exhibit = _press_release_url(soup, base)
                if exhibit and exhibit != url:
                    press = _filing_html(client, exhibit)
                    rows.append(dict(ticker=ticker, doc_type="current_exhibit", date=day,
                                     title=f"{ticker} · {form} press release · {day}",
                                     content=" ".join(press.stripped_strings), source_url=exhibit))
    return rows


async def latest_disclosures(db, ticker, as_of=None):
    result = await db.scalars(select(Document).where(Document.ticker == ticker, Document.doc_type.in_(KINDS),
                                                   Document.date <= (as_of or date.today()))
                              .distinct(Document.doc_type).order_by(Document.doc_type, Document.date.desc(), Document.id.desc()))
    return list(result)


async def ingest_disclosures(db, ticker, *, refresh=False):
    kinds = (*KINDS, "current_report", "current_exhibit")
    previous = (await db.execute(select(Document.doc_type, Document.source_url).where(
        Document.ticker == ticker, Document.doc_type.in_(kinds), Document.source_url.is_not(None)
    ))).all()
    rows = await asyncio.to_thread(_fetch, ticker, [] if refresh else previous)
    if rows:
        await lock(db, "earnings-disclosures:" + ticker)
        known = set((await db.execute(select(Document.doc_type, Document.source_url).where(
            Document.ticker == ticker, Document.doc_type.in_(kinds)))).all())
        for row in rows:
            key = row["doc_type"], row["source_url"]
            if key not in known:
                db.add(Document(**row))
                known.add(key)
        await db.commit()


async def earnings_evidence(db, ticker, as_of=None):
    """Only surface releases/notices newer than the available periodic statements."""
    from app.models.financial import Financial
    as_of = as_of or date.today()
    stmt = select(Financial).where(Financial.ticker == ticker, Financial.period_end_date <= as_of,
                                   (Financial.filed_date <= as_of) | Financial.filed_date.is_(None))
    filed = await db.scalar(stmt.order_by(Financial.period_end_date.desc()).limit(1))
    evidence = []
    docs = list(await latest_disclosures(db, ticker, as_of))
    # Joint filers can list EX-99.1 under a different CIK. The same issuer's own
    # linked current exhibit is already captured from its primary accession.
    extra = await db.scalars(select(Document).where(
        Document.ticker == ticker, Document.doc_type == "current_exhibit",
        Document.date.between(as_of - timedelta(days=140), as_of)).order_by(Document.date.desc()))
    latest = max((d.date for d in docs if d.doc_type == "earnings_release"), default=date.min)
    for candidate in extra:
        if candidate.date <= latest:
            break
        if (re.search(r"\b(?:reports|announces)\b.{0,75}\bquarter\b.{0,45}\bresults\b",
                      " ".join(candidate.content.split())[:900], re.I) and release_period(candidate.content)):
            docs.append(candidate)
            break
    for doc in docs:
        if not as_of - timedelta(days=140) <= doc.date <= as_of:
            continue
        period = release_period(doc.content) if doc.doc_type in {"earnings_release", "current_exhibit"} else None
        if period and (period > doc.date or (doc.date - period).days > 140):
            period = None
        if filed and ((period and period <= filed.period_end_date) or
                      (not period and filed.filed_date and doc.date <= filed.filed_date)):
            continue
        evidence.append({"kind": "earnings_release" if period else doc.doc_type, "date": str(doc.date), "source_url": doc.source_url,
                         "period_end": str(period) if period else None, "excerpt": doc.content[:4800]})
    return evidence


async def house_disclosures(db, ticker, as_of=None):
    """Evidence available by the selected filing date. Keep successive updates to the same event."""
    as_of = as_of or date.today()
    evidence = await earnings_evidence(db, ticker, as_of)
    reports = list(await db.scalars(select(Document).where(
        Document.ticker == ticker, Document.doc_type == "current_report",
        Document.date.between(as_of - timedelta(days=140), as_of)
    ).order_by(Document.date.desc(), Document.source_url.desc()).limit(12)))
    accessions = {r.source_url.rsplit("/", 1)[0] for r in reports if r.source_url}
    exhibits = await db.scalars(select(Document).where(Document.ticker == ticker,
        Document.doc_type == "current_exhibit", Document.date.between(as_of - timedelta(days=140), as_of)))
    for exhibit in exhibits:
        if (exhibit.source_url and exhibit.source_url.rsplit("/", 1)[0] in accessions
                and not any(e["source_url"] == exhibit.source_url for e in evidence)):
            evidence.append({"kind": exhibit.doc_type, "date": str(exhibit.date), "source_url": exhibit.source_url,
                             "excerpt": exhibit.content[:4600]})
    for doc in reports:
        # The SEC cover page often exceeds the excerpt budget before the first substantive item.
        item = re.search(r"\bItem\s+\d\.\d{2}\b", doc.content, re.I)
        start = item.start() if item else 0
        evidence.append({"kind": doc.doc_type, "date": str(doc.date), "source_url": doc.source_url,
                         "excerpt": doc.content[start:start + 3200]})
    return sorted(evidence, key=lambda doc: (doc["date"], doc["source_url"] or ""))
