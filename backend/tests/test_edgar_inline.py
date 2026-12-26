"""Joint-filer interim recovery must be complete, reconciled and issuer specific."""
from datetime import date
from types import SimpleNamespace

import pytest

from app.ingestion import edgar_inline as ix

PREVIOUS = SimpleNamespace(fy=2026, fp="Q2", period_end_date=date(2026, 6, 30), filed_date=date(2026, 8, 6))
END = date(2026, 9, 30)
TODAY = date(2026, 12, 26)


def documents():
    ytd = {**dict(zip(ix.PROFIT, [600, 120, 90])), ix.OCF: 140, ix.CAPEX: 60}
    latest = dict(zip(ix.PROFIT, [200, 40, 30]))
    previous = {**dict(zip(ix.PROFIT, [400, 80, 60])), ix.OCF: 90, ix.CAPEX: 35}
    facts = {"us-gaap": {tag: {"units": {"USD": [dict(fy=2026, fp="Q2", start="2026-01-01",
        end="2026-06-30", filed="2026-08-06", form="10-Q", val=value*10**6)]}} for tag, value in previous.items()}}
    xml = ['<html xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL">']
    for key, start in [("y", "2026-01-01"), ("q", "2026-07-01"), ("i", None),
                       ("subsidiary", "2026-07-01"), ("other", "2026-07-01")]:
        period = (f"<xbrli:startDate>{start}</xbrli:startDate><xbrli:endDate>{END}</xbrli:endDate>"
                  if start else f"<xbrli:instant>{END}</xbrli:instant>")
        entity = "0000000124" if key == "other" else "0000000123"
        segment = "<xbrli:segment/>" if key == "subsidiary" else ""
        xml.append(f'<xbrli:context id="{key}"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">'
                   f'{entity}</xbrli:identifier>{segment}</xbrli:entity><xbrli:period>{period}</xbrli:period></xbrli:context>')
    xml.append('''<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
    <xbrli:unit id="shares"><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unit>
    <xbrli:unit id="per"><xbrli:divide>
        <xbrli:unitNumerator><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unitNumerator>
        <xbrli:unitDenominator><xbrli:measure>xbrli:shares</xbrli:measure></xbrli:unitDenominator>
    </xbrli:divide></xbrli:unit>''')
    for tag, value in dict(DocumentType="10-Q", DocumentPeriodEndDate=END, EntityCentralIndexKey="0000000123",
                           DocumentFiscalPeriodFocus="Q3", DocumentFiscalYearFocus=2026).items():
        xml.append(f'<ix:nonNumeric name="dei:{tag}" contextRef="y">{value}</ix:nonNumeric>')
    for ctx, values in [("y", ytd), ("q", {**latest, ix.DILUTED: 15, ix.EPS: 2.00}),
                        ("i", {**dict(zip(ix.BALANCE, [12, 1200, 1200, 500, 2, 10, 100])), ix.SHARES: 14}),
                        ("subsidiary", {"Revenues": 123}), ("other", {"Revenues": 999})]:
        for tag, number in values.items():
            unit = "per" if tag == ix.EPS else "shares" if tag in (ix.DILUTED, ix.SHARES) else "usd"
            scale = 'scale="0" decimals="2"' if tag == ix.EPS else 'scale="6" decimals="-6"'
            xml.append(f'<ix:nonFraction name="us-gaap:{tag}" unitRef="{unit}" contextRef="{ctx}" '
                       f'{scale}>{number}</ix:nonFraction>')
    return ("".join(xml) + "</html>").encode(), facts


def test_reconciled_interim():
    xml, facts = documents()
    v = ix.reconcile(xml, 123, facts, PREVIOUS, END)
    assert v["fp"] == "Q3" and v["revenue"] == 200e6 and v["free_cash_flow"] == 25e6
    assert v["shares_outstanding"] == 15e6 and v["total_debt"] == 112e6
    assert "stock_based_comp" not in v and "gross_profit" not in v
    facts["us-gaap"][ix.OCF]["units"]["USD"][0]["filed"] = "2026-08-07"
    with pytest.raises(ValueError):
        ix.reconcile(xml, 123, facts, PREVIOUS, END)


