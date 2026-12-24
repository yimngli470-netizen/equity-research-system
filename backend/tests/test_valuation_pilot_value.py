"""Synthetic arithmetic checks. No database, paid forecast or subject quote."""
import unittest
from datetime import date, timedelta
from decimal import Decimal as D

from app.forecast.model import _add_months, ScenarioPath, compile_scenario
from app.valuation_model.pilot.extension import quarter_ends, validate_forecast
from app.valuation_model.pilot.value import enterprise_terminal, valuate

ANCHOR = date(2026, 9, 30)


def _forecast():
    assumptions = {"scenarios": {}}
    projections = {}
    for name in ("bear", "base", "bull"):
        growth, margin = [0.102331] * 12, [0.175324] * 12
        assumptions["scenarios"][name] = dict(revenue_yoy_path=growth, operating_margin_path=margin)
        projections[name] = dict(quarters=compile_scenario(
            ScenarioPath(growth, margin, 0.8, 0), [10e9]*4, ANCHOR, 1e9))
    return projections, assumptions


def _rows():
    return [dict(q=i, end=_add_months(ANCHOR, 3*i), revenue=100, nopat=20, owner_cash=12,
                 fcff=15) for i in range(1, 13)]


def _price(rows=None, **kwargs):
    options = dict(anchor=ANCHOR, as_of=ANCHOR, shares=10, shares_12=10,
                   surplus=5, surplus_12=5, rate="0.1", growth="0.03",
                   years=8, hold=1, mature_margin="0.16")
    return valuate(_rows() if rows is None else rows, **(options | kwargs))


class ForecastTests(unittest.TestCase):
    def test_original_scenario_paths(self):
        projections, raw = _forecast()
        audit = validate_forecast(projections, raw, actual_revenue=[10e9]*4)
        self.assertEqual(sum(len(a["deltas"]) for a in audit.values()), 36)
        self.assertTrue(audit["base"]["revenue_anchors_verified"])
        self.assertEqual(audit["base"]["deltas"][0]["growth_delta"], D("-0.000031"))
        for field in ("operating_margin_path", "revenue_yoy_path"):
            projections, raw = _forecast()
            raw["scenarios"]["bear"][field].pop()
            with self.assertRaisesRegex(ValueError, "12 explicit"):
                validate_forecast(projections, raw)

    def test_unsupported_fills_and_compiler_mismatch(self):
        for key in ("operating_margin", "revenue_yoy", "revenue", "operating_income", "q"):
            projections, raw = _forecast()
            projections["bull"]["quarters"][-1][key] += 3
            with self.assertRaises(ValueError, msg=key):
                validate_forecast(projections, raw)
        projections, raw = _forecast()
        projections["base"]["adjustments"] = ["padded/truncated to 12"]
        with self.assertRaisesRegex(ValueError, "padded"):
            validate_forecast(projections, raw)

    def test_dates_and_53_weeks(self):
        rows = _rows()
        boundary = ANCHOR
        for i, row in enumerate(rows):
            boundary += timedelta(weeks=14 if i == 3 else 13)
            row["end"] = boundary
        self.assertEqual(len(quarter_ends(rows, anchor=ANCHOR)), 12)
        rows[7]["end"] = rows[6]["end"]
        with self.assertRaises(ValueError):
            _price(rows)
        with self.assertRaises(ValueError):
            _price(rows[:-1])


