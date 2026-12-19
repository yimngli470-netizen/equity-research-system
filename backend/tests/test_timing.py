"""Prospective 016 paper study. All prices and timing answers are fixtures."""
import importlib.util
import json
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from app.timing.calendar import shift, stamp, window
from app.timing.engine import equity, finish, initial, job_for, plan
from app.timing.ledger import dashboard, digest, load, prepare, registration, replay
from app.timing.runner import tick

DAY = "2026-12-21"
PREV = shift(DAY, -1)
NEXT = shift(DAY, 1)
T0 = "2026-12-19T08:00:00+00:00"
REG = registration(dict(observed=T0, holdings=["XYZ"], universe=["XYZ"]))
spec = importlib.util.spec_from_file_location("receipts", Path(__file__).parents[1]/"app/llm/astra_host.py")
receipts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receipts)


def daily(day=DAY, status="buy", report="r1"):
    rows = {shift(day,-i):[100,110,95,100,9000,100] for i in range(1,64)}
    opinion = dict(status=status, id=report, as_of="2026-12-20", requested="2026-12-20T18:00:00+00:00", issued="2026-12-20T19:00:00+00:00",
                   quote=100, quote_day=PREV, target=120)
    return dict(observed=window(day)[0].isoformat(), opinions={"XYZ":opinion},
                universe=["XYZ"], holdings=["XYZ"], bars={"SPY":rows, "XYZ":dict(rows)})


def answer(timing):
    return dict(decisions=[dict(symbol="XYZ", timing=timing, reason="Breakdown", trigger="Reclaim support")])


def begin(decision="execute"):
    return finish(plan(initial(PREV), daily(), DAY), answer(decision))[0]