@pytest.mark.parametrize("before,after", [
    (b">200<", b">199<"), (b">2.0<", b">4.0<"), (b"iso4217:USD", b"iso4217:EUR"),
    (b"0000000123", b"0000000111"), (b">1200<", b">300<"), (b"<html", b"<!DOCTYPE html><html"),
    (b'scale="6"', b'scale="9"'), (b'contextRef="other"', b'contextRef="q"'),
    (b">Q3<", b">Q2<"), (b">60<", b">12<"),
])
def test_inconsistent_interim(before, after):
    xml, facts = documents()
    assert before in xml
    with pytest.raises((KeyError, ValueError)):
        ix.reconcile(xml.replace(before, after, 1), 123, facts, PREVIOUS, END)


def test_original_filing_only():
    recent = dict(form=["10-Q"], reportDate=[str(END)], filingDate=["2026-11-09"], isInlineXBRL=[1],
                  accessionNumber=["0000000123-26-000001"], primaryDocument=["abc.htm"])
    filed, url = ix.filing(recent, 123, END, TODAY)
    assert str(filed) == "2026-11-09" and url.endswith("/123/000000012326000001/abc.htm")
    for patch in [dict(primaryDocument=["../abc.htm"]), dict(form=["10-Q/A"]), dict(isInlineXBRL=[0]),
                  dict(filingDate=["2027-01-10"]), dict(form=["10-Q/A", "10-Q"], reportDate=[str(END)]*2)]:
        with pytest.raises(ValueError):
            ix.filing({**recent, **patch}, 123, END, TODAY)


async def test_only_fetch_for_single_missing_issuer_quarter(monkeypatch):
    from app.ingestion import edgar, earnings_disclosures

    docs = []
    calls = []

    async def releases(db, ticker, today):
        return docs

    def stub(cik, facts, previous, end, today):
        calls.append(end)
        raise ValueError("Conflicting inline amounts")

    monkeypatch.setattr(earnings_disclosures, "earnings_evidence", releases)
    monkeypatch.setattr(edgar, "_fetch_inline", stub)

    async def attempt():
        return await edgar._next_inline_quarter(None, "TEST", 123, {}, PREVIOUS, TODAY)

    assert await attempt() is None
    docs.append(dict(kind="earnings_release", source_url="https://www.sec.gov/Archives/edgar/data/1234/other.htm",
                     period_end=str(END), date="2026-11-09"))
    assert await attempt() is None and not calls
    docs[0]["source_url"] = "https://www.sec.gov/Archives/edgar/data/123/release.htm"
    assert await attempt() is None and calls == [END]


async def test_supplemental_statement_inserted_once_without_replacing_prior_inline_row(db, monkeypatch):
    from unittest.mock import AsyncMock
    from sqlalchemy import select
    from app.assessments import decision_actuals
    from app.ingestion import edgar
    from app.models.financial import Financial

    monkeypatch.setattr(edgar, "get_cik", lambda t: 123)
    monkeypatch.setattr(edgar, "capture_day", lambda stamp: TODAY)
    monkeypatch.setattr(edgar, "fetch_companyfacts", lambda cik: {"cik": cik, "facts": {}})
    monkeypatch.setattr(edgar, "extract_quarters", lambda t, facts: [edgar.EdgarQuarter(**vars(PREVIOUS))])
    monkeypatch.setattr(decision_actuals, "capture_actuals", AsyncMock())
    url = "https://www.sec.gov/Archives/edgar/data/123/statement.htm"
    q = edgar.EdgarQuarter(2026, "Q3", END, date(2026, 11, 9), revenue=100.)
    fetch = AsyncMock(return_value=(q, url))
    monkeypatch.setattr(edgar, "_next_inline_quarter", fetch)
    assert await edgar.ingest_financials_edgar(db, "QUAL") == 2
    q.revenue = 50.
    assert await edgar.ingest_financials_edgar(db, "QUAL") == 1
    fetch.assert_awaited_once()
    row = await db.scalar(select(Financial).where(Financial.ticker == "QUAL", Financial.period_end_date == END))
    assert row.source_url == url and row.revenue == 100. and row.as_of == TODAY
