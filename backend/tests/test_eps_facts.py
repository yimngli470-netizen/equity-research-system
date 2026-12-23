"""Issuer evidence must identify the measure, comparison columns and quarter."""
from unittest import TestCase

from app.measurement.eps_facts import Fact, basis_change, extract_facts


_GLW = (
    "Q3 2026 Q2 2026 Q3 2025 Q/Q Y/Y Core Sales $5,081 $4,738 $4,272 7 % 19 % "
    "Core Net Income $795 $680 $585 17 % 36 % Core EPS $0.91 $0.78 $0.67 17 % 36 %"
)
_CHANGE = (
    "The prior constant-currency adjustment and the current adjustment for hedged exposures "
    "are distinct non-GAAP adjustments determined using different methodologies and reflect "
    "different foreign currency hedging approaches in the periods presented. "
    "Prior-period amounts have not been recast to the current-period presentation."
)
_ISRG = (
    "Third quarter 2026 non-GAAP* net income attributable to Intuitive Surgical, Inc. was "
    "$1.05 billion, or $3.00 per diluted share, compared with $867 million, or $2.40 "
    "per diluted share, in the third quarter of 2025."
)
_FIVE = (
    "Three Months Ended Nine Months Ended September 30, 2026 June 30, 2026 "
    "September 30, 2025 September 30, 2026 September 30, 2025 "
    "GAAP net income per share attributable to Intuitive Surgical, Inc. - diluted "
    "$ 1.49 $ 2.29 $ 1.95 $ 6.07 $ 5.67 "
    "Non-GAAP net income per share attributable to Intuitive Surgical, Inc. - diluted "
    "$ 3.00 $ 2.80 $ 2.40 $ 8.30 $ 6.40"
)


