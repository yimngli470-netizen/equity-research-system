"""Overlapping calendar and rolling capex assumptions in the Q3 2026 forecast."""
from copy import deepcopy
from unittest import TestCase

from app.valuation_model.alphabet_cash import guidance
from app.valuation_model.cash_budget import allocate, CALENDAR_V1, CALENDAR_V2


def spend(rows):
    return sum(q["revenue"] * q["capex_margin"] for q in rows)


class AlphabetRollingTest(TestCase):
    def setUp(self):
        self.rows = [
            dict(end_approx=f"{2026 + (i+3)//4}-{(i+3)%4*3+3:02d}-30", revenue=(140 + 2*i)*1e9)
            for i in range(12)
        ]
        self.terms = dict(operating_cash_margin=[.385, .395, .405], capex_margin=[.466, .423, .36],
                          fy2027_capex_usd=290_000_000_000)
        self.budget = dict(weights=dict(capex_margin=[.19, .23, .24, .15],
                                        operating_cash_margin=[.4, .3, .35, .41]),
                           next_quarter=4, guidance=dict(capex_margin=guidance()))

    def plan(self, policy):
        return allocate(self.rows, self.terms, dict(self.budget, calendar_capex=policy))

    def test_residual_preserves_calendar_and_rolling_dollars(self):
        original = deepcopy((self.rows, self.terms, self.budget))
        new, old = self.plan(CALENDAR_V2), self.plan(CALENDAR_V1)
        self.assertEqual((self.rows, self.terms, self.budget), original)
        self.assertEqual(new[:5], old[:5])
        self.assertEqual(new[8:], old[8:])
        self.assertEqual([q["operating_cash_margin"] for q in old],
                         [q["operating_cash_margin"] for q in new])
        self.assertAlmostEqual(spend(new[:1]), 68.047e9, delta=.01)
        self.assertAlmostEqual(spend(new[1:5]), 290e9, delta=.01)
        self.assertAlmostEqual(spend(new[4:8]), .423 * sum(q["revenue"] for q in new[4:8]), delta=.01)
        self.assertAlmostEqual(spend(new[8:]), .36 * sum(q["revenue"] for q in new[8:]), delta=.01)
        for i, weight in enumerate([.19, .23, .24], 5):
            self.assertAlmostEqual(new[i]["capex_margin"] / new[5]["capex_margin"], weight / .19)

    def test_archived_allocations_replay(self):
        sales = self.plan(CALENDAR_V1)
        legacy = allocate(self.rows, self.terms, self.budget)
        for q in sales[1:5]:
            self.assertAlmostEqual(q["capex_margin"], 290e9 / sum(r["revenue"] for r in sales[1:5]))
        self.assertAlmostEqual(spend(legacy[1:5]), 290e9, delta=.01)
        self.assertAlmostEqual(legacy[1]["capex_margin"] / legacy[2]["capex_margin"], .19 / .23)
        margins = dict(self.terms)
        del margins["fy2027_capex_usd"]
        seasonal = allocate(self.rows, margins, self.budget)
        self.assertEqual(legacy[5:], seasonal[5:])
        self.assertEqual(sales[5:], seasonal[5:])

    def test_unsupported_or_infeasible_allocations_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unknown calendar"):
            self.plan("unknown")
        self.terms["capex_margin"][1] = .05
        with self.assertRaisesRegex(ValueError, "rolling year two budget"):
            self.plan(CALENDAR_V2)
        self.terms["capex_margin"][1] = .99
        with self.assertRaisesRegex(ValueError, "outside the supported range"):
            self.plan(CALENDAR_V2)

    def test_invalid_residual_period_rejected(self):
        self.rows[7]["end_approx"] = "2028-12-30"
        with self.assertRaisesRegex(ValueError, "rolling year two forecast periods"):
            self.plan(CALENDAR_V2)
