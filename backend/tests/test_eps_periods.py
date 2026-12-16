import pytest

from app.measurement.adjusted_eps import extract_issuer_eps, unsupported_claims


def check(claim, release, *, filed="2026-12-09"):
    matches = []
    bad = unsupported_claims([claim], [], extract_issuer_eps(release, "issuer", filed), table_matches=matches)
    return bad, matches


TABLE = ("Non-GAAP EPS grew 100% year-over-year to $3.91. "
         "GAAP Non-GAAP (millions) Q4 26 Q4 25 Change Q4 26 Q4 25 Change "
         "Earnings per common share - diluted $3.22 $1.74 +85% $3.91 $1.95 +101% "
         "GAAP Non-GAAP (millions) FY 26 FY 25 Change FY 26 FY 25 Change "
         "Earnings per common share - diluted $9.31 $4.77 +95% $11.72 $6.82 +72%")
PAIR = "Non-GAAP diluted EPS of $3.91 versus $1.95 (+101%) for Q4 FY26 and $11.72 versus $6.82 (+72%) for FY26"


def test_fiscal_tables_preserve_both_passages_and_rounding_difference():
    bad, matches = check(PAIR, TABLE)
    assert not bad and "Q4" in matches[0]["issuer_quote"]
    assert "FY 26" in matches[0]["additional_quotes"][0]
    assert "100%" in matches[0]["note"] and "101%" in matches[0]["note"]
    assert check(PAIR, TABLE, filed=None)[0]
    assert check(PAIR, TABLE.replace("Q4 26 Q4 25", "Q4 26 Q4 24"))[0]
    assert check(PAIR, TABLE + " " + TABLE)[0]


@pytest.mark.parametrize("bad", ["Q3", "FY25", "$3.22", "100%", "EUR", "72.1%"])
def test_wrong_period_basis_rate_or_currency_never_verified(bad):
    claim = {"Q3": PAIR.replace("Q4", bad), "FY25": PAIR.replace("FY26", bad),
             "$3.22": PAIR.replace("$3.91", bad), "100%": PAIR.replace("101%", bad),
             "EUR": bad + " " + PAIR, "72.1%": PAIR.replace("72%", bad)}[bad]
    assert check(claim, TABLE)[0]


def test_quarter_and_ytd_are_different_columns():
    doc = ("Three Months Ended September 30, % Change Nine Months Ended September 30, % Change "
           "2026 2025 2026 2025 Adjusted earnings per share – diluted $0.18 $0.11 64% $0.43 $0.26 65%")
    line = ("Adjusted earnings per share – diluted of $0.18 versus $0.11 (+64%) for the quarter "
            "and $0.43 versus $0.26 (+65%) for nine months.")
    assert check(line, doc)[1]
    assert check(line.replace("nine", "six"), doc)[0]
    assert check(line.replace("0.18", "0.43"), doc)[0]
    direct = "Q3: the issuer's own matching-period adjusted EPS comparison is positive."
    assert check(direct, doc)[1]
    assert check(direct.replace("Q3", "Q2"), doc)[0]
    assert check(direct, doc.replace("$0.18", "$0.08"))[0]


def test_adjustment_exclusion_supports_caution_only():
    doc = ("Three Months Ended September 30, Nine Months Ended September 30, 2026 2025 2026 2025 "
           "Non-GAAP diluted earnings per share $0.33 $0.45 $1.12 $1.14 "
           "We excluded restructuring charges resulting from the 2026 Restructuring Plan from Non-GAAP net income. "
           "Restructuring charges (2) 5 — 9 — Adjustment for income taxes 3 Non-GAAP net income")
    line = ("Non-GAAP diluted EPS of $0.33 versus $0.45 adds a 2026-only restructuring exclusion, "
            "so adjusted EPS growth on a constant definition is unknown.")
    assert len(check(line, doc)[1][0]["additional_quotes"]) == 2
    assert check(line.replace("unknown", "negative"), doc)[0]
    assert check(line, doc.replace("5 —", "5 3"))[0]
    assert check(line, doc.replace("2026 Restructuring", "2025 Restructuring"))[0]


def test_calendar_adjustment_cannot_replace_reported_or_next_year_growth():
    doc = ("Adjusted EPS increased 18% to $7.02 from $5.93 in fiscal 2025. "
           "We had 16% adjusted EPS growth, excluding the 53rd week. Fiscal 2026 results had one additional week. "
           "We expect double-digit growth in adjusted EPS in fiscal 2027, excluding the impact of the 53rd week.")
    line = "FY2026 16% adjusted EPS growth ex-53rd week, with FY2027 guided to double-digit adjusted EPS growth ex-53rd week."
    assert check(line, doc)[1]
    assert check(line.replace("16%", "18%"), doc)[0]
    assert check(line.replace("FY2027", "FY2028"), doc)[0]
    assert check("Q3 " + line, doc)[0]
    assert check("Adjusted EPS $7.02 vs $5.93 (+18%, ~16% ex-53rd week)", doc)[1]


def test_guidance_requires_both_separate_passages_and_matching_year():
    row = "Diluted earnings per share: GAAP $ 0.70 $ 0.52 Non-GAAP $ 1.18 $ 0.79"
    forecast = "Adjusted EPS: $4.84 to $5.16*, growth of 52% at the midpoint"
    doc = (f"Three-Month Periods Ended September 25, 2026 September 26, 2025 {row}. "
           f"Updated Fiscal Year 2027 Guidance {forecast}")
    line = f"'{row}' with FY2027 guided at '{forecast}'."
    assert check(line, doc)[1]
    assert check(line.replace("2027", "2026"), doc)[0]
    assert check(line.replace("52%", "50%"), doc)[0]
    assert check(line, doc.replace("2025", "2024"))[0]


def test_a_valuation_denominator_is_not_an_eps_change():
    line = "With revenue down, at 12x about $3.40 of adjusted EPS, the company is worth $41."
    assert check(line.replace("revenue down", "a debt increase"), "")[0] == []
    assert check(line.replace("of adjusted EPS", "of adjusted EPS vs $3.10"), "")[0]
