"""Offline phase boundary with temporary ledgers, synthetic candles and fake analyst receipts."""
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import paper_technical_phase as phase
from paper_technical_phase import f, m, o


class TechnicalPhaseTests(unittest.TestCase):
    def setUp(self):
        f.activate()
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for mod, key, path in ((f, "ROOT", root), (f, "RUN", root / f.RUN.name),
                               (m, "ROOT", root / m.ROOT.name), (o, "ROOT", root / o.ROOT.name)):
            stack.enter_context(patch.object(mod, key, path))
        self.clocks = [stack.enter_context(patch.object(mod, "datetime")) for mod in (phase, f, m, o)]
        self.stamp = stack.enter_context(patch.object(f, "now"))
        stack.enter_context(patch.object(f.source, "verified_runtime", return_value="offline"))
        self.collect = stack.enter_context(patch.object(f.source, "collect", side_effect=self.candles))
        self.host = stack.enter_context(patch.object(f.model, "run_job", side_effect=self.answer))
        self.missing, self.veto = False, True
        parent = f.manifest()
        cfg = parent["rules"]
        sources = m.library()
        f.write_once(f.RUN / "manifest.json", parent)
        controls = set()
        for day in (m.ANCHOR, m.START, o.ANCHOR, phase.ANCHOR):
            self.set_day(day)
            previous, last, _ = f.verify(parent)
            self.assertEqual(f.tick(parent, previous, last), "recorded")
            controls.add(day)
            if day == m.ANCHOR:
                methods = m.registration(parent)
                f.write_once(m.ROOT / "manifest.json", methods)
            else:
                head, account, _ = m.replay(methods, cfg, sources, controls)
                self.assertEqual(m.tick(day, account, cfg, sources, head), "recorded")
            if day == o.ANCHOR:
                pair = o.registration(parent)
                f.write_once(o.ROOT / "manifest.json", pair)
            if day == phase.ANCHOR:
                head, prior, states, _ = o.replay(pair, cfg, sources, controls)
                self.assertEqual(o.tick(day, prior, head, states, cfg, sources), "recorded")
        pins = {path.name: f.digest(f.read(path / "days" / phase.ANCHOR / "seal.json"))
                for path in (f.RUN, m.ROOT, o.ROOT)}
        stack.enter_context(patch.object(phase, "HEADS", pins))
        self.set_day("2026-12-19")
        self.assertEqual(phase.run("register")["names"], 34)
        self.veto = False
        self.host.reset_mock()
        self.collect.reset_mock()

    def set_day(self, day):
        for clock in self.clocks:
            clock.now.return_value = datetime.fromisoformat(day + "T08:35:00-05:00")
        self.stamp.return_value = day + "T13:35:00Z"

    def candles(self, folder, session, cfg, binary):
        names = list(cfg["universe"]) + cfg["context_symbols"]
        dates = f.sessions("2026-06-01", f.eng.next_session(session))[-60:]
        bars = {s: [dict(session=d, open=100., close=100., high=101., low=99.,
                         volume=10000, interpolated=False) for d in dates] for s in names}
        features = {s: dict(close=100., open=100., low=99., high=101., momentum=.2, atr14=2., sma200=95.)
                    for s in names}
        if self.veto:
            features["SPY"]["sma200"] = 105.
        if self.missing:
            del features["ASML"]
        prices = dict(session=session, features=features, indicator_parameters={}, actions={s: [] for s in names},
                      gaps={}, adjusted_histories=bars, raw_bars=bars)
        f.write_once(folder / "prices.json", prices)
        return prices

    def answer(self, folder, key, binary):
        path = folder / "jobs" / key
        job = f.model.load(path / "request.json")
        obs = job["prompt"]["observations"]
        rows = []
        for name in obs["decision_symbols"]:
            action = "hold" if name in obs["portfolio"]["positions"] else "looking"
            if folder.name == "014" and folder.parent.name == phase.ANCHOR and not rows:
                action = "buy"
            prefix = "[ep301] " if "method_references" in job["prompt"] else ""
            rows.append(dict(symbol=name, action=action, thesis=prefix + "Synthetic"))
        f.model.publish(path / "response.json", dict(job_id=key, model=job["model"], auth="ChatGPT",
                        reasoning=job["effort"], accepted_tool_calls=0, usage={"input": 10},
                        started_at=f.now(), received_at=f.now(), answer=dict(decisions=rows)))

    def test_mixed_replay_and_no_duplicate_work(self):
        prior = f.read(o.ROOT / "days" / phase.ANCHOR / "result.json")["accounts"]["014"]
        pending = prior["pending"][0]
        self.assertEqual(phase.run("tick")["studies"]["010"]["status"], "before_phase")
        self.collect.assert_not_called()
        with self.assertRaises(ValueError):
            phase.run("register")
        self.set_day(phase.FIRST)
        report = phase.run("tick")
        self.assertFalse(report["errors"], report)
        self.assertEqual(phase.run("tick")["studies"]["010"]["status"], "already_recorded")
        self.assertFalse(phase.run("verify")["errors"])
        self.assertEqual(self.host.call_count, 4)
        self.collect.assert_called_once()
        day = o.ROOT / "days" / phase.FIRST
        current = f.read(day / "result.json")["accounts"]["014"]
        self.assertEqual(current["positions"][pending["symbol"]]["quantity"], pending["quantity"])
        self.assertEqual(current["history"][:-1], prior["history"])
        control = f.read(f.RUN / "days" / phase.FIRST / "decision-started.json")["packet"]
        self.assertEqual(len(control["features"]), 47)
        self.assertEqual(len(control["candidate_rank_order"]), 5)
        self.assertIn("AMAT", control["candidate_rank_order"])
        self.assertEqual(len(f.read(f.RUN / "manifest.json")["rules"]["universe"]), 23)
        self.assertEqual(len(f.read(f.RUN / "days" / phase.FIRST / "result.json")["accounts"]), 35)
        (day / "result.json").write_text("{}")
        self.assertIn("014/015", phase.run("verify")["errors"])

    def test_failed_capture_and_next_session_no_backfill(self):
        self.set_day(phase.FIRST)
        self.missing = True
        with self.assertRaisesRegex(ValueError, "Incomplete data"):
            phase.run("tick")
        self.assertEqual(phase.run("tick")["studies"]["010"]["status"], "attempt_already_recorded")
        self.host.assert_not_called()
        self.set_day("2026-12-22")
        self.missing, self.veto = False, True
        result = phase.run("tick")
        self.assertFalse(result["errors"], result)
        self.assertEqual(self.host.call_count, 2)
        self.assertFalse((f.RUN / "days" / phase.FIRST).exists())
        self.assertTrue((f.RUN / "attempts" / phase.FIRST / "failure.json").exists())
        self.assertEqual(result["studies"]["010"]["assessment"], "no_candidates")

    def test_changed_registration_and_lost_tail_block_calls(self):
        self.set_day(phase.FIRST)
        self.assertFalse(phase.run("tick")["errors"])
        path = f.RUN / "days" / phase.FIRST
        path.rename(f.RUN / "removed")
        with self.assertRaisesRegex(ValueError, "missing phase day"):
            phase.run("tick")
        self.assertEqual(self.host.call_count, 4)
        with patch.object(phase, "ADDITIONS", dict(phase.ADDITIONS, NOW="XLF")):
            with self.assertRaisesRegex(ValueError, "Changed phase"):
                phase.run("verify")


if __name__ == "__main__":
    unittest.main()