class Books(TestCase):
    def test_no_technical_initiation_or_old_buys(self):
        for status in ("prelaunch","no_report","review","expired","pending","failed","hold","sell","reduce"):
            p = plan(initial(PREV), daily(status=status), DAY)
            self.assertIsNone(job_for(p))
            self.assertFalse(p["events"])
            for b in p["state"]["books"].values():
                self.assertEqual(equity(b), 100000)
                self.assertFalse(b["orders"] or b["positions"])

    def test_immediate_committed_even_if_b_unavailable(self):
        p = plan(initial(PREV), daily(), DAY)
        self.assertEqual(p["state"]["books"]["A"]["orders"][0]["day"], DAY)
        self.assertFalse(p["state"]["books"]["B"]["orders"])
        j = job_for(p)
        self.assertEqual(j["kind"], "technical-paper-v1")
        self.assertEqual(j["model"],"gpt-6.3-astra")
        self.assertNotIn("target", json.dumps(j["prompt"]))
        self.assertEqual(len(j["prompt"]["charts"]["XYZ"]["bars"]),60)
        self.assertEqual(j["prompt"]["charts"]["XYZ"]["bars"][-1][0],PREV)
        state, events = finish(p, None)
        self.assertEqual(list(state["waiting"]),["XYZ"])
        self.assertNotIn("chart",[e["event"] for e in events])
        for bad in (answer("sell"), {"decisions":[]}, {"decisions":answer("wait")["decisions"]*2}):
            with self.assertRaises(ValueError):
                finish(p, bad)

    def test_independent_fills_no_repeat_and_costs(self):
        first = begin("wait")
        data = daily(NEXT)
        data["bars"]["XYZ"][DAY] = [100,115,97,110,1000,110]
        p = plan(first,data,NEXT)
        state, events = finish(p,answer("execute"))
        a,b = state["books"].values()
        self.assertAlmostEqual(equity(a),100496.5)
        self.assertEqual(a["orders"],[])
        self.assertEqual(equity(b),100000)
        self.assertEqual([x["book"] for x in events if x["event"]=="fill"],["A"])
        self.assertEqual(b["orders"][0]["day"],NEXT)
        self.assertFalse(state["waiting"])
        later = shift(NEXT,1)
        data = daily(later)
        data["bars"]["XYZ"][DAY] = [100,115,97,110,1000,110]
        p = plan(state,data,later)
        for book in p["state"]["books"].values():
            self.assertAlmostEqual(equity(book),99996.5)
            self.assertEqual(book["fills"],1)
        self.assertIsNone(job_for(p))

    def test_reduce_once_and_sell_overrides_timing(self):
        p = plan(begin(),daily(NEXT,"reduce","r2"),NEXT)
        state,_ = finish(p, answer("wait"))
        d = shift(NEXT,1)
        p = plan(state,daily(d,"sell","r3"),d)
        self.assertEqual(p["state"]["books"]["A"]["positions"]["XYZ"],2500)
        self.assertEqual(p["state"]["books"]["B"]["positions"]["XYZ"],5000)
        self.assertIsNone(job_for(p))
        self.assertFalse(p["state"]["waiting"])
        for b in p["state"]["books"].values():
            self.assertEqual([o["action"] for o in b["orders"]],["sell"])
        later = shift(d,1)
        closed = plan(p["state"],daily(later,"sell","r3"),later)
        for b in closed["state"]["books"].values():
            self.assertFalse(b["positions"] or b["orders"])
            self.assertLess(equity(b),100000)

    def test_wait_limit_or_cancellation(self):
        for status in ("hold","reduce","sell","expired","pending","review"):
            p = plan(begin("wait"),daily(NEXT,status,"r2"),NEXT)
            self.assertFalse(p["state"]["waiting"])
            self.assertFalse(p["state"]["books"]["B"]["orders"])
        d = shift(DAY,10)
        p = plan(begin("wait"),daily(d),d)
        self.assertIsNone(job_for(p))
        self.assertEqual(p["state"]["books"]["B"]["orders"][0]["day"],d)
        self.assertFalse(p["state"]["books"]["A"]["orders"])
        self.assertEqual(shift("2026-12-24",1),"2026-12-28")

    def test_removed_name_keeps_exit_but_cannot_enter(self):
        data = daily(NEXT)
        data["universe"] = []
        self.assertFalse(plan(begin("wait"),data,NEXT)["state"]["waiting"])
        data["opinions"]["XYZ"].update(id="r3",status="sell")
        p = plan(begin(),data,NEXT)
        self.assertEqual(p["state"]["books"]["B"]["orders"][0]["action"],"sell")

    def test_unpriced_buy_and_short_history_only_affect_their_own_decisions(self):
        data = daily()
        for name in ("STALE", "SHORT"):
            data["universe"].append(name)
            data["opinions"][name] = dict(data["opinions"]["XYZ"], id=name)
            data["bars"][name] = dict(data["bars"]["XYZ"])
        del data["bars"]["STALE"][PREV]
        del data["bars"]["SHORT"][shift(DAY, -10)]
        pre = plan(initial(PREV), data, DAY)
        self.assertEqual([o["symbol"] for o in pre["state"]["books"]["A"]["orders"]], ["SHORT", "XYZ"])
        self.assertNotIn("STALE", pre["state"]["seen"])
        self.assertEqual(set(job_for(pre)["prompt"]["charts"]), {"XYZ"})
        self.assertEqual(set(pre["state"]["waiting"]), {"SHORT", "XYZ"})
        self.assertIn(("incomplete_chart", "SHORT"), [(e["event"], e["symbol"]) for e in pre["events"]])
        self.assertIn(("price_review", "STALE"), [(e["event"], e["symbol"]) for e in pre["events"]])

    def test_gaps_missing_prices_and_revised_mark(self):
        data = daily(NEXT)
        data["bars"]["XYZ"][DAY] = [120,125,99,100,1000,100]
        p = plan(begin(),data,NEXT)
        self.assertEqual([x["event"] for x in p["events"]].count("unfilled"),2)
        self.assertEqual(equity(p["state"]["books"]["A"]),100000)
        del data["bars"]["XYZ"][DAY]
        with self.assertRaisesRegex(ValueError,"Missing"):
            plan(begin(),data,NEXT)
        data = daily()
        data["bars"]["XYZ"].pop(shift(DAY,-5))
        self.assertIsNone(job_for(plan(initial(PREV),data,DAY)))
        state = plan(begin(),daily(NEXT),NEXT)["state"]
        late = shift(NEXT,1)
        data = daily(late)
        data["bars"]["XYZ"][DAY] = [98,102,92,98,1000,98]
        with self.assertRaisesRegex(ValueError,"revised"):
            plan(state,data,late)

    def test_total_return_and_benchmark_outage_do_not_block_exit(self):
        data = daily(NEXT,"sell","r2")
        data["bars"]["SPY"].clear()
        data["bars"]["XYZ"][DAY] = [100,110,95,100,1000,100]
        first = plan(begin(),data,NEXT)
        self.assertIsNone(first["state"]["spy"])
        self.assertEqual(first["state"]["books"]["A"]["orders"][0]["action"],"sell")
        later = shift(NEXT,1)
        after = daily(later,"sell","r2")
        after["bars"]["XYZ"][DAY][5] = 99
        settled = plan(first["state"],after,later)
        expected = 100000 - 5000 - 3.5 + 5000/0.99 - 1 - (5000/0.99)*0.0005
        self.assertAlmostEqual(equity(settled["state"]["books"]["A"]), expected, places=5)

    def test_no_leverage_or_lookahead(self):
        state = initial(PREV)
        state["books"]["A"]["cash"] = 5000
        self.assertFalse(plan(state,daily(),DAY)["state"]["books"]["A"]["orders"])
        data = daily()
        data["bars"]["XYZ"][DAY] = data["bars"]["XYZ"][PREV]
        with self.assertRaisesRegex(ValueError, "Future"):
            prepare(initial(PREV), REG, DAY, data, data["observed"])
        with self.assertRaisesRegex(ValueError, "window"):
            prepare(initial(PREV), REG, DAY, daily(), window(DAY)[1].isoformat())


