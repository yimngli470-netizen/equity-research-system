"""Simulated ticks only. No provider, production path, broker or network."""
from contextlib import ExitStack
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

import paper_arena as arena
from paper_arena import f, book, market
from arena_managers import decode, question, unique_fields

SESSIONS = ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]


def decision(s="EXTRA", target=10):
    return dict(symbol=s, action="hold" if target is None else "sell" if target == 0 else "target",
                target_pct=target, thesis="private thesis " + s, invalidation="Margins fall")


def report(*decisions):
    return dict(summary="Review of sources", decisions=list(decisions), sources=["https://www.sec.gov/"])


def chart(s, days):
    n = len(days)
    meta = dict(symbol=s, currency="USD", exchangeTimezoneName="America/New_York", dataGranularity="1d",
                instrumentType="ETF" if s in market.PASSIVE.values() else "EQUITY")
    row = dict(open=[100.]*n, low=[95.]*n, high=[105.]*n, close=[100.]*n, volume=[1234]*n)
    times = [int(datetime.fromisoformat(d+"T14:30:00+00:00").timestamp()) for d in days]
    return dict(chart=dict(result=[dict(meta=meta, timestamp=times, indicators=dict(quote=[row]))], error=None))


class Arena(unittest.TestCase):
    def setUp(self):
        f.activate()
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))/"arena-013"
        self.root.mkdir()
        stack.enter_context(patch.object(arena, "ROOT", self.root))
        self.clock = stack.enter_context(patch.object(f, "now"))
        self.analyst = stack.enter_context(patch.object(arena, "offer", side_effect=self.offer))
        self.feed = stack.enter_context(patch.object(market, "fetch", side_effect=self.fetch))
        self.rows = {"astra":report(decision()), "opus":report(decision("OTHER", 5))}
        self.set_day(0)
        arena.run("register")

    def set_day(self, i):
        self.i = i
        self.clock.return_value = SESSIONS[i]+"T23:00:00Z"

    def fetch(self, url):
        if url == market.DIRECTORY:
            names = ["EXTRA", "OTHER", "BRK.B"] + ["U" + str(i) for i in range(2000)]
            return ("Symbol|Security Name|ETF|Listing Exchange|Test Issue|NextShares\n" +
                    "".join(s+"|Fictional Common Stock|N|Q|N|N\n" for s in names) +
                    "BAD|Warrants|N|Q|N|N\nQQQ|Fund|Y|Q|N|N\nFile Creation Time: 1215202617:00|||||")
        return json.dumps(chart(urlsplit(url).path.split("/")[-1], SESSIONS[:self.i+1]))

    def offer(self, path, job):
        name = job["author"]
        key, at = f.model.digest(job), f.now()
        answer = json.dumps(self.rows[name])
        if name == "astra":
            dest = path/"jobs"/key
            dest.mkdir(parents=True)
            f.model.publish(dest/"request.json", job)
            f.model.publish(dest/"response.json", dict(job_id=key, model=job["model"], run_id=job["run_id"],
                auth="ChatGPT", started_at=at, received_at=at, reasoning="high", accepted_tool_calls=1,
                web_calls=[dict(type="web_search")], answer=answer))
        else:
            path.mkdir()
            f.model.publish(path/"request.json", job)
            f.model.publish(path/"started.json", dict(request_id=key, at=at))
            f.model.publish(path/"outcome.json", dict(job_id=key, at=at, response=dict(answer=answer,
                actual_models=[job["model"]], auth="Claude subscription", effort="high",
                web_calls=[dict(name="WebSearch")])))

    def test_calendar_and_registration(self):
        self.assertIsNone(arena.review_session("2026-12-15T15:00:00Z"))
        self.assertEqual(arena.review_session("2026-12-16T03:30:00Z"), SESSIONS[0])
        self.assertIsNone(arena.review_session("2026-12-25T23:00:00Z"))
        self.assertIsNone(arena.review_session("2026-12-19T23:00:00Z"))
        self.assertEqual(arena.review_session("2026-12-24T19:15:00Z"), "2026-12-24")
        with self.assertRaises(ValueError):
            arena.run("register")
        self.assertEqual(self.analyst.call_count, 0)

    def test_independent_execution_and_replay(self):
        first = arena.run("tick")
        self.assertEqual(first["reviews"], dict(astra="accepted", opus="accepted"))
        self.assertEqual(first["accounts"]["astra"], dict(equity=100000, pending=1))
        self.assertEqual(arena.run("tick")["status"], "already_recorded")
        self.assertEqual(self.analyst.call_count, 2)
        self.set_day(1)
        self.rows = {"astra":report(decision(target=5)), "opus":report(decision("OTHER",None))}
        r = arena.run("tick")
        self.assertEqual(r["accounts"]["astra"]["equity"], 99994.)
        for call in self.analyst.call_args_list[2:]:
            job = call.args[1]
            other = "OTHER" if job["author"] == "astra" else "EXTRA"
            self.assertNotIn(other, json.dumps(job))
            self.assertNotIn("candidate_rank_order", json.dumps(job))
            self.assertTrue(job["prompt"]["portfolio"]["prior_review"])
        self.set_day(2)
        self.rows = {"astra":report(decision(target=0)), "opus":report(decision("OTHER",None))}
        arena.run("tick")
        self.set_day(3)
        self.rows = {"astra":report(), "opus":report(decision("OTHER",None))}
        r = arena.run("tick")
        self.assertEqual(r["accounts"]["astra"]["equity"], 99987.)
        self.feed.reset_mock()
        self.assertEqual(arena.run("verify")["head"], r["head"])
        self.assertEqual(self.analyst.call_count, 8)
        self.feed.assert_not_called()
        p = self.root/"days"/SESSIONS[1]/"result.json"
        p.write_text("{}")
        with self.assertRaisesRegex(ValueError, "seal"):
            arena.run("verify")

    def test_invalid_one_does_not_block_peer(self):
        self.rows["astra"] = report(decision(target=20))
        r = arena.run("tick")
        self.assertEqual(r["reviews"], dict(astra="failed", opus="accepted"))
        self.assertEqual(r["accounts"]["astra"]["pending"], 0)
        self.assertEqual(r["accounts"]["opus"]["pending"], 1)
        self.assertEqual(arena.run("verify")["head"], r["head"])

    def test_nonstock_and_cash(self):
        self.rows = {"astra":report(decision("SPY"), decision("BAD"), decision("ZZZZZ")), "opus":report()}
        r = arena.run("tick")
        self.assertEqual(r["reviews"], dict(astra="accepted", opus="accepted"))
        self.assertEqual([v["pending"] for v in r["accounts"].values()], [0, 0, 1, 1])
        record = f.read(self.root/"days"/SESSIONS[1]/"result.json")
        self.assertEqual([c["status"] for c in record["managers"]["astra"]["checks"]], ["not_ordered"]*3)

    def test_invalid_proposals(self):
        job = question("astra", SESSIONS[1], {}, book.empty(), book.RULES, None)
        for rows in [[decision(target=v)] for v in (16, 0, None, -2, True, float("nan"))] + [
            [decision(),decision()], [decision("a/b")], [decision("BRK-B"),decision("BRK.B")],
            [decision("U"+str(i),15) for i in range(7)]]:
            with self.assertRaises(ValueError):
                decode(report(*rows), job)
        with self.assertRaises(ValueError):
            unique_fields([("a", 0),("a",1)])
        for source in ["javascript:alert(1)", "http://", "https://a@b/"]:
            with self.assertRaises(ValueError):
                decode(dict(report(), sources=[source]), job)

    def test_no_backfill(self):
        arena.run("tick")
        self.set_day(2)
        self.rows = {"astra":report(decision(target=None)), "opus":report(decision("OTHER",None))}
        result = arena.run("tick")
        self.assertEqual(result["missed"], [SESSIONS[1]])
        self.assertEqual(self.analyst.call_count, 4)
        self.assertEqual(result["accounts"]["astra"]["equity"], 99994.)

    def test_drift_and_interrupt(self):
        (self.root/"attempts"/"partial").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "Unsealed"):
            arena.run("tick")
        with patch.dict(book.RULES, slippage_bps=9):
            with self.assertRaisesRegex(ValueError, "protocol"):
                arena.run("tick")
        self.analyst.assert_not_called()

    def test_missing_price(self):
        self.feed.side_effect = OSError("Unavailable")
        with self.assertRaises(OSError):
            arena.run("tick")
        self.analyst.assert_not_called()
        self.assertTrue(list((self.root/"gaps").glob("*/gap.json")))

    def test_price_identity_and_completed_close(self):
        pkg = chart("EXTRA", SESSIONS[:1])
        data = pkg["chart"]["result"][0]
        data["indicators"]["quote"][0]["close"] = [None]
        close = int(datetime.fromisoformat("2026-12-15T21:00:00Z").timestamp())
        data["meta"].update(regularMarketTime=close+83, regularMarketVolume=1234, regularMarketDayLow=95,
                            regularMarketDayHigh=105, regularMarketPrice=102.)
        self.assertEqual(market.parse("EXTRA", pkg, SESSIONS[:1])[SESSIONS[0]]["close"], 102)
        for changes in [dict(regularMarketTime=close-10), dict(regularMarketTime=close+800),
                        dict(regularMarketVolume=10), dict(regularMarketPrice=110),
                        dict(currency="EUR"), dict(instrumentType="ETF")]:
            tmp = deepcopy(pkg)
            tmp["chart"]["result"][0]["meta"].update(changes)
            with self.assertRaises(ValueError):
                market.parse("EXTRA", tmp, SESSIONS[:1])

    def test_split_and_distribution(self):
        state = book.advance(book.empty(), {}, SESSIONS[:1])
        book.propose(state,report(decision()),{"EXTRA":100},f.now())
        rows = market.parse("EXTRA",chart("EXTRA",SESSIONS[:3]),SESSIONS[:3])
        rows[SESSIONS[2]].update(open=50, close=50, split=2, dividend=.50)
        result = book.advance(state, {"EXTRA":rows}, SESSIONS[:3])
        self.assertEqual(result["positions"]["EXTRA"]["quantity"],200)
        self.assertEqual(result["dividends"],100)
        self.assertEqual(f.eng.equity(result),100094)
        with self.assertRaises(ValueError):
            book.propose(state,report(),{},f.now())
        rows[SESSIONS[0]]["close"]=200
        with self.assertRaisesRegex(ValueError,"Revised"):
            book.advance(state, {"EXTRA":rows}, SESSIONS[:3])


if __name__ == "__main__":
    unittest.main()
