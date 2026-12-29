"""Timing and replay checks using isolated price fixtures. No live quotes or managers."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import arena_quotes as quotes
import paper_arena as arena
from paper_arena import f
from test_paper_arena import chart

DAY = "2026-12-28"
NOW = f.stamp(DAY+"T15:30:19Z")


def payload(ticker, printed, **fields):
    result = chart(ticker, [DAY])
    opened, close = quotes.bounds(DAY)
    meta = result["chart"]["result"][0]["meta"]
    meta.update(regularMarketTime=int(printed.timestamp()), regularMarketPrice=101.,
                regularMarketDayLow=95., regularMarketDayHigh=105., regularMarketVolume=1234,
                currentTradingPeriod=dict(regular=dict(start=int(opened.timestamp()), end=int(close.timestamp()))))
    meta.update(fields)
    return result


class PriceWindows(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.clock = self.enterContext(patch.object(f, "now", return_value=f.utc(NOW)))
        self.enterContext(patch.object(quotes.time, "sleep"))
        self.deadline = NOW + timedelta(minutes=10)

    def test_research_only_includes_the_15_minute_boundary(self):
        for phase, seconds in [("research",900), ("sizing",60), (None,60)]:
            with self.subTest(phase=phase):
                at = NOW-timedelta(seconds=seconds)
                data = payload("CB", at)
                quote = quotes.read_print("CB", DAY, data, NOW, phase=phase)
                self.assertEqual(quote, {"price":101., "at":f.utc(at)})
                with self.assertRaises(ValueError):
                    quotes.read_print("CB", DAY, data, NOW+timedelta(microseconds=1), phase=phase)
        for bad in [dict(regularMarketTime=int(NOW.timestamp())+1), dict(regularMarketVolume=0),
                    dict(regularMarketTime=int(NOW.timestamp())-86400), dict(exchangeDataDelayedBy=15),
                    dict(currency="CAD"), dict(symbol="OTHER"), dict(regularMarketPrice=110)]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                quotes.read_print("CB", DAY, payload("CB", NOW, **bad), NOW, phase="research")
        with self.assertRaises(ValueError):
            quotes.read_print("CB", DAY, payload("CB", NOW), NOW, after=NOW-timedelta(seconds=1),
                              phase="research")

    def test_december_28_gap_research_and_legacy_replay(self):
        # The first CI and CB prices were 76s and 45s old. Waiting 40s for
        # a newer CI meant the old 60s rule then discarded CB.
        sent = NOW
        at = NOW+timedelta(seconds=40)
        def row(s, when, printed):
            return dict(requested=f.utc(when), received=f.utc(when), data=payload(s, printed))
        cb = row("CB", sent, NOW-timedelta(seconds=45))
        ci = row("CI", sent, NOW-timedelta(seconds=76))
        for subdir, rows in [("original", [ci, row("CI", at, at-timedelta(seconds=5))]), ("new", [ci])]:
            f.write_once(self.folder/subdir/"CB.json", [cb])
            f.write_once(self.folder/subdir/"CI.json", rows)
        args = ({"CB","CI"}, DAY, sent, self.deadline, at)
        old, _ = quotes.batch(self.folder/"original", *args)
        self.assertEqual(set(old), {"CI"})
        marks, _ = quotes.batch(self.folder/"new", *args, phase="research")
        self.assertEqual(set(marks), {"CB","CI"})
        self.assertEqual(marks["CI"]["at"], f.utc(NOW-timedelta(seconds=76)))
        with self.assertRaisesRegex(ValueError, "Skipped a valid price"):
            quotes.batch(self.folder/"original", *args, phase="research")

    def test_slow_peer_refreshes_only_the_name_that_expired_in_flight(self):
        for phase, seconds in [("research",900),("sizing",60)]:
            self.clock.return_value = f.utc(NOW)
            counts = Counter()
            def fetch(symbol, day, sent):
                counts[symbol] += 1
                if symbol == "CB" and counts[symbol] == 1:
                    return payload(symbol, NOW-timedelta(seconds=seconds-1), regularMarketPrice=99.)
                if symbol == "CI":
                    self.clock.return_value = f.utc(NOW+timedelta(seconds=3))
                return payload(symbol, f.stamp(f.now()))
            folder = self.folder/phase
            args = (folder, {"CB","CI","EOG"}, DAY, NOW, self.deadline)
            # Fix scheduling so CI arrives after the first CB quote on every run.
            with patch.object(quotes,"ThreadPoolExecutor",return_value=ThreadPoolExecutor(1)), \
                 patch.object(quotes,"request",side_effect=fetch):
                at = f.stamp(quotes.capture(*args, phase=phase))
            self.assertEqual(counts, {"CB":2, "CI":1, "EOG":1})
            self.assertEqual(len(f.read(folder/"CB.json")),2)
            marks, _ = quotes.batch(*args, at, phase=phase)
            self.assertEqual(marks["CB"]["price"], 101.)
            self.assertEqual(len(marks),3)
            if phase == "sizing":
                with self.assertRaisesRegex(ValueError, "Skipped a valid price"):
                    quotes.batch(folder, {"CB"}, DAY, NOW, self.deadline, at,
                                 after=NOW-timedelta(seconds=seconds+1))
            rows = f.read(folder/"CB.json")
            rows[-1]["requested"] = f.utc(NOW+timedelta(seconds=1))
            (folder/"CB.json").write_text(json.dumps(rows))
            with self.assertRaisesRegex(ValueError, "Skipped a valid price"):
                quotes.batch(*args, at, phase=phase)

    def test_exhaustion_is_bounded_by_symbol_and_does_not_extend_deadlines(self):
        def stale(symbol, day, sent):
            return payload(symbol, NOW-timedelta(seconds=901 if symbol=="CI" else 60))
        args = (self.folder, {"CB","CI"}, DAY, NOW, self.deadline)
        with patch.object(quotes,"request",side_effect=stale) as fetch:
            at = f.stamp(quotes.capture(*args,phase="research"))
            self.assertEqual(Counter(c.args[0] for c in fetch.call_args_list), {"CB":1,"CI":5})
        self.assertEqual(set(quotes.batch(*args,at,phase="research")[0]), {"CB"})
        args = (self.folder/"late", {"CI"}, DAY, NOW, NOW+timedelta(seconds=2))
        with patch.object(quotes,"request",side_effect=stale) as fetch:
            quotes.capture(*args,phase="research")
            self.assertEqual(fetch.call_count,1)

    def test_fills_require_new_print_and_expire_at_90_seconds(self):
        self.assertEqual(quotes.EXPIRY, timedelta(seconds=90))
        for printed, received, expected in [(0,1,False), (1,2,True), (1,62,False), (89,89,True), (89,90,False)]:
            at = NOW+timedelta(seconds=received)
            folder = self.folder/f"fill-{printed}-{received}"
            f.write_once(folder/"CB.json",[dict(requested=f.utc(NOW), received=f.utc(at),
                                                data=payload("CB",NOW+timedelta(seconds=printed)))])
            marks,_ = quotes.batch(folder, {"CB"}, DAY, NOW, NOW+quotes.EXPIRY, at, after=NOW)
            self.assertEqual("CB" in marks, expected)


class QuoteAmendment(unittest.TestCase):
    def test_registered_policy_is_prospective_and_both_original_heads_stay_sealed(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(arena, "ROOT",root))
        self.enterContext(patch.object(f,"now",return_value="2026-12-29T03:00:00Z"))
        protocol = arena.registration("2026-12-15")
        prior = dict(protocol,source={**protocol["source"],**arena.BEFORE_REVIEW_QUOTES},
                     models=arena.models_on(DAY))
        f.model.publish(root/arena.OPUS_56,dict(protocol=prior))
        origin = "original"
        key = DAY+"-close"
        rows, heads = {}, {}
        for name in arena.MODELS:
            folder = root/"portfolios"/name/"sessions"/key
            seal = dict(previous=name)
            f.write_once(folder/"seal.json",seal)
            f.model.publish(folder/"start.json",dict(started="2026-12-29T01:30:00Z"))
            heads[name] = f.digest(seal)
            rows[name] = dict(head=heads[name],slots=[key],through=DAY,as_of=key)
        head = f.digest(dict(previous=origin,heads=heads))
        f.write_once(root/"dashboard.json",dict(head=head))
        original = f.files(root/"portfolios")
        self.assertEqual(arena.transport_protocol(protocol,origin,True,arena.REVIEW_QUOTES),(prior,None))
        with self.assertRaisesRegex(ValueError,"verified portfolio heads"):
            arena.activate_transport(protocol,origin,rows,"wrong",arena.REVIEW_QUOTES)
        change = arena.activate_transport(protocol,origin,rows,head,arena.REVIEW_QUOTES)
        self.assertEqual(change["effective"],"2026-12-29")
        self.assertEqual(change["heads"],heads)
        self.assertEqual(change["policy"], dict(research_max_age_seconds=900,max_age_seconds=60,
                                               expires_seconds=90,attempts_per_symbol=5))
        self.assertEqual(f.files(root/"portfolios"),original)
        with self.assertRaisesRegex(ValueError,"already registered"):
            arena.transport_protocol(protocol,origin,True,arena.REVIEW_QUOTES)
        with patch.dict(arena.intraday.QUOTE_POLICY,research_max_age_seconds=901):
            with self.assertRaisesRegex(ValueError,"Changed review quote policy"):
                arena.transport_protocol(protocol,origin,False,arena.REVIEW_QUOTES)
        altered = dict(protocol,source={**protocol["source"],"arena_quotes.py":"changed"})
        with self.assertRaisesRegex(ValueError,"Changed review quotes registration"):
            arena.transport_protocol(altered,origin,False,arena.REVIEW_QUOTES)
