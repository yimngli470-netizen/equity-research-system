"""Offline NVIDIA historical prices, separate from the judge's forward estimates."""
import csv
from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.valuation_model import model_replay as replay

CSV = Path(replay.__file__).with_name("nvidia_filings.csv")
STOCK = SimpleNamespace(ticker="NVDA", archetype="secular-grower", sector="Technology")


def history():
    with CSV.open() as src:
        return [(date.fromisoformat(row["filed"]) + timedelta(days=1), 10. + i)
                for i, row in enumerate(csv.DictReader(src))]


class NvidiaReplay(TestCase):
    def test_issuer_history_and_extra_week_without_previous_close(self):
        panel = replay.nvidia_panel(replay.Quotes(history()))
        self.assertEqual(len(panel), 44)
        self.assertTrue(all(r["period"] < r["filed"] < r["date"] for r in panel))
        last = panel[-1]
        self.assertEqual(last["netdebt"], -21141)
        self.assertEqual(last["fcf"], 158863 - 10140)
        self.assertEqual(last["shares"], 24186)
        self.assertAlmostEqual(last["operating"], 239090 * .83)
        self.assertAlmostEqual(last["run_operating"], 77520 * 4 * .83)
        self.assertAlmostEqual(last["run_growth"], 4 * 115844 / 361808 - 1)
        sparse = replay.nvidia_panel(replay.Quotes([(date(2021, 3, 1), 14)]))
        self.assertEqual(len(sparse), 1)
        self.assertEqual(sparse[0]["quarter_days"], 98)
        self.assertAlmostEqual(sparse[0]["run_sales"], 5003 * 52 / 14)
        self.assertAlmostEqual(sparse[0]["run_operating"], 1507 * .83 * 52 / 14)

    def test_forward_only_constant_multiples_and_run_rate_growth(self):
        panel = replay.nvidia_panel(replay.Quotes(history()))
        r, prior = panel[-1], panel[-9:-1]
        models = replay.estimates(r, prior)
        for key, factor in (("nvRunPE", 4 * 77520 / 239090), ("nvRunSales", 4 * 115844 / 361808)):
            self.assertIsNone(models[key][0])
            self.assertAlmostEqual(models[key][1], r["price"] * factor)
        mult = replay.multiple(prior, "sales")
        self.assertAlmostEqual(models["sales"][0], mult * 361808 / 24186)
        self.assertAlmostEqual(models["sales"][1], mult * 4 * 115844 / 24186)
        for margin in (30, 40, 50):
            self.assertEqual(models[f"nvDcf{margin}"], replay.value_dcf(
                r, margin / 100, growth=4 * 115844 / 361808 - 1))
        self.assertNotIn("dcf30", models)
        self.assertNotIn("nvRunPE", replay.estimates(dict(r, run_operating=-10), prior))
        self.assertNotIn("nvRunSales", replay.estimates(dict(r, run_sales=None), prior))

    def test_matched_flat_benchmark_and_no_future_input(self):
        prices = history()
        first = prices[8][0]
        target = replay.anniversary(first, 1)
        prefix = replay.report(STOCK, [], prices[:9])["points"]
        self.assertEqual(len(prefix), 1)
        self.assertEqual(prefix[0]["models"]["flat"], [17., 18.])
        self.assertIsNone(prefix[0]["outcomes"][0])
        completed = prices + [(target, 300.)]
        later = replay.report(STOCK, [], completed)
        self.assertEqual(len(later["points"]), 36)
        self.assertEqual(later["points"][0]["models"], prefix[0]["models"])
        self.assertEqual(later["points"][0]["outcomes"][0], 300.)
        for window in (0, 4, 8, 12):
            points = replay.report(STOCK, [], completed, window)["points"]
            matched = [p for p in points if p["outcomes"][0] is not None]
            self.assertTrue(matched)
            for p in matched:
                for key in ("flat", "nvRunPE", "nvRunSales", "nvDcf30", "nvDcf40", "nvDcf50", "sales"):
                    self.assertGreater(p["models"][key][1], 0)

    def test_post_filing_closes_only_and_no_later_splice(self):
        filed = date(2026, 12, 9)
        self.assertFalse(replay.nvidia_panel(replay.Quotes([(filed, 90), (filed + timedelta(days=8), 91)])))
        future = SimpleNamespace(period_end_date=date(2027, 1, 31), filed_date=date(2027, 2, 26))
        report = replay.report(STOCK, [future], history() + [(date(2027, 3, 1), 42.)])
        self.assertEqual(report["points"][-1]["period"], date(2026, 10, 25))
        self.assertEqual(report["lastStatement"], future.period_end_date)

    def test_reject_corrupt_share_units(self):
        prices = history()
        broken = CSV.read_text().replace(",24186,361808,", ",2418.6,361808,")
        with patch.object(Path, "open", return_value=StringIO(broken)):
            with self.assertRaisesRegex(ValueError, "Inconsistent NVIDIA"):
                replay.nvidia_panel(replay.Quotes(prices))