class ValueTests(unittest.TestCase):
    def test_reinvestment_returns_and_growth(self):
        for growth, roi, expected in (
            (0, ".1", "1000"), (".03", ".1", "1000"),
            (".03", ".2", "1214.29"), (".03", ".08", "892.86")
        ):
            value = enterprise_terminal(100, ".1", growth, roi)
            self.assertEqual(round(value, 2), D(expected))
        for growth, roi in ((".1", ".2"), (".03", ".03")):
            with self.assertRaises(ValueError):
                enterprise_terminal(100, ".1", growth, roi)

    def test_quote_independent_cash_and_last_forecast_quarter(self):
        original = _price()
        changed = _rows()
        changed[-1]["owner_cash"] += 4
        higher = _price(changed)
        self.assertGreater(higher["today"]["per_share"], original["today"]["per_share"])
        self.assertEqual(higher["years"][3]["cash_margin"], D(".13"))
        self.assertEqual(higher["years"][-1]["cash_margin"], higher["mature"]["cash_margin"])
        self.assertEqual(higher["terminal"], higher["mature"]["cash"]/D(".07"))
        with self.assertRaises(TypeError):
            _price(quote=100)
        with self.assertRaises(ValueError):
            _price(debt=1)
        with self.assertRaises(ValueError):
            _price(mature_return=".2")

    def test_same_operating_paths_rolled_claims_only(self):
        fixed, rolled = _price(), _price(shares_12=11, surplus_12=10)
        self.assertEqual(fixed["today"], rolled["today"])
        self.assertEqual(rolled["month_12"]["equity"], fixed["month_12"]["equity"]+5)
        self.assertEqual(rolled["month_12"]["per_share"], rolled["month_12"]["equity"]/11)
        self.assertEqual(rolled["pre_horizon_cash"], 48)
        # Independent fixed-margin perpetuity at the 12th quarter end.
        flat = _price(growth=0, mature_margin=".12")
        self.assertAlmostEqual(flat["today"]["pv_terminal"], D("480")/D("1.1")**8)
        expected_pv = sum(D(12) / D("1.1")**(
            i//4 + D((row["end"] - _add_months(ANCHOR, 12*(i//4))).days) /
            (_add_months(ANCHOR, 12*(i//4+1)) - _add_months(ANCHOR, 12*(i//4))).days
        ) for i, row in enumerate(_rows()))
        self.assertAlmostEqual(flat["today"]["equity"], expected_pv+D("480")/D("1.1")**3+5)

    def test_stub_does_not_prorate_specific_debt(self):
        rows = _rows()
        rows[0].update(owner_cash=81, dated_cash=[dict(date="2026-12-28", amount=-10, rate=".05")])
        result = _price(rows, as_of="2026-12-21")
        service, partial = result["today"]["flows"][:2]
        self.assertEqual(service["cash"], -10)
        self.assertEqual(service["rate"], D(".05"))
        self.assertEqual(partial["cash"], 9)
        self.assertTrue(all(f["date"] > "2027-12-21" for f in result["month_12"]["flows"]))
        rows[0]["dated_cash"][0]["date"] = "2026-11-01"
        self.assertEqual(_price(rows, as_of="2026-12-21")["today"]["flows"][0]["cash"], 9)

    def test_normalization_and_post_horizon_debt(self):
        rows = _rows()
        for row in rows[-4:]:
            row["extension_cash"] = 13
        normalized = _price(rows)
        self.assertEqual(normalized["years"][2]["cash"], 48)
        self.assertEqual(normalized["years"][2]["normalized_margin"], D(".13"))
        self.assertEqual(normalized["years"][3]["cash"], 52)
        result = _price(rows, post_year3_cash=[dict(date="2036-09-30", amount=-100)],
                        post_year3_rate=".05")
        for key, n in (("today", 10), ("month_12", 9)):
            self.assertEqual(result[key]["pv_terminal"], normalized[key]["pv_terminal"])
            self.assertAlmostEqual(normalized[key]["equity"]-result[key]["equity"], 100/D("1.05")**n)
        with self.assertRaises(ValueError):
            _price(rows, post_year3_cash=[dict(date="2029-09-30", amount=-100)])
        del rows[-1]["extension_cash"]
        with self.assertRaises(ValueError):
            _price(rows)

    def test_enterprise_advance_spending_and_margin_bridge(self):
        result = _price(basis="enterprise", initial_return=".3", mature_return=".2",
                        mature_margin=".23", debt=5, debt_12=2)
        path = result["years"] + [result["mature"]]
        for previous, row in zip(path[3:], path[4:]):
            self.assertAlmostEqual(row["nopat"] - previous["nopat"],
                                   row["sales_effect"]+row["margin_effect"])
            self.assertAlmostEqual(previous["reinvestment"]*previous["incremental_return"],
                                   row["sales_effect"])
        self.assertAlmostEqual(result["terminal"], result["mature"]["cash"]/D(".07"))
        self.assertAlmostEqual(result["equal_return_terminal"], result["mature"]["nopat"]*10)
        self.assertEqual(result["today"]["debt"], 5)
        self.assertEqual(result["month_12"]["debt"], 2)

    def test_sensitivity_changes_only_the_extension(self):
        ordinary = _price()
        scenario = _price(extension_growth="0.15")
        self.assertEqual(ordinary["years"][:3], scenario["years"][:3])
        self.assertEqual(ordinary["today"]["flows"][:12], scenario["today"]["flows"][:12])
        self.assertEqual(scenario["years"][3]["growth"], D(".15"))
        self.assertEqual(scenario["mature"]["growth"], D(".03"))
        self.assertGreater(scenario["today"]["per_share"], ordinary["today"]["per_share"])
        for unsupported in (-1, -1.01, 1.01):
            with self.assertRaises(ValueError):
                _price(extension_growth=unsupported)

    def test_unsafe_inputs_fail(self):
        for kwargs in (dict(shares=0), dict(rate=".03"), dict(hold=5), dict(growth="NaN"),
                       dict(as_of="2026-08-30"), dict(mature_margin=None), dict(surplus=-1)):
            with self.assertRaises(ValueError, msg=kwargs):
                _price(**kwargs)
        rows = _rows()
        rows[1]["status"] = "needs_review"
        with self.assertRaises(ValueError):
            _price(rows)
