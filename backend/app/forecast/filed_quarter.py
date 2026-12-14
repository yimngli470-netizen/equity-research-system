"""Supplement an absent Q4 diluted EPS using a matched issuer operations table.

Do not sum or subtract EPS. Preserve the structured financial row, including
its period-end share floor, and store the supplement with the new forecast.
"""
import hashlib
import re
from datetime import date, timedelta

from sqlalchemy import select

from app.models.document import Document
from app.models.financial import Financial

# Only accept a leading quarterly column followed by comparisons and an annual column.
_TABLE = re.compile(
    r"CONSOLIDATED (?:CONDENSED )?STATEMENTS OF OPERATIONS "
    r"(?P<header>.{1,180}?) (?P<dates>(?:[A-Z][a-z]+ \d{1,2}, \d{4} ){2,6})"
    r"Revenue \$ (?P<sales>[\d,]+) "
    r"(?:(?!STATEMENTS OF OPERATIONS|Non-GAAP).){1,2200}? "
    r"Net income \$ (?P<ni>[\d,]+)(?: \$ [\d,]+){1,5} "
    r"Earnings per share:? Basic(?: \$ [\d.]+){2,6} "
    r"Diluted (?:\$ )?(?P<eps>\d+\.\d{2})(?: (?:\$ )?[\d.]+){1,5} "
    r"(?:Weighted average number of shares|Number of shares used in per share calculations):? "
    r"Basic (?P<basic>[\d,]+)(?: [\d,]+){1,5} Diluted (?P<shares>[\d,]+)(?= |$)", re.I)


def match(row, doc, today):
    end = row.period_end_date
    if (row.source != "edgar" or row.eps is not None or not (row.period or "").startswith("Q4 ")
            or not row.filed_date or not end <= row.filed_date <= today
            or not end <= doc.date <= min(today, end + timedelta(days=110))
            or not (doc.source_url or "").startswith("https://www.sec.gov/Archives/edgar/data/")
            or not row.shares_outstanding or row.shares_outstanding <= 0):
        return None
    matches = list(_TABLE.finditer(" ".join((doc.content or "").split())))
    if len(matches) != 1:
        return None
    m = matches[0]
    header = m["header"].lower()
    if ("(in millions, except per share amounts)" not in header
            or not re.fullmatch(r"(three months ended twelve months ended|4th qtr\. 3rd qtr\. 4th qtr\. year ended)",
                                header.replace("(in millions, except per share amounts)", "").replace("(unaudited)", "").strip())
            or not m["dates"].startswith(f"{end:%B} {end.day}, {end.year} ")):
        return None

    def units(key):
        return int(m[key].replace(",", "")) * 1_000_000

    shares, eps = units("shares"), float(m["eps"])
    if (units("sales") != row.revenue or units("ni") != row.net_income
            or not 0 < units("basic") <= shares or eps <= 0
            or abs(shares / row.shares_outstanding - 1) > .10
            or abs(eps * shares - row.net_income) > .005 * shares + .5e6 * (1 + eps)):
        return None
    return dict(period=str(end), released=str(doc.date), filed=str(row.filed_date), url=doc.source_url,
                sha256=hashlib.sha256(doc.content.encode()).hexdigest(), eps=eps, diluted=shares,
                original_shares=row.shares_outstanding, shares=max(shares, row.shares_outstanding),
                revenue=row.revenue, net_income=row.net_income)


async def filed_quarter(db, ticker):
    row = await db.scalar(select(Financial).where(Financial.ticker == ticker)
                          .order_by(Financial.period_end_date.desc()).limit(1))
    if not row or row.eps is not None or not (row.period or "").startswith("Q4 "):
        return None
    today = date.today()
    doc = await db.scalar(select(Document).where(
        Document.ticker == ticker, Document.doc_type == "earnings_release",
        Document.date.between(row.period_end_date, today),
        Document.source_url.startswith("https://www.sec.gov/Archives/edgar/data/"))
        .order_by(Document.date.desc(), Document.id.desc()).limit(1))
    return match(row, doc, today) if doc else None