class IssuerFactsTest(TestCase):
    def test_issuer_printed_yoy_column_and_methodology(self):
        release = _GLW + " (1) Notes. " + _CHANGE
        self.assertEqual(extract_facts(release, "2026-10-27"),
                         (Fact("core EPS", "Q3 2026", .91, .67, 36, _GLW, _CHANGE),))
        self.assertEqual(basis_change(_CHANGE), _CHANGE)
        self.assertIsNone(basis_change(_CHANGE.replace("have not been", "have been")))
        self.assertIsNone(basis_change("Adjusted EPS rose. Prior segment data were not recast."))

    def test_prose_or_table_locates_same_quarter_not_sequential_or_ytd(self):
        for text, quote in ((_ISRG, _ISRG), (_FIVE, _FIVE), (_FIVE + " " + _ISRG, _ISRG)):
            with self.subTest(quote=quote):
                self.assertEqual(extract_facts(text, "2026-10-20"),
                                 (Fact("non-GAAP diluted EPS", "Q3 2026", 3, 2.4, None, quote, None),))

    def test_inconsistent_duplicate_requires_review(self):
        self.assertFalse(extract_facts(_ISRG + " " + _FIVE.replace("$ 2.40", "$ 2.10"), "2026-10-20"))

    def test_ambiguous_or_stale_quarters_and_wrong_units(self):
        for release in (
            _ISRG.replace("third quarter of", "second quarter of"),
            _ISRG.replace("non-GAAP*", "GAAP"),
            _ISRG.replace("$2.40", "C$2.40"),
            _ISRG.replace("2025", "2024"),
            "Hypothetical " + _ISRG,
            _GLW.replace("Q2 2026", "Q1 2026"),
            _GLW.replace("Q/Q Y/Y", "Y/Y Q/Q"),
            _GLW.replace("17 % 36 %", "36 % 17 %"),
            _GLW.replace("$0.78", "$0.70"),
            "Amounts in CAD. " + _GLW,
            _GLW.replace("Core EPS", "GAAP EPS"),
            _GLW.replace("Core EPS", "EPS"),
            _FIVE.replace("June 30, 2026", "March 31, 2026"),
            _FIVE.replace("September 30, 2025", "September 30, 2024", 1),
            _FIVE.replace(" $ 6.40", ""),
            _FIVE.replace("Non-GAAP", "Years Ended Non-GAAP"),
            _FIVE.replace("Non-GAAP", "Constant-currency Non-GAAP"),
            _FIVE.replace("Non-GAAP", "GAAP"),
            _FIVE.replace("- diluted", "- basic"),
            _FIVE.replace("September 30,", "September 31,"),
        ):
            with self.subTest(release=release):
                self.assertFalse(extract_facts(release, "2026-10-27"))
        for filed in ("", "2026-09-01", "2023-10-20", "2027-10-27"):
            self.assertFalse(extract_facts(_GLW + " " + _ISRG + " " + _FIVE, filed))

    def test_explicit_fiscal_heading_qualifies_unlabelled_eps_row_only_in_its_block(self):
        heading = "Non-GAAP ($ in millions) Q1 FY27 Q4 FY26 Q1 FY26 Q/Q* Y/Y* "
        row = "Diluted earnings per share $2.00 $1.60 $1.00 25 % 100 %"
        self.assertEqual(extract_facts(heading + row, "2026-05-30"),
                         (Fact("non-GAAP diluted EPS", "Q1 2027", 2, 1, 100, heading + row, None),))
        self.assertFalse(extract_facts(heading.replace("Non-GAAP", "GAAP") + row, "2026-05-30"))
        self.assertFalse(extract_facts(heading.replace("Q4 FY26", "Q4 FY27") + row, "2026-05-30"))

    def test_quarter_with_four_ytd_cells_and_footnotes(self):
        text = ("Three Months Ended Nine Months Ended September 30, 2026 September 30, 2025 "
                "September 30, 2026 September 30, 2025 Non-GAAP net income per share - diluted "
                "(2)(3) $ 1.00 $ 0.95 $ 2.87 $ 2.57")
        self.assertEqual(extract_facts(text, "2026-10-28"),
                         (Fact("non-GAAP diluted EPS", "Q3 2026", 1, .95, None, text, None),))

    def test_shared_dates_and_reported_vs_calculated_rate(self):
        text = ("Three Months Ended September 30, % Change Nine Months Ended September 30, % Change "
                "2026 2025 2026 2025 Adjusted earnings per share – diluted $ 0.18 $ 0.11 64 % $ 0.43 $ 0.26 65 %")
        self.assertEqual(extract_facts(text, "2026-10-27"),
                         (Fact("adjusted diluted EPS", "Q3 2026", .18, .11, 64, text, None),))
        self.assertFalse(extract_facts(text.replace("% Change ", ""), "2026-10-27"))

    def test_direct_comparison_decline_preserves_printed_values(self):
        text = "Q3 2026 adjusted EPS was $1.30 versus $1.75 in Q3 2025."
        self.assertEqual(extract_facts(text, "2026-10-20"),
                         (Fact("adjusted EPS", "Q3 2026", 1.30, 1.75, None, text, None),))

    def test_parallel_fiscal_blocks_bind_non_gaap_only(self):
        text = ("Quarterly Financial Results (in millions, except per share amounts) GAAP (1) Non-GAAP (2) "
                "FQ1-27 FQ4-26 FQ1-26 FQ1-27 FQ4-26 FQ1-26 Revenue $ 63,613 $ 54,229 $ 13,643 "
                "$ 63,613 $ 54,229 $ 13,643 Diluted earnings per share 41.19 32.87 4.60 39.93 33.34 4.77")
        self.assertEqual(extract_facts(text, "2026-12-17"),
                         (Fact("non-GAAP diluted EPS", "Q1 2027", 39.93, 4.77, None, text, None),))
        for invalid in (text.replace("FQ1-26", "FQ2-26", 1), text.replace("FQ4-26", "FQ4-27"),
                        text.replace("GAAP (1) Non-GAAP (2)", "Non-GAAP (1) GAAP (2)"),
                        text.replace("Revenue $", "Revenue €"), text + " 1.25"):
            self.assertFalse(extract_facts(invalid, "2026-12-17"))

    def test_ascending_year_headers_bind_later_column_and_optional_growth(self):
        summary = ("Three Months Ended September 30, (In millions, except percentages and per share amounts) "
                   "2025 2026 % Change % Change (Constant Currency (1) ) GAAP Diluted EPS $ 3.11 $ 0.25 (92) % "
                   "Non-GAAP EPS (1) $ 0.65 $ 0.88 35 %")
        bridge = ("Three Months Ended September 30, Nine Months Ended September 30, 2025 2026 2025 2026 "
                  "Non-GAAP EPS (2) $ 0.65 $ 0.88 $ 1.74 $ 2.40")
        self.assertEqual(extract_facts(bridge, "2026-11-04"),
                         (Fact("non-GAAP EPS", "Q3 2026", .88, .65, None, bridge, None),))
        self.assertEqual(extract_facts(summary + " " + bridge, "2026-11-04"),
                         (Fact("non-GAAP EPS", "Q3 2026", .88, .65, 35, summary, None),))
        for invalid in (summary.replace("35 %", "29 %"), summary.replace("2025 2026", "2026 2025"),
                        summary.replace("September 30", "September 31"),
                        bridge.replace("2025 2026", "2026 2025", 1)):
            self.assertFalse(extract_facts(invalid, "2026-11-04"))