class Receipts(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        receipts.publish(self.root/"manifest.json",REG)
        self.clock = window(DAY)[0]+timedelta(minutes=1)
        self.calls = 0
        self.host = SimpleNamespace(now=lambda:self.clock.isoformat(),publish=receipts.publish,run_job=self.assess)

    def assess(self, folder, key, binary):
        self.calls += 1
        dest = folder/"jobs"/key
        self.assertEqual(digest(load(dest/"request.json")),key)
        first = dict(job_id=key,auth="ChatGPT",started_at=self.host.now())
        receipts.publish(dest/"started.json",first)
        receipts.publish(dest/"response.json",dict(first, model="gpt-6.3-astra", reasoning="high",
                         accepted_tool_calls=0,received_at=self.host.now(),answer=answer("wait")))

    def run_day(self, data=None):
        return tick(self.root,self.host,replay(self.root),lambda packet:data or daily())

    def test_replay_and_no_duplicate(self):
        self.assertEqual(self.run_day()["latest"]["timing"],"accepted")
        self.assertEqual(self.run_day()["status"],"already_recorded")
        self.assertEqual(self.calls,1)
        self.clock = window(shift(DAY,2))[0]
        self.run_day(daily(shift(DAY,2),"hold","r2"))
        info = dashboard(replay(self.root))
        self.assertEqual(info["missed"],[NEXT])
        self.assertEqual(info["difference"],3.5)
        self.assertEqual(info["books"]["A"]["fills"],1)
        (self.root/"days"/DAY/"result.json").write_text("{}")
        with self.assertRaises((ValueError,KeyError)):
            replay(self.root)

    def test_matched_arena_projection_uses_only_settled_marks(self):
        from app.timing.api import projection
        from app.timing.benchmark import comparison

        (self.root/".lock").touch()
        view = dict(phase="running", head="h", dates=[PREV, DAY, NEXT],
                    books=dict(astra=dict(curve=[.25, .125, .50]), opus=dict(curve=[.05, .05, .30])))
        self.run_day()
        self.assertEqual(comparison(view, projection(self.root, self.clock))["status"], "waiting")
        self.clock = window(NEXT)[0]
        self.run_day(daily(NEXT, "hold", "r2"))
        scores = comparison(view, projection(self.root, self.clock))
        self.assertEqual(scores["dates"], [PREV, DAY])
        self.assertAlmostEqual(scores["books"]["astra"]["returns"], -.10)
        self.assertAlmostEqual(scores["books"]["house"]["returns"], -3.5 / 100000)
        self.assertFalse(scores["books"]["house"]["cash_only"])
        self.assertTrue(scores["books"]["timed"]["cash_only"])
        self.assertEqual(self.calls, 1)
        self.assertNotIn("XYZ", json.dumps(scores))

    def test_failures_do_not_cancel_immediate_orders(self):
        def fail(*args):
            raise RuntimeError("Offline")
        self.host.run_job = fail
        record = self.run_day()
        self.assertEqual(record["latest"]["timing"],"failed")
        self.assertTrue(record["books"]["A"]["orders"])
        self.assertFalse(record["books"]["B"]["orders"])
        self.assertEqual(self.run_day()["status"],"already_recorded")

    def test_late_answer_and_closed_market(self):
        def late(*args):
            self.assess(*args)
            self.clock = window(DAY)[1]
        self.host.run_job = late
        self.assertEqual(self.run_day()["latest"]["timing"],"late")
        self.assertFalse(replay(self.root)[2]["books"]["B"]["orders"])
        self.clock = stamp(T0)
        self.assertEqual(self.run_day()["status"],"exchange_closed")

    def test_no_call_without_work_or_time(self):
        self.clock = window(DAY)[1]
        self.assertEqual(self.run_day()["status"],"window_closed")
        self.clock -= timedelta(minutes=1)
        self.assertEqual(self.run_day()["latest"]["timing"],"too_late")
        self.assertEqual(self.calls,0)

    def test_data_failure_recorded_instead_of_empty_review(self):
        data = daily()
        data["opinions"].clear()
        with self.assertRaisesRegex(ValueError,"Incomplete"):
            self.run_day(data)
        self.assertEqual(self.run_day()["status"],"data_unavailable")
        self.assertEqual(dashboard(replay(self.root))["reviews"],0)
