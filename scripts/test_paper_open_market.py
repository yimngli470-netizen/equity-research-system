"""Synthetic sealed controls and fake analyst receipts only. No network or live paper writes."""
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import paper_open_market as p
from paper_open_market import f, m


class OpenMarkets(unittest.TestCase):
    def setUp(self):
        f.activate()
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.clock = stack.enter_context(patch.object(p, "datetime"))
        self.utc = stack.enter_context(patch.object(f, "now"))
        self.host = stack.enter_context(patch.object(f.model, "run_job", side_effect=self.model))
        stack.enter_context(patch.object(f, "RUN", root/"control"))
        stack.enter_context(patch.object(p, "ROOT", root/"pair"))
        self.cfg = f.settings()
        self.reg = {"study":"test"}
        self.sources = {k:"Lesson text" for k in m.EPISODES}
        self.days = set()
        self.seen = {}
        self.bad = None
        self.replay()

    def replay(self):
        self.head,self.last,self.states,self.reviews = p.replay(self.reg, self.cfg, self.sources, self.days)

    def prepare(self, day=p.FIRST, veto=True, empty=False):
        self.clock.now.return_value = datetime.fromisoformat(day+"T08:35:00-05:00")
        self.utc.return_value = day+"T13:35:00Z"
        dates = f.sessions("2026-08-01",day)[-60:]
        session = dates[-1]
        names = list(self.cfg["universe"]) + self.cfg["context_symbols"]
        bars = {s:[dict(session=d, open=100., close=100., high=101., low=99., volume=10000,
                        interpolated=False) for d in dates] for s in names}
        features = {s:dict(close=100., open=100., low=99., high=101., momentum=.2, atr14=2., sma200=95.)
                    for s in names}
        features["SPY"]["sma200"] = 101. if veto else 95.
        features["AAPL"]["momentum"] = 0.
        features["AMD"]["sma200"] = 100.
        if empty:
            for sym in self.cfg["universe"]:
                features[sym]["sma200"] = 101.
        prices = dict(session=session, features=features, indicator_parameters={}, actions={s:[] for s in names},
                      gaps={}, adjusted_histories=bars, raw_bars=bars)
        picks = f.eng.shortlist(features, self.cfg, session)
        context = dict(articles={}, earnings={}, gaps={}, frozen_at=f.now())
        packet,_ = f.base.make_packet(prices, context, f.eng.new_account(self.cfg), picks, self.cfg)
        path = f.RUN/"days"/day
        f.write_once(path/"prices.json", prices)
        f.write_once(path/"decision-started.json", dict(packet=packet, committed=f.now()))
        f.write_once(path/"result.json", dict(review=day, session=session, picks=picks, committed=f.now(),
                                              decisions=["CONTROL_SECRET"]))
        f.write_once(path/"seal.json", dict(day=day))
        self.days.add(day)
        return packet

    def model(self, folder, key, binary):
        arm = folder.name
        path = folder/"jobs"/key
        job = f.model.load(path/"request.json")
        obs = job["prompt"]["observations"]
        self.seen[arm] = job
        rows = []
        for symbol in obs["decision_symbols"]:
            held = symbol in obs["portfolio"]["positions"]
            action = "sell" if held else "buy" if arm == "014" and not rows else "looking"
            thesis = ("[ep301] " if arm == "015" else "") + "Test only"
            rows.append(dict(symbol=symbol, action=action, thesis=thesis))
        result = dict(job_id=key, model=job["model"], auth="ChatGPT", reasoning=job["effort"],
                      accepted_tool_calls=0, usage={"input":42}, started_at=f.now(), received_at=f.now(),
                      answer=dict(decisions=rows))
        if arm == "015" and self.bad:
            if self.bad == "cite":
                rows[0]["thesis"] = "[ep999] Unknown"
            elif self.bad == "late":
                result["received_at"] = p.FIRST+"T14:30:00Z"
            elif self.bad == "tools":
                result["accepted_tool_calls"] = 1
            else:
                raise RuntimeError("Unavailable")
        f.model.publish(path/"response.json", result)

    def step(self, day=p.FIRST):
        status = p.tick(day, self.last, self.head, self.states, self.cfg, self.sources)
        self.replay()
        return status

    def test_veto_off_same_evidence_isolated_books_next_open_and_forced_exit(self):
        control = self.prepare()
        self.assertFalse(control["split_adjusted_recent_daily"])
        self.assertEqual(self.step(),"recorded")
        self.assertEqual(self.step(),"already_recorded")
        self.assertEqual(self.host.call_count,2)
        self.assertNotIn("CONTROL_SECRET", str(self.seen))
        self.assertNotIn("Lesson text",str(self.seen["014"]))
        self.assertIn("Lesson text",str(self.seen["015"]))
        obs = self.seen["014"]["prompt"]["observations"]
        self.assertEqual(obs,self.seen["015"]["prompt"]["observations"])
        self.assertEqual(obs["features"]["SPY"]["sma200"],101.)
        self.assertEqual(len(obs["candidate_rank_order"]),5)
        self.assertEqual(obs["candidate_rank_order"],sorted(set(self.cfg["universe"])-{"AMD","AAPL"})[:5])
        self.assertTrue(all(len(bars)==60 for bars in obs["split_adjusted_recent_daily"].values()))
        self.assertEqual(len(self.states["014"]["pending"]),1)
        self.assertFalse(self.states["015"]["pending"])
        self.assertTrue(self.reviews[-1]["paired"])
        self.assertEqual(len(self.reviews[-1]["pairs"]),5)
        next_day = f.eng.next_session(p.FIRST)
        self.prepare(next_day,empty=True)
        self.assertEqual(self.step(next_day),"recorded")
        self.assertEqual(self.host.call_count,3)
        self.assertFalse(self.reviews[-1]["identical"])
        self.assertEqual(self.reviews[-1]["arms"]["015"]["status"],"no_candidates")
        self.assertEqual(len(self.states["014"]["positions"]),1)
        self.assertEqual(self.states["014"]["pending"][0]["action"],"sell")
        self.assertTrue(self.seen["014"]["prompt"]["observations"]["forced_sells"])
        self.assertFalse(self.states["015"]["positions"])
        (p.ROOT/"days"/next_day/"result.json").write_text("{}")
        with self.assertRaisesRegex(ValueError,"seal"):
            self.replay()

    def test_control_parity_when_spy_passes(self):
        packet = self.prepare(veto=False)
        self.step()
        self.assertEqual(self.seen["014"],f.request(packet))
        self.assertEqual(self.seen["015"],m.question(packet,f.eng.new_account(self.cfg),self.sources))
        self.assertFalse(self.reviews[-1]["spy_veto"])

    def test_preserve_previously_verified_head(self):
        self.prepare()
        self.step()
        dash = p.summary(self.reg,self.cfg,self.days,self.head,self.last,self.states,self.reviews)
        f.write_once(p.ROOT/"dashboard.json", dash)
        self.replay()
        (p.ROOT/"days"/p.FIRST).rename(p.ROOT/"unavailable")
        with self.assertRaises(OSError):
            self.replay()
        self.assertEqual(self.host.call_count,2)

    def test_no_setup_no_call(self):
        self.prepare(empty=True)
        self.step()
        self.host.assert_not_called()
        self.assertTrue(all(a["status"]=="no_candidates" for a in self.reviews[-1]["arms"].values()))

    def test_window_and_incomplete_transaction(self):
        self.prepare()
        self.assertEqual(self.step("2026-12-18"),"outside_review_window")
        self.utc.return_value = p.FIRST+"T14:29:58Z"
        self.assertEqual(self.step(),"late_collection")
        self.assertFalse(self.reviews)
        (p.ROOT/"attempts"/p.FIRST).mkdir(parents=True)
        with self.assertRaisesRegex(ValueError,"Incomplete"):
            self.replay()
        self.host.assert_not_called()

    def test_protection_without_time_for_model(self):
        self.prepare()
        self.utc.return_value = p.FIRST+"T14:25:00Z"
        self.step()
        self.assertEqual(self.reviews[-1]["arms"]["014"]["status"],"insufficient_time")
        self.host.assert_not_called()

    def failure(self, kind):
        self.bad=kind
        self.prepare()
        self.step()
        last=self.reviews[-1]
        self.assertEqual(last["arms"]["014"]["status"],"accepted")
        self.assertEqual(last["arms"]["015"]["status"],"failed")
        self.assertFalse(last["paired"])
        self.assertFalse(last["pairs"])
        self.assertTrue((p.ROOT/"days"/p.FIRST/"015"/"failure.json").is_file())
        self.assertFalse(self.states["015"]["pending"])
        self.assertEqual(self.step(),"already_recorded")
        self.assertEqual(self.host.call_count,2)

    def test_tool_call(self):
        self.failure("tools")

    def test_invalid_citation(self):
        self.failure("cite")

    def test_late(self):
        self.failure("late")

    def test_subscription_failure(self):
        self.failure("service")


if __name__ == "__main__":
    unittest.main()
