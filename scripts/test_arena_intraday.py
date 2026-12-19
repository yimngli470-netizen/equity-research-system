"""Offline scenarios for the twice-daily continuation. No network or live manager calls."""
from copy import deepcopy
from datetime import timedelta
import json
from threading import Lock
import unittest
from unittest.mock import patch

import arena_intraday as live
import arena_quotes as quotes
from paper_arena import f
import paper_arena as arena
import test_paper_arena as legacy
from test_paper_arena import chart, decision, report


class Intraday(unittest.TestCase):
    def setUp(self):
        fixture = legacy.Arena()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.root = fixture.root
        previous = arena.run("tick")
        boundary = arena.run("isolate", previous["head"])
        before = f.files(self.root/"days")
        with self.assertRaisesRegex(ValueError, "verified portfolio head"):
            arena.run("intraday", "bad")
        active = arena.run("intraday", boundary["head"])
        self.assertEqual(active["status"], "activated")
        self.assertEqual(previous["accounts"], active["accounts"])
        self.assertEqual(before, f.files(self.root/"days"))
        self.assertNotEqual(active["head"], boundary["head"])
        self.assertEqual(arena.run("verify")["head"], active["head"])
        self.analyst = fixture.analyst
        self.analyst.reset_mock()
        self.missing, self.stale_after_order = set(), set()
        self.lock = Lock()
        self.request = self.enterContext(patch.object(quotes, "request", side_effect=self.print_feed))
        self.enterContext(patch.object(quotes.time, "sleep", return_value=None))
        self.at(1, "15:30")
        fixture.rows = dict(astra=report(decision(target=None),decision("U1", 5)),
                            opus=report(decision("OTHER", 0)))

    def at(self, index, clock):
        self.fixture.set_day(index)
        self.fixture.clock.return_value = legacy.SESSIONS[index]+"T"+clock+":01Z"

    def print_feed(self, symbol, day, at):
        with self.lock:
            self.fixture.clock.return_value = f.utc(f.stamp(f.now())+timedelta(seconds=1))
            ts = int(f.stamp(f.now()).timestamp())
        if symbol in self.missing:
            raise OSError("Offline")
        owner = "opus" if symbol == "OTHER" else "astra"
        order = any((self.root/"portfolios"/owner/"attempts").glob("*/orders.json"))
        data = chart(symbol.replace(".", "-"), [day])
        row = data["chart"]["result"][0]
        opened, close = quotes.bounds(day)
        row["meta"].update(regularMarketTime=ts-200 if order and symbol in self.stale_after_order else ts,
                           regularMarketDayLow=95., regularMarketDayHigh=105., regularMarketVolume=1234,
                           regularMarketPrice=103. if order else 101.,
                           currentTradingPeriod=dict(regular=dict(start=int(opened.timestamp()),
                                                                  end=int(close.timestamp()))))
        return data

    def entry(self, name, key="2026-12-16-1030"):
        return f.read(self.root/"portfolios"/name/"sessions"/key/"result.json")

    def test_two_distinct_reviews_fills_and_model_free_close(self):
        am = arena.run("tick")
        self.assertEqual(am["reviews"],dict(astra="accepted", opus="accepted"),am["portfolios"])
        self.assertEqual(am["through"],"2026-12-15")
        self.assertEqual(self.analyst.call_count,2)
        self.assertEqual(arena.run("tick")["status"],"already_recorded")
        astra = self.entry("astra")
        acct = astra["accounts"]["astra"]
        self.assertFalse(acct["pending"])
        self.assertEqual(len(acct["history"]),1)
        old, trade = acct["events"]
        self.assertEqual(old["reference"],100.)
        self.assertNotIn("method",old)
        self.assertEqual(trade["method"],"intraday")
        self.assertGreater(f.stamp(trade["print_at"]), f.stamp(trade["committed_at"]))
        self.assertAlmostEqual(trade["price"],103*1.0005)
        self.assertEqual(trade["reference"],103)
        self.assertEqual(astra["managers"]["astra"]["orders"][0]["reference"],101.)
        self.assertEqual(trade["quantity"],49)
        other = self.entry("opus")["accounts"]["opus"]
        self.assertEqual(other["events"][-1]["kind"],"sell_fill")
        self.assertEqual(other["events"][-1]["price"],round(103*.9995,8))
        self.assertFalse(other["positions"])
        self.at(1,"19:30")
        self.fixture.rows = dict(astra=report(decision(target=None),decision("U1",None)), opus=report())
        pm = arena.run("tick")
        self.assertEqual(pm["reviews"],dict(astra="accepted", opus="accepted"),pm["portfolios"])
        self.assertEqual(self.analyst.call_count,4)
        jobs = [call.args[1] for call in self.analyst.call_args_list]
        self.assertEqual(len({job["run_id"] for job in jobs}),4)
        for job in jobs:
            p = job["prompt"]
            self.assertNotIn("next_open_et",p)
            self.assertNotIn("next regular open",p["assignment"])
            self.assertNotIn("OTHER" if job["author"] == "astra" else "EXTRA",json.dumps(p))
            if p["market"]["slot_et"] == "1430":
                self.assertEqual(p["portfolio"]["prior_review"]["slot_et"],"1030")
                if job["author"] == "astra":
                    self.assertIn("U1",p["portfolio"]["holdings"])
        self.at(1,"23:30")
        close = arena.run("tick")
        self.assertEqual(close["through"],"2026-12-16",close["portfolios"])
        self.assertEqual(close["portfolios"]["astra"]["missed_slots"],[])
        self.assertEqual(close["portfolios"]["opus"]["last_slot"],"1430")
        self.assertEqual(close["benchmarks"]["spy"]["through"],close["through"])
        self.assertEqual(arena.run("tick")["status"],"already_recorded")
        self.assertEqual(self.analyst.call_count,4)
        self.request.reset_mock()
        self.fixture.feed.reset_mock()
        self.assertEqual(arena.run("verify")["head"],close["head"])
        self.request.assert_not_called()
        self.fixture.feed.assert_not_called()

    def test_intraday_is_independent_of_house_inputs_and_results(self):
        # A broken House ledger must never be opened or become manager context.
        import sys
        house = self.root.parent/"timing-016"
        house.mkdir()
        (house/"manifest.json").write_text("PRIVATE-HOUSE-CANARY")
        with patch.dict(sys.modules, {"app.timing": None, "app.assessments": None,
                                      "paper_016": None, "paper_forward": None}):
            before = arena.run("tick")
            (house/"manifest.json").write_text("CHANGED-HOUSE-CANARY")
            self.assertEqual(arena.run("verify")["head"], before["head"])
        self.assertEqual(before["reviews"], {"astra":"accepted", "opus":"accepted"})
        self.assertEqual(self.analyst.call_count, 2)
        for call in self.analyst.call_args_list:
            job = call.args[1]
            prompt = job["prompt"]
            own = "EXTRA" if job["author"] == "astra" else "OTHER"
            self.assertEqual(set(prompt), {"portfolio", "assignment", "market", "rules", "output_schema"})
            self.assertEqual(set(prompt["market"]), {"session", "as_of", "slot_et", "regular_quotes"})
            self.assertEqual(set(prompt["market"]["regular_quotes"]), {own})
            self.assertEqual(set(prompt["portfolio"]), {"cash", "equity", "holdings", "recent_activity", "prior_review"})
            self.assertEqual(set(prompt["portfolio"]["holdings"]), {own})
            self.assertNotIn("HOUSE-CANARY", json.dumps(job))

    def test_missing_new_candidate_skips_just_that_order(self):
        self.fixture.rows["astra"] = report(decision(target=None), decision("U1", 5), decision("U2", 5))
        self.missing.add("U1")
        result = arena.run("tick")
        self.assertEqual(result["reviews"], {"astra":"accepted", "opus":"accepted"})
        self.assertEqual(self.analyst.call_count, 2)
        checks = self.entry("astra")["managers"]["astra"]["checks"]
        self.assertEqual({c["symbol"]:c["status"] for c in checks},
                         {"EXTRA":"hold", "U1":"not_ordered", "U2":"filled"})
        self.assertEqual(sum(c.args[0] == "U1" for c in self.request.call_args_list), len(quotes.DELAYS))

    def test_stale_fill_expires_and_never_carries(self):
        self.stale_after_order.add("U1")
        r = arena.run("tick")
        self.assertEqual(r["reviews"]["astra"], "accepted")
        review = self.entry("astra")["managers"]["astra"]
        self.assertEqual(review["checks"][-1]["status"],"unfilled")
        self.assertEqual(r["accounts"]["astra"]["pending"],0)
        self.assertEqual(self.entry("opus")["accounts"]["opus"]["events"][-1]["kind"],"sell_fill")
        self.at(1, "23:30")
        r = arena.run("tick")
        self.assertEqual(r["portfolios"]["opus"]["missed_slots"],["2026-12-16-1430"])
        state = self.entry("astra","2026-12-16-close")["accounts"]["astra"]
        self.assertNotIn("U1",state["positions"])
        self.assertFalse(state["pending"])
        self.assertEqual(self.analyst.call_count,2)

    def test_gap_and_tampering_are_local(self):
        self.missing.add("EXTRA")
        am = arena.run("tick")
        self.assertEqual(am["portfolios"]["astra"]["gap"], "2026-12-16")
        self.assertEqual(am["portfolios"]["opus"]["last_slot"],"1030")
        self.assertEqual(self.analyst.call_count,1)
        self.missing.clear()
        r = arena.run("tick")
        self.assertEqual(r["status"],"recorded")
        self.assertEqual(self.analyst.call_count,2)
        self.assertEqual(am["portfolios"]["opus"]["head"],r["portfolios"]["opus"]["head"])
        (self.root/"portfolios/astra/sessions/2026-12-16-1030/fills/U1.json").write_text("[]")
        self.at(1,"19:30")
        self.fixture.rows["opus"]=report()
        r = arena.run("tick")
        self.assertTrue(r["portfolios"]["astra"]["unavailable"])
        self.assertEqual(r["portfolios"]["opus"]["last_slot"],"1430")
        self.assertEqual(self.analyst.call_count,3)

    def test_mechanical_catch_up_and_no_reroll(self):
        self.at(2, "19:30")
        self.fixture.rows["astra"]=report(decision(target=25))
        r = arena.run("tick")
        self.assertEqual(r["through"],"2026-12-16")
        self.assertEqual(r["portfolios"]["astra"]["missed_slots"],
                         ["2026-12-16-1030","2026-12-16-1430","2026-12-17-1030"])
        self.assertEqual(r["reviews"]["astra"],"failed")
        self.assertEqual(r["reviews"]["opus"],"accepted")
        self.assertEqual(arena.run("tick")["status"],"already_recorded")
        self.assertEqual(self.analyst.call_count,2)

    def test_no_research_when_closed_or_late(self):
        for at in ("2026-12-16T14:30:00Z","2026-12-16T15:29:59Z","2026-12-16T15:45:00Z",
                   "2026-12-16T20:45:00Z","2026-12-19T15:30:00Z","2026-12-24T19:30:00Z",
                   "2026-12-25T15:30:00Z"):
            self.fixture.clock.return_value=at
            self.assertEqual(arena.run("tick")["status"], "outside_window",at)
        self.analyst.assert_not_called()
        self.request.assert_not_called()
        self.assertEqual(live.slot_at("2026-12-24T15:30:00Z"),("2026-12-24","1030"))
        self.assertEqual(live.slot_at("2027-03-15T18:30:00Z"),("2027-03-15","1430"))

    def test_validate_print_timestamp_identity_and_geometry(self):
        now = f.stamp(f.now())
        day="2026-12-16"
        data=self.print_feed("EXTRA",day,now)
        received = f.stamp(f.now())
        price=quotes.read_print("EXTRA",day,data,received,after=now)
        self.assertEqual(price["price"],101.)
        for patch_meta in [dict(regularMarketPrice=106),dict(regularMarketVolume=0),dict(symbol="FAKE"),
                           dict(instrumentType="ETF"),dict(exchangeDataDelayedBy=15),dict(currency="CAD"),
                           dict(regularMarketPrice=False),dict(regularMarketTime=int(now.timestamp())+2),
                           dict(regularMarketTime=int(now.timestamp())-61),dict(regularMarketTime=True)]:
            altered=deepcopy(data)
            altered["chart"]["result"][0]["meta"].update(patch_meta)
            with self.assertRaises(ValueError):
                quotes.read_print("EXTRA",day,altered,received)
        with self.assertRaises(ValueError):
            quotes.read_print("EXTRA",day,data,received,after=received)

    def test_sale_print_precedes_buy_and_new_rules_are_pinned(self):
        self.fixture.rows["astra"] = report(decision(target=0),decision("U1",10))
        r = arena.run("tick")
        self.assertEqual(r["status"], "recorded")
        events = self.entry("astra")["accounts"]["astra"]["events"]
        self.assertEqual([e["kind"] for e in events], ["buy_fill","sell_fill","buy_fill"])
        self.assertLess(f.stamp(events[1]["print_at"]), f.stamp(events[2]["print_at"]))
        with patch.dict(live.POLICY,max_age_seconds=600):
            with self.assertRaisesRegex(ValueError,"Changed intraday policy"):
                arena.run("tick")
        self.assertEqual(self.analyst.call_count,2)

    def test_intraday_never_uses_a_disputed_open_for_prior_commitments(self):
        def disputed(symbol,day,at):
            data = self.print_feed(symbol,day,at)
            if symbol == "EXTRA":
                data["chart"]["result"][0]["indicators"]["quote"][0]["open"] = [78.]
            return data
        self.request.side_effect = disputed
        am = arena.run("tick")
        self.assertEqual(am["portfolios"]["astra"]["gap"], "2026-12-16")
        self.assertEqual(am["accounts"]["astra"]["pending"],1)
        self.assertEqual(am["accounts"]["opus"]["pending"],0)
        self.assertEqual(self.analyst.call_count,1)
