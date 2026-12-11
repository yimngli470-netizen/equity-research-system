"""Offline smoke test. Synthetic observations stay in a temporary directory."""
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import paper_forward as p


class TestForward(unittest.TestCase):
    def setUp(self):
        p.activate()

    def test_calendar(self):
        self.assertEqual(p.eng.next_session("2026-12-31"), "2027-01-04")
        self.assertEqual(p.eng.next_session("2027-03-25"), "2027-03-29")

    def test_seal_and_next_open(self):
        cfg = p.settings()
        reg = {"rules": cfg}
        def observations(folder, session, cfg, binary):
            names = list(cfg["universe"]) + cfg["context_symbols"]
            bars = {s: [dict(session=d, open=100., close=100., high=101., low=99., volume=10000,
                             interpolated=False) for d in ("2026-12-11", "2026-12-14") if d <= session] for s in names}
            features = {s: dict(close=100., momentum=0.2, sma200=95., atr14=2.) for s in names}
            return dict(session=session, features=features, raw_bars=bars, adjusted_histories=bars,
                        actions={s: [] for s in names}, gaps={}, indicator_parameters={})

        def decide(folder, packet, deadline):
            return [dict(symbol=s, action="hold" if s in packet["portfolio"]["positions"] else "buy",
                         thesis="test") for s in packet["decision_symbols"]], "accepted", {}

        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            stack.enter_context(patch.object(p, "RUN", Path(tmp)))
            stack.enter_context(patch.object(p.source, "verified_runtime", return_value="mock"))
            stack.enter_context(patch.object(p.source, "collect", side_effect=observations))
            analyst = stack.enter_context(patch.object(p, "assess", side_effect=decide))
            clock = stack.enter_context(patch.object(p, "datetime"))
            stamp = stack.enter_context(patch.object(p, "now"))
            for day in ("2026-12-14", "2026-12-15"):
                clock.now.return_value = datetime.fromisoformat(day+"T08:35:00-05:00")
                stamp.return_value = day+"T13:35:00Z"
                head, last, _ = p.verify(reg)
                self.assertEqual(p.tick(reg, head, last), "recorded")
                self.assertEqual(p.tick(reg, head, last), "already_recorded")
                _, last, _ = p.verify(reg)
                self.assertEqual(bool(last["accounts"]["ai"]["positions"]), day == "2026-12-15")
            self.assertEqual(analyst.call_count, 2)
            path = p.RUN / "days/2026-12-14/result.json"
            path.write_text("tampered")
            with self.assertRaisesRegex(ValueError, "changed"):
                p.verify(reg)


if __name__ == "__main__":
    unittest.main()
