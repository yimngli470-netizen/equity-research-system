"""An EDGAR exhibit is attributable only after the issuer, accession and quarter match."""
from datetime import date

import pytest

from app.measurement import adjusted_eps
from app.measurement.eps_review import assess, judge_context
from app.models.document import Document
from app.models.financial import Financial


class ReviewDate(date):
    @classmethod
    def today(cls):
        return date(2026, 12, 26)


DAY = date(2026, 11, 9)
BASE = "https://www.sec.gov/Archives/edgar/data/9876/000000987626000001/"
PROSE = ("Adjusted (non-GAAP) Operating Earnings for the third quarter of 2026 increased to "
         "$4.18 per share from $3.12 per share in the third quarter of 2025.")
TABLE = ("Three Months Ended September 30, 2026 2025 (In millions, except per share data) "
         "Earnings Per Share (a) Earnings Per Share (a) GAAP Net Income $ 440 $ 4.40 $ 310 $ 3.10 "
         "Adjusted (non-GAAP) Operating Earnings $ 418 $ 4.18 $ 312 $ 3.12 ___ "
         "(a) Amounts may not sum due to rounding. Earnings per share amount is based on "
         "average diluted common shares outstanding of 100 million.")


def test_operating_comparison_requires_both_disclosures():
    result = adjusted_eps.extract_issuer_eps(PROSE + " " + TABLE, BASE + "release.htm", DAY)
    assert len(result.facts) == 1
    assert "Q3 2026 adjusted operating diluted EPS 4.18 vs 3.12" in judge_context(result)
    assert PROSE in result.context()
    report = dict(synthesis="Q3 2026 adjusted operating EPS was $4.18 versus $3.12.")
    assert assess(report, result)["adjusted_eps_review"]["status"] == "verified"
    report["synthesis"] = report["synthesis"].replace("4.18", "4.40")
    assert assess(report, result)["adjusted_eps_review_required"]


@pytest.mark.parametrize("text", [
    PROSE, TABLE, PROSE.replace("increased", "decreased") + " " + TABLE,
    PROSE.replace("third quarter of 2025", "second quarter of 2025") + " " + TABLE,
    PROSE + " " + TABLE.replace("4.18", "4.21"),
    PROSE + " " + TABLE.replace("September", "December"),
    PROSE + " " + TABLE.replace("diluted", "basic"),
    PROSE + " " + TABLE + " " + TABLE,
    "Hypothetical " + PROSE + " " + TABLE,
])
def test_no_support_from_wrong_period_or_conflicting_prose(text):
    assert not adjusted_eps.extract_issuer_eps(text, BASE + "release.htm", DAY).facts


@pytest.mark.asyncio
async def test_joint_filing_fallback_needs_current_issuer_and_linked_primary(db, monkeypatch):
    monkeypatch.setattr(adjusted_eps, "date", ReviewDate)
    company = Financial(ticker="JNT", source="edgar", period="Q3 FY2026", filed_date=DAY,
                        source_url=BASE.replace("000001/", "000002/") + "10q.htm",
                        period_end_date=date(2026, 9, 30))

    def filed(kind, path, content):
        return Document(ticker="JNT", doc_type=kind, title=path, source_url=BASE+path, content=content, date=DAY)

    exhibit = filed("current_exhibit", "release.htm", "EX-99.1 Joint reports third quarter 2026 results. "
                    + PROSE + " " + TABLE)
    primary = filed("current_report", "filing.htm", "Item 2.02. Results for the quarter ended September 30, 2026. "
                    "Exhibits 99.1 Press release")
    db.add_all([company, exhibit])
    assert not (await adjusted_eps.latest_issuer_eps(db, "JNT")).url
    db.add(primary)
    result = await adjusted_eps.latest_issuer_eps(db, "JNT")
    assert result.url == exhibit.source_url and result.facts[0].quote == PROSE
    primary.source_url = BASE.replace("000001/", "000002/") + "other.htm"
    assert not (await adjusted_eps.latest_issuer_eps(db, "JNT")).url
    primary.source_url = BASE + "filing.htm"
    company.source_url = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000009875.json"
    assert not (await adjusted_eps.latest_issuer_eps(db, "JNT")).url
    company.source_url = "https://data.sec.gov/api/xbrl/companyfacts/CIK0000009876.json"
    assert (await adjusted_eps.latest_issuer_eps(db, "JNT")).url == exhibit.source_url
    db.add(filed("current_exhibit", "second.htm", exhibit.content))
    assert not (await adjusted_eps.latest_issuer_eps(db, "JNT")).url
    db.add(filed("earnings_release", "direct.htm", exhibit.content))
    assert (await adjusted_eps.latest_issuer_eps(db, "JNT")).url == BASE+"direct.htm"
