"""Pre-open data tests on synthetic copies only. No network, real jobs or paper writes."""
from datetime import timedelta
import unittest
from unittest.mock import patch

import paper_technical_review as runner
import test_paper_technical_phase as fixtures
from paper_technical_review import f, m, o, p, data


class MarketPolicy(unittest.TestCase):
    def setUp(self):
        self.env = fixtures.TechnicalPhaseTests()
        self.addCleanup(self.env.doCleanups)
        self.env.setUp()
        self.clock = self.enterContext(patch.object(runner, "datetime"))
        self.sleeps = self.enterContext(patch.object(data, "time")).sleep
        self.sleeps.side_effect = self.advance
        self.set_day("2026-12-19")
        self.assertEqual(runner.run("admit")["status"], "admitted")
        self.set_day(p.FIRST)
        self.env.collect.side_effect = self.capture
        self.missing = [set()]
        self.prior = f.read(o.ROOT / "days" / p.ANCHOR / "result.json")["accounts"]["014"]
        self.pending = self.prior["pending"][0]["symbol"]

    def set_day(self, day):
        self.env.set_day(day)
        self.clock.now.return_value = self.env.clocks[0].now.return_value

    def advance(self, seconds):
        self.env.stamp.return_value = (data.now() + timedelta(seconds=seconds)).isoformat()

    def capture(self, folder, session, cfg, binary):
        missing = self.missing[min(len(self.missing), int(folder.name))-1]
        if isinstance(missing, Exception):
            raise missing
        # Use the same synthetic bars as the anchor. Preserve drops in the source receipt.
        with patch.object(f, "write_once"):
            raw = self.env.candles(folder, session, cfg, binary)
        if callable(missing):
            missing(raw)
        else:
            for symbol in missing:
                del raw["features"][symbol]
                raw["gaps"][symbol] = "missing"
        f.write_once(folder / "prices.json", raw)
        return raw

    def review(self, status):
        r = runner.run("tick")
        self.assertFalse(r["errors"], r["errors"])
        self.assertEqual(r["market"]["status"], status)
        return r

    def test_first_complete_stops_collection(self):
        r = self.review("complete")
        self.assertEqual(self.env.collect.call_count, 1)
        self.assertEqual(self.env.host.call_count, 4)
        self.assertEqual(sorted(r["market"]["required"]), sorted(["SPY", self.pending]))
        self.sleeps.assert_not_called()
        self.assertFalse(runner.run("verify")["errors"])
        self.assertEqual(runner.run("tick")["studies"]["010"]["status"], "already_recorded")
        self.assertEqual(self.env.collect.call_count, 1)
        self.assertEqual(self.env.host.call_count, 4)

    def test_partial_is_shared_and_excluded_name_can_return(self):
        self.missing = [{"SPY"}, {"ASML"}, {"ASML", "XLK"}]
        r = self.review("partial")
        self.assertEqual([item["status"] for item in r["market"]["attempts"]], ["blocked", "partial", "partial"])
        self.assertEqual(self.env.collect.call_count, 3)
        self.assertEqual([a.args[0] for a in self.sleeps.call_args_list], [300., 300.])
        self.assertEqual(self.env.host.call_count, 4)
        folder = f.RUN / "days" / p.FIRST
        row = f.read(folder / "result.json")
        self.assertEqual(set(row["gaps"]), {"ASML", "XLK"})
        self.assertNotIn("ASML", row["booked_observations"])
        self.assertIn("XLK", row["booked_observations"])  # preserve pre-gap pins
        self.assertTrue((folder / "captures/1/prices.json").is_file())
        screens = []
        requests = [file for root in (f.RUN, m.ROOT, o.ROOT)
                    for file in (root / "days" / p.FIRST).rglob("jobs/*/request.json")]
        self.assertEqual(len(requests), 4)
        for file in requests:
            packet = f.model.load(file)["prompt"]["observations"]
            rules = packet["policy"]
            self.assertEqual(rules["excluded_unavailable_today"], ["ASML", "XLK"])
            self.assertNotIn("ASML", rules["universe"])
            self.assertEqual(rules["universe"]["AMAT"], "XLK")
            self.assertNotIn("XLK", rules["context_symbols"])
            self.assertEqual(len(packet["features"]), 45)
            self.assertNotIn("ASML", packet["candidate_rank_order"])
            screens.append(packet["features"])
        self.assertTrue(all(view == screens[0] for view in screens))
        self.assertTrue(all("ASML" not in {order["symbol"] for order in b["pending"]} for b in row["accounts"].values()))
        self.set_day("2026-12-22")
        self.missing = [set()]
        self.review("complete")
        self.assertFalse(runner.run("verify")["errors"])
        self.assertEqual(self.env.collect.call_count, 4)

    def test_transport_retry_then_success_and_no_analyst_retry(self):
        self.missing = [TimeoutError(), set()]
        self.env.host.side_effect = RuntimeError("analyst failed")
        r = self.review("complete")
        self.assertEqual(self.env.collect.call_count, 2)
        self.assertEqual(self.env.host.call_count, 4)
        self.assertEqual(r["studies"]["010"]["assessment"], "failed")
        self.assertFalse(runner.run("verify")["errors"])
        runner.run("tick")
        self.assertEqual(self.env.host.call_count, 4)

    def test_pending_companion_blocks_everyone_and_no_backfill(self):
        self.missing = [{self.pending}]
        r = self.review("blocked")
        self.assertEqual(r["market"]["attempts"][-1]["required_missing"], [self.pending])
        self.assertEqual(runner.run("tick")["studies"]["010"]["status"], "attempt_already_recorded")
        self.assertEqual(self.env.collect.call_count, 3)
        self.env.host.assert_not_called()
        self.assertFalse(runner.run("verify")["errors"])
        self.set_day("2026-12-22")
        self.missing = [set()]
        self.review("complete")
        for root in (f.RUN, m.ROOT, o.ROOT):
            self.assertFalse((root / "days" / p.FIRST).exists())
        paired = f.read(o.ROOT / "days/2026-12-22/result.json")
        self.assertEqual(paired["accounts"]["014"]["positions"][self.pending]["entry_session"], p.ANCHOR)
        self.assertTrue((f.RUN / "attempts" / p.FIRST / "failure.json").is_file())

    def test_held_after_fill_and_random_positions_are_mandatory(self):
        self.review("complete")
        row = f.read(f.RUN / "days" / p.FIRST / "result.json")
        order = row["accounts"]["random"]["pending"][0]["symbol"]
        self.set_day("2026-12-22")
        self.missing = [{self.pending, order}]
        r = self.review("blocked")
        self.assertEqual(r["market"]["attempts"][-1]["required_missing"], sorted({self.pending, order}))
        self.assertEqual(self.env.host.call_count, 4)

    def test_do_not_fall_back_to_earlier_attempt(self):
        self.missing = [{"ASML"}, {"AMAT"}, {"SPY"}]
        r = self.review("blocked")
        self.assertEqual(r["market"]["attempts"][-1]["required_missing"], ["SPY"])
        self.env.host.assert_not_called()

    def test_boundaries_and_widespread_gap(self):
        cfg = f.read(f.ROOT / p.PHASE / "manifest.json")["rules"]
        few = {"AMAT", "ASML", "MSFT", "XLK"}
        self.assertEqual(data.classify(cfg, few, {"SPY"})["status"], "partial")
        self.assertEqual(data.classify(cfg, few | {"XLF"}, {"SPY"})["below_minimum"], ["context"])
        self.missing = [few | {"GOOGL"}]
        r = self.review("blocked")
        self.assertEqual(r["market"]["attempts"][-1]["below_minimum"], ["stocks"])
        self.env.host.assert_not_called()

    def test_preopen_time_guard(self):
        self.advance(30 * 60)
        self.missing = [{"SPY"}]
        self.review("blocked")
        self.sleeps.assert_not_called()
        self.assertEqual(self.env.collect.call_count, 1)
        self.env.host.assert_not_called()

    def test_revision_after_prior_exclusion_is_not_retried(self):
        self.missing = [{"XLK"}]
        self.review("partial")
        self.set_day("2026-12-22")
        def revise(raw):
            raw["raw_bars"]["XLK"][-3]["volume"] += 1
        self.missing = [revise]
        with self.assertRaisesRegex(ValueError, "Previously booked"):
            runner.run("tick")
        self.assertEqual(self.env.collect.call_count, 4)
        self.assertEqual(self.env.host.call_count, 4)
        with self.assertRaisesRegex(ValueError, "Unresolved"):
            runner.run("verify")

    def test_synthetic_unheld_candle_cannot_enter_any_view(self):
        def stale(raw):
            raw["raw_bars"]["AMAT"][-1].update(interpolated=True, volume=0)
        self.missing = [stale]
        r = self.review("partial")
        self.assertEqual(r["market"]["attempts"][-1]["missing"], ["AMAT"])
        path = f.RUN / "days" / p.FIRST
        self.assertTrue(f.read(path / "captures/3/prices.json")["raw_bars"]["AMAT"][-1]["interpolated"])
        self.assertNotIn("AMAT", f.read(path / "prices.json")["raw_bars"])
        self.assertEqual(self.env.host.call_count, 4)

    def test_third_attempt_complete_four_jobs_and_one_bound_snapshot(self):
        self.missing = [{"SPY"}, TimeoutError(), set()]
        r = self.review("complete")
        self.assertEqual([a["status"] for a in r["market"]["attempts"]], ["blocked", "unavailable", "complete"])
        self.assertEqual(self.env.host.call_count, 4)
        path = f.RUN / "days" / p.FIRST / "captures/2/outcome.json"
        path.write_text("{}")
        with self.assertRaisesRegex(ValueError, "Ledger chain"):
            runner.run("verify")

    def test_never_collect_or_submit_on_closed_session(self):
        self.set_day("2026-12-25")
        result = runner.run("tick")
        self.assertEqual(result["studies"]["010"]["status"], "outside_schedule")
        self.set_day(p.FIRST)
        self.clock.now.return_value = self.clock.now.return_value.replace(hour=9, minute=30)
        self.assertEqual(runner.run("tick")["studies"]["010"]["status"], "outside_review_window")
        self.env.host.assert_not_called()
        self.env.collect.assert_not_called()

    def test_partial_with_all_spy_vetoed_no_extra_010_011_calls(self):
        self.missing = [{"XLF"}]
        self.env.veto = True
        result = self.review("partial")
        self.assertEqual(result["studies"]["010"]["assessment"], "no_candidates")
        self.assertEqual(self.env.collect.call_count, 3)
        self.assertEqual(self.env.host.call_count, 2)

    def test_lost_failed_attempt_is_detected(self):
        self.missing = [TimeoutError()]
        self.review("unavailable")
        self.env.host.assert_not_called()
        path = f.RUN / "attempts" / p.FIRST / "captures/1/outcome.json"
        path.write_text("{}")
        with self.assertRaisesRegex(ValueError, "Changed failed"):
            runner.run("verify")

    def test_policy_drift_and_runtime_drift_do_not_trigger_retry(self):
        with patch.object(data, "MAX_ATTEMPTS", 4):
            with self.assertRaisesRegex(ValueError, "Changed market"):
                runner.run("tick")
        with patch.object(f.source, "verified_runtime", side_effect=ValueError("runtime drift")):
            with self.assertRaisesRegex(ValueError, "runtime drift"):
                runner.run("tick")
        self.env.collect.assert_not_called()
        self.env.host.assert_not_called()


if __name__ == "__main__":
    unittest.main()
