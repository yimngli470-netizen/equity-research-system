"""Offline scenarios for the twice-daily continuation. No network or live manager calls."""
from copy import deepcopy
from datetime import timedelta
import json
from threading import Lock
import unittest
from unittest.mock import patch

import arena_intraday as live
import arena_entries as entries
import arena_quotes as quotes
from paper_arena import f
import paper_arena as arena
import test_paper_arena as legacy
from test_paper_arena import chart, report


def decision(s="EXTRA", target=10, **kwargs):
    d = legacy.decision(s, target)
    case = dict(reference_usd=100, target_3y_usd=150, required_return_pct=10, max_entry_usd=107,
                valuation="Year 3 EPS of $10 at 15 times earnings",
                key_assumption="Margin reaches 20%; a 2 point miss reduces value by $15",
                opportunity_cost="Better cash conversion than the alternative at comparable growth")
    return dict(d, entry=dict(case, **kwargs) if target else None)


class PurchasePolicy(unittest.TestCase):
    def setUp(self):
        fixture = legacy.Arena()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture, self.root = fixture, fixture.root
        first = arena.run("tick")
        boundary = arena.run("isolate",first["head"])
        # Simulate a registration made by the previous version, with no sessions yet.
        link = f.model.load(self.root/"portfolios.json")
        protocol = live.pre_entry_protocol(link["protocol"])
        old = {k:v for k,v in live.POLICY.items() if k!="entry_policy"}
        with patch.object(live,"POLICY",old):
            note = live.activate(self.root,protocol,f.digest(link),boundary["portfolios"],boundary["head"])
        rows = deepcopy(boundary["portfolios"])
        for k,v in rows.items():
            v.update(head=f.digest(dict(previous=v["head"], intraday=f.digest(note), manager=k)),slots=[])
        days = f.read(self.root/"dashboard.json")["days"]
        self.previous = arena.publish_branches(link["previous"],f.digest(link),days,rows)["head"]
        fixture.analyst.reset_mock()

    def test_transition_and_replay_preserve_orders_and_reject_downgrade(self):
        original = f.checksum(self.root/"intraday.json")
        old = f.files(self.root/"days")
        with self.assertRaisesRegex(ValueError,"Missing purchase policy"):
            arena.run("tick")
        with self.assertRaisesRegex(ValueError,"verified intraday head"):
            arena.run("entry-policy","stale")
        active = arena.run("entry-policy", self.previous)
        self.assertEqual(active["status"], "activated")
        self.assertNotEqual(active["head"], self.previous)
        self.assertEqual(active["accounts"]["opus"]["pending"],1)
        self.assertEqual(arena.run("verify")["head"],active["head"])
        self.assertEqual(f.checksum(self.root/"intraday.json"), original)
        self.assertEqual(old, f.files(self.root/"days"))
        with self.assertRaisesRegex(ValueError,"already active"):
            arena.run("entry-policy",active["head"])
        changed = f.model.load(self.root/live.AMENDMENT)
        changed["protocol"]["source"]["arena_entries.py"] = "changed"
        saved = f.model.load
        with patch.object(f.model,"load",side_effect=lambda p: changed if p.name == live.AMENDMENT else saved(p)):
            with self.assertRaisesRegex(ValueError,"Changed purchase policy"):
                arena.run("tick")
        self.fixture.analyst.assert_not_called()

    def test_no_late_switch(self):
        self.fixture.clock.return_value = legacy.SESSIONS[1]+"T14:30:00Z"
        with self.assertRaisesRegex(ValueError,"before the first opening"):
            arena.run("entry-policy",self.previous)
        self.assertFalse((self.root/live.AMENDMENT).exists())
        self.fixture.analyst.assert_not_called()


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

    def test_both_managers_receive_mark_ages_and_trade_only_on_later_data(self):
        seen = set()
        def feed(symbol, day, at):
            data = self.print_feed(symbol, day, at)
            if symbol in {"EXTRA","OTHER"} and symbol not in seen:
                seen.add(symbol)
                meta = data["chart"]["result"][0]["meta"]
                meta["regularMarketTime"] -= 120
                meta["regularMarketPrice"] = 98.
            return data
        self.request.side_effect = feed
        result = arena.run("tick")
        self.assertEqual(result["reviews"], {"astra":"accepted", "opus":"accepted"})
        self.assertEqual(self.analyst.call_count,2)
        for call in self.analyst.call_args_list:
            job = call.args[1]
            name = job["author"]
            prompt = job["prompt"]
            market = prompt["market"]
            self.assertIn("15 minutes", prompt["assignment"])
            self.assertEqual(market["research_max_age_seconds"],900)
            own = "EXTRA" if name == "astra" else "OTHER"
            mark = market["regular_quotes"][own]
            self.assertGreaterEqual(mark["age_seconds"],120)
            self.assertEqual(mark["age_seconds"],(f.stamp(market["as_of"])-f.stamp(mark["at"])).total_seconds())
            self.assertEqual(prompt["portfolio"]["holdings"][own]["last_close"],98.)
            session = self.entry(name)
            self.assertEqual(session["managers"][name]["orders"][0]["reference"],101.)
            self.assertEqual(session["accounts"][name]["events"][-1]["reference"],103.)
        self.request.reset_mock()
        self.assertEqual(arena.run("verify")["head"],result["head"])
        self.request.assert_not_called()
        self.assertEqual(self.analyst.call_count,2)

    def test_research_eligible_quote_cannot_size_orders(self):
        def feed(symbol, day, at):
            data = self.print_feed(symbol, day, at)
            data["chart"]["result"][0]["meta"]["regularMarketTime"] -= 70
            return data
        self.request.side_effect = feed
        result = arena.run("tick")
        self.assertEqual(result["reviews"], {"astra":"accepted","opus":"accepted"})
        for name in arena.MODELS:
            review = self.entry(name)["managers"][name]
            self.assertEqual(review["orders"], [])
            self.assertEqual(review["checks"][-1]["status"], "not_ordered")
        self.assertEqual(self.analyst.call_count,2)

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
            self.assertEqual(set(prompt), {"portfolio", "assignment", "market", "rules", "output_schema", "research_tools"})
            self.assertEqual(prompt["research_tools"], live.managers.research.GUIDE)
            self.assertEqual(set(prompt["market"]), {"session", "as_of", "slot_et", "regular_quotes",
                                                      "research_max_age_seconds"})
            self.assertEqual(set(prompt["market"]["regular_quotes"]), {own})
            self.assertEqual(set(prompt["portfolio"]), {"cash", "equity", "holdings", "recent_activity", "prior_review"})
            self.assertEqual(set(prompt["portfolio"]["holdings"]), {own})
            self.assertNotIn("HOUSE-CANARY", json.dumps(job))

    def test_each_manager_selects_own_hurdle_and_sees_only_own_case(self):
        self.fixture.rows["astra"] = report(decision(target=None),
            decision("U1", 5, target_3y_usd=133.10, key_assumption="Private case A"))
        self.fixture.rows["opus"] = report(decision("OTHER", None),
            decision("U2", 4, target_3y_usd=133.10, required_return_pct=7, key_assumption="Private case B"))
        first = arena.run("tick")
        self.assertEqual(first["reviews"], {"astra":"accepted", "opus":"accepted"})
        a = self.entry("astra")["managers"]["astra"]
        b = self.entry("opus")["managers"]["opus"]
        self.assertEqual(a["checks"][-1]["status"], "not_ordered")
        self.assertIn("hurdle",a["checks"][-1]["reason"])
        self.assertFalse(a["orders"])
        case = a["report"]["decisions"][-1]["entry"]
        self.assertEqual(case["expected_return_pct"],10.)
        self.assertEqual(case["effective_max_usd"],100.)
        self.assertEqual(b["checks"][-1]["status"], "filled")
        self.assertEqual(b["orders"][0]["entry"]["effective_max_usd"],107.)
        self.assertGreater(b["checks"][-1]["fill_return_pct"],7.)
        self.at(1,"19:30")
        self.fixture.rows = dict(astra=report(decision(target=None)),
                                 opus=report(decision("OTHER",None),decision("U2",None)))
        self.assertEqual(arena.run("tick")["status"],"recorded")
        self.assertEqual(self.analyst.call_count,4)
        for call in self.analyst.call_args_list:
            job = call.args[1]
            p = job["prompt"]
            self.assertEqual(job["schema"],p["output_schema"])
            self.assertIn("entry",job["schema"]["properties"]["decisions"]["items"]["required"])
            self.assertIn("max_entry_usd",p["assignment"])
            if p["market"]["slot_et"] == "1430":
                own,peer = ("A","B") if job["author"]=="astra" else ("B","A")
                self.assertIn("Private case "+own,json.dumps(p))
                self.assertNotIn("Private case "+peer,json.dumps(p))
        self.assertEqual(arena.run("verify")["status"],"verified")
        self.assertEqual(self.analyst.call_count,4)

    def test_bad_purchase_case_blocks_only_its_own_order_including_additions(self):
        self.fixture.rows["astra"] = report(legacy.decision(target=14), decision("U1", 4, valuation=" "),
                                             decision("U2", 5), decision("U3", 4, required_return_pct=True))
        result = arena.run("tick")
        self.assertEqual(result["reviews"],dict(astra="accepted", opus="accepted"))
        a = self.entry("astra")["managers"]["astra"]
        self.assertEqual([o["symbol"] for o in a["orders"]],["U2"])
        self.assertEqual([c["status"] for c in a["checks"]],
                         ["not_ordered","not_ordered","filled","not_ordered"])
        self.assertEqual(self.entry("opus")["accounts"]["opus"]["events"][-1]["kind"],"sell_fill")
        self.assertEqual(self.analyst.call_count,2)

    def test_new_buy_and_addition_cannot_cross_limit_after_commitment(self):
        self.fixture.rows["astra"] = report(decision(target=14, max_entry_usd=103.),
                                            decision("U1", 5, max_entry_usd=102.))
        self.fixture.rows["opus"] = report(dict(decision("OTHER", 2),entry=None))
        arena.run("tick")
        data = self.entry("astra")
        a = data["managers"]["astra"]
        self.assertEqual([o["action"] for o in a["orders"]],["buy","buy"])
        self.assertTrue(all(c["status"]=="unfilled" and "Fill cost" in c["reason"] for c in a["checks"]))
        self.assertEqual([e["kind"] for e in data["accounts"]["astra"]["events"]],
                         ["buy_fill","unfilled","unfilled"])
        self.assertEqual(self.entry("opus")["managers"]["opus"]["orders"][0]["action"],"sell")
        self.assertEqual(arena.run("verify")["status"],"verified")

    def test_caps_after_cash_clipping_and_no_direction_reversal(self):
        state = arena.book.empty()
        state.update(cash=105., last_session=legacy.SESSIONS[1])
        order = dict(action="buy", symbol="U1", quantity=10,
                     entry=entries.case(decision(max_entry_usd=103.5)["entry"]))
        arena.book.settle(state,order,103.,print_at=f.now())
        self.assertEqual(state["cash"],105.)
        self.assertEqual(state["events"][-1]["kind"],"unfilled")
        self.assertIn("Fill cost", state["events"][-1]["reason"])
        for current, price in [(90,110),(110,90)]:
            state.update(cash=9000.,positions={"EXTRA":dict(quantity=10,last_close=price)})
            reviewed = dict(equity=9000+10*current, holdings={"EXTRA":dict(quantity=10,last_close=current)})
            checks = arena.book.size_targets(state,report(dict(decision(),entry=None)),{"EXTRA":price},f.now(),
                                              legacy.SESSIONS[1],reviewed=reviewed)
            self.assertIn("review price",checks[0]["reason"])
            self.assertFalse(state["pending"])

    def test_purchase_case_arithmetic_and_validation(self):
        sample = decision()["entry"]
        self.assertEqual(entries.case(sample)["expected_return_pct"],14.4714)
        self.assertEqual(entries.case(dict(sample,max_entry_usd=150))["effective_max_usd"],112.69)
        for k in sample:
            self.assertIsNone(entries.case({a:b for a,b in sample.items() if a!=k}))
        for k in entries.NUMBERS:
            for invalid in [None, True, 0, -1, float("nan"), float("inf"), "10"]:
                self.assertIsNone(entries.case(dict(sample, **{k:invalid})))
        self.assertIsNone(entries.case(dict(sample,expected_return_pct=200)))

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
