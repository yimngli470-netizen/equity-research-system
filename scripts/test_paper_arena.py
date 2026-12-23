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
import arena_astra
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
        # Exercise historical combined receipts and the transition in the same suite.
        f.write_once(self.root/"manifest.json", arena.registration(SESSIONS[0]))
        arena.run("verify")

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
            f.model.publish(dest/"web-events.json", dict(job_id=key, searches=1, events_sha256="test"))
            f.model.publish(dest/"response.json", dict(job_id=key, model=job["model"], run_id=job["run_id"], events_sha256="test",
                auth="ChatGPT", started_at=at, received_at=at, reasoning="high", accepted_tool_calls=1,
                web_calls=[dict(type="web_search")], answer=answer))
        else:
            path.mkdir()
            f.model.publish(path/"request.json", job)
            f.model.publish(path/"started.json", dict(request_id=key, at=at))
            f.model.publish(path/"outcome.json", dict(job_id=key, at=at, response=dict(answer=answer,
                actual_models=[job["model"]], auth="Claude subscription", effort="high",
                web_calls=[dict(name="WebSearch")])))

    def test_host_subscription_receipts_use_only_the_intended_credentials_and_research_tools(self):
        import os
        import subprocess
        import arena_managers
        import arena_opus
        import arena_research as tools

        def completed(args, **options):
            env = options["env"]
            self.assertNotIn("ANTHROPIC_API_KEY", env)
            self.assertNotIn("OPENAI_API_KEY", env)
            if args[1:3] == ["auth", "status"] or "-p" in args:
                self.assertEqual(env[arena_opus.TOKEN], "test-subscription")
                self.assertEqual(env["HOME"], options["cwd"])
                if "-p" in args:
                    self.assertEqual(args[args.index("--tools")+1], "WebSearch,WebFetch")
                    self.assertIn("--strict-mcp-config",args)
                    self.assertEqual(json.loads(args[args.index("--mcp-config")+1]),
                                     {"mcpServers":{"arena":tools.server()}})
                    self.assertEqual(set(args[args.index("--allowedTools")+1].split(",")),
                                     set(tools.OPUS_MCP) | {"WebSearch","WebFetch"})
                    self.assertEqual(env["ENABLE_TOOL_SEARCH"],"false")
                    self.assertIn("--no-session-persistence",args)
                    text = "\n".join(map(json.dumps, [
                        dict(type="assistant", message=dict(model=arena.MODELS["opus"],
                            content=[dict(type="tool_use", name="WebSearch")])),
                        dict(type="result", subtype="success", result=json.dumps(report()))]))
                else:
                    text = json.dumps(dict(loggedIn=True, authMethod="oauth_token", apiProvider="firstParty"))
            else:
                self.assertNotIn(arena_opus.TOKEN, env)
                if "status" in args:
                    text = "Logged in using ChatGPT"
                else:
                    self.assertIn("--ephemeral", args)
                    self.assertIn("--ignore-user-config", args)
                    self.assertIn("shell_tool", args)
                    self.assertTrue(all(t in args for t in tools.codex_args()))
                    self.assertIn('forced_login_method="chatgpt"', args)
                    self.assertIn("read-only", args)
                    text = "\n".join(map(json.dumps, [
                        dict(type="thread.started"), dict(type="turn.started"),
                        dict(type="item.completed", item=dict(type="web_search")),
                        dict(type="item.completed", item=dict(type="agent_message",text=json.dumps(report()))),
                        dict(type="turn.completed")]))
                    options["stdout"].write(text.encode())
                    Path(args[args.index("--output-last-message")+1]).write_text(json.dumps(report()))
            return subprocess.CompletedProcess(args, 0, text, "")

        with patch.dict(os.environ, {arena_opus.TOKEN:"test-subscription", "OPENAI_API_KEY":"ignore",
                                    "ANTHROPIC_API_KEY":"ignore"}), \
             patch("subprocess.run",side_effect=completed) as calls, patch.object(arena_astra,"now",f.now):
            for manager in arena.MODELS:
                job = question(manager, SESSIONS[1], {}, book.empty(), book.RULES, None)
                folder = self.root/manager
                arena_managers.offer(folder, job)
                response = arena_managers.receipt(folder, job, f.now(), f.now())
                self.assertEqual(decode(response["answer"],job), report())
                with self.assertRaises(FileExistsError):
                    arena_managers.offer(folder, job)
            self.assertEqual(calls.call_count, 4)
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY":"ignore"},clear=True), \
             patch.object(arena_opus, "APP", self.root), patch("subprocess.run") as cli:
            with self.assertRaisesRegex(RuntimeError, "configured Claude"):
                arena_opus.subscription(str(self.root))
            cli.assert_not_called()
            (self.root/".env").write_text('CLAUDE_CODE_OAUTH_TOKEN="test-subscription"\n')
            cli.return_value = subprocess.CompletedProcess([], 0, json.dumps(
                dict(loggedIn=True, authMethod="api_key", apiProvider="firstParty")), "")
            with self.assertRaisesRegex(RuntimeError, "authentication"):
                arena_opus.subscription(str(self.root))
            self.assertEqual(cli.call_count, 1)

    def test_web_envelope(self):
        start = [dict(type="thread.started"), dict(type="turn.started")]
        end = [dict(type="item.completed", item=dict(type="agent_message", text="report")),
               dict(type="turn.completed")]
        wrapper = dict(type="tool_call", id="w", tool="exec")
        opened = dict(type="item.started", item=wrapper)
        closed = dict(type="item.completed", item=wrapper)
        web = dict(type="item.completed", item=dict(type="web_search"))
        def stream(*items):
            return "\n".join(map(json.dumps, start+list(items)+end))
        calls, wrappers = [], []
        self.assertEqual(arena_astra.inspect_web(stream(opened,web,closed), calls, wrappers)[0], "report")
        self.assertEqual((len(calls),len(wrappers)), (1,1))
        for items in [(opened,closed),
                      (dict(opened,item=dict(wrapper, tool="shell")),web),
                      (opened,dict(closed,item=dict(type="command_execution")),web,closed)]:
            with self.assertRaises(ValueError):
                arena_astra.inspect_web(stream(*items), [], [])

    def launch(self, retry, stop_at_launch=False):
        reg = arena.launch_protocol(arena.original_registration(SESSIONS[0]))
        (self.root/"manifest.json").write_text(json.dumps(reg))
        def reject(path, job):
            if job["author"] == "astra":
                raise ValueError("Rejected non-analyst event: tool_call")
            self.offer(path, job)
            raise ValueError("Missing or excessive citations")
        self.analyst.side_effect = reject
        states = {k:book.empty() for k in (*arena.MODELS, *arena.PASSIVE)}
        self.assertEqual(arena.tick(reg, f.digest(reg), states, {}, None), "recorded")
        first = self.root/"days"/SESSIONS[1]
        original = f.files(first)
        self.analyst.reset_mock()
        self.analyst.side_effect = self.offer
        with self.assertRaisesRegex(ValueError,"Missing launch correction"):
            arena.run("tick")
        outcome = arena.run("repair-both" if retry else "repair-opus")
        self.assertEqual(outcome["reviews"],dict(astra="accepted" if retry else "failed", opus="accepted"))
        self.assertEqual(arena.run("verify"),outcome)
        self.assertEqual(f.files(first),original)
        self.assertEqual(f.read(self.root/"launch-receipt"/"seal.json")["previous"],
                         f.digest(f.read(first/"seal.json")))
        with self.assertRaisesRegex(ValueError, "only once"):
            arena.run("repair-both")
        self.assertEqual(self.analyst.call_count, int(retry))
        if retry:
            self.assertEqual(self.analyst.call_args.args[1]["author"], "astra")
        if stop_at_launch:
            return
        separated = arena.run("separate", outcome["head"])
        self.assertEqual(separated["accounts"], {k:outcome["accounts"][k] for k in arena.MODELS})
        self.set_day(1)
        self.rows["opus"] = report(decision("OTHER",None))
        self.assertEqual(arena.run("tick")["accounts"]["opus"]["equity"],99996.5)
        self.assertEqual(arena.run("verify")["reviews"]["opus"],"accepted")
        (self.root/"launch-receipt"/"result.json").write_text("{}")
        with self.assertRaisesRegex(ValueError,"Changed launch"):
            arena.run("verify")

    def test_launch_recheck(self):
        self.launch(False)

    def test_launch_recovery(self):
        self.launch(True)

    def test_citations_accept_one_link_without_changing_evidence(self):
        job = question("astra", SESSIONS[1], {}, book.empty(), book.RULES, None)
        source = "https://example.org/a_(filing)?x=1&y=2"
        doc = dict(report(decision()), sources=[f"[Company filing]({source})", "https://sec.gov/"])
        raw = deepcopy(doc)
        self.assertEqual(decode(doc, job)["sources"], [source, "https://sec.gov/"])
        self.assertEqual(doc, raw)
        for link in ["[link](javascript:alert(1))", "[A](https://bad.example) [B](https://example.org)",
                     "[A](https://user@example.org)", "[A](https://example.org) some prose",
                     "[A](https://example.org/a b)", "[A](https://example.org/a))", "https://a\\b",
                     "https://example.org:bad/", "[A](data:text/html,hello)", "ftp://example.org",
                     "[A](https://example.org/\n)", "https://example.org" + "x"*2050]:
            with self.subTest(link=link[:30]), self.assertRaises(ValueError):
                decode(dict(doc, sources=[link]), job)
        with self.assertRaisesRegex(ValueError, "allocation"):
            decode(dict(doc, decisions=[decision(target=17)]), job)

    @staticmethod
    def minutes(s):
        pkg = chart(s, [SESSIONS[2]])
        data = pkg["chart"]["result"][0]
        data["meta"]["dataGranularity"] = "1m"
        start, end = arena.average.session_seconds()
        data["timestamp"] = list(range(start, end + 1, 60))
        data["indicators"]["quote"] = [{"close":[99.,103.]*195 + [9999.]}]
        return pkg

    def test_average_checks_every_regular_minute(self):
        data = self.minutes("EXTRA")
        day = dict(low=96., high=104., split=1.)
        self.assertEqual(arena.average.minute_mean("EXTRA", data, day), 101.)
        for change in ("duplicate", "gap", "null", "wrong", "nan"):
            pkg = deepcopy(data)
            d = pkg["chart"]["result"][0]
            if change == "duplicate":
                d["timestamp"][3] = d["timestamp"][2]
            elif change == "gap":
                d["timestamp"].pop(200)
            elif change == "wrong":
                d["meta"]["symbol"] = "OTHER"
            else:
                d["indicators"]["quote"][0]["close"][0] = None if change == "null" else float("nan")
            with self.subTest(change=change), self.assertRaises(ValueError):
                arena.average.minute_mean("EXTRA", pkg, day)

    def test_average_correction_preserves_record_and_evening_decision(self):
        current = arena.original_registration(SESSIONS[0])
        prior = arena.average.prior_protocol(current)
        symbols = ["U"+str(i) for i in range(10)]
        def old_decode(raw, job):
            if job["author"] == "astra":
                raise ValueError("Malformed citation")
            return decode(raw, job)
        with patch.object(arena, "original_registration", return_value=prior), \
             patch.object(arena.average, "prior_protocol", return_value=current):
            self.launch(False, stop_at_launch=True)
            self.set_day(1)
            self.rows["opus"] = report(decision("OTHER",None))
            self.rows["astra"] = dict(report(*(decision(s, 9.6) for s in symbols)),
                                      sources=["[Original research](https://example.org/)"])
            with patch.object(arena, "decode", side_effect=old_decode):
                # Recreate the original combined day with the original mandate.
                reg = f.read(self.root/"manifest.json")
                head, states, memory, days = arena.replay(reg)
                arena.tick(reg, head, states, memory, SESSIONS[0])
                failed = arena.run("verify")
        self.assertEqual(failed["reviews"]["astra"], "failed")
        self.analyst.reset_mock()
        self.set_day(2)
        before = f.files(self.root/"days")
        def with_minutes(url):
            if "interval=1m" in url:
                return json.dumps(self.minutes(urlsplit(url).path.rsplit("/",1)[1]))
            return self.fetch(url)
        self.feed.side_effect = with_minutes
        with self.assertRaisesRegex(ValueError, "pre-correction head"):
            arena.run("assume-dec17", "wrong")
        applied = arena.run("assume-dec17", failed["head"])
        self.assertEqual(f.files(self.root/"days"), before)
        self.assertEqual(applied["accounts"]["astra"], dict(equity=98981.5, pending=0))
        self.assertEqual(applied["reviews"]["astra"], "assumed")
        self.assertEqual(applied["through"],SESSIONS[2])
        self.assertEqual(applied["next_open"],SESSIONS[3])
        self.feed.reset_mock()
        self.assertEqual(applied,arena.run("verify"))
        self.feed.assert_not_called()
        self.analyst.assert_not_called()
        with self.assertRaises(ValueError):
            arena.run("assume-dec17",failed["head"])
        with self.assertRaisesRegex(ValueError, "verified head"):
            arena.run("separate", "wrong")
        with self.assertRaisesRegex(ValueError, "Separate"):
            arena.run("tick")
        prior_files = f.files(self.root/"days")
        separated = arena.run("separate", applied["head"])
        self.assertEqual(prior_files, f.files(self.root/"days"))
        self.assertEqual(separated["through"], applied["through"])
        self.assertEqual(separated["accounts"], {k:applied["accounts"][k] for k in arena.MODELS})
        self.assertEqual(separated["benchmarks"]["spy"]["equity"], applied["accounts"]["spy"]["equity"])
        self.assertEqual(arena.run("verify")["head"], separated["head"])
        self.assertNotEqual(applied["head"], separated["head"])
        self.analyst.assert_not_called()
        self.feed.assert_not_called()
        with self.assertRaisesRegex(ValueError, "combined ledger"):
            arena.run("separate", separated["head"])
        self.rows["astra"] = report(*(decision(s,None) for s in symbols))
        self.rows["astra"]["sources"] = ["[New research](https://example.org/after)"]
        regular = arena.run("tick")
        self.assertEqual(regular["status"], "recorded")
        self.assertEqual(regular["reviews"]["astra"], "accepted")
        self.assertEqual(regular["accounts"], separated["accounts"])
        self.assertEqual(arena.run("tick")["status"], "already_recorded")
        self.assertEqual(self.analyst.call_count, 2)
        packets = {c.args[1]["author"]:c.args[1]["prompt"]["portfolio"] for c in self.analyst.call_args_list}
        self.assertEqual(set(packets["astra"]["holdings"]),set(symbols))
        self.assertEqual(len(packets["astra"]["recent_activity"]),10)
        self.assertEqual(packets["astra"]["prior_review"]["sources"], ["https://example.org/"])
        self.assertEqual(set(packets["opus"]["holdings"]),{"OTHER"})
        self.set_day(3)
        self.assertEqual(arena.run("tick")["accounts"],separated["accounts"])
        (self.root/arena.average.FOLDER/"minutes"/"U1.json").write_text("{}")
        with self.assertRaisesRegex(ValueError,"average correction seal"):
            arena.run("verify")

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
        self.assertEqual([v["pending"] for v in r["accounts"].values()], [0, 0])
        for key in arena.PASSIVE:
            index = f.read(self.root/"indexes"/key/"dashboard.json")["record"]["account"]
            self.assertEqual(len(index["pending"]), 1)
        record = f.read(self.root/"days"/SESSIONS[1]/"result.json")
        self.assertEqual([c["status"] for c in record["managers"]["astra"]["checks"]], ["not_ordered"]*3)

    def test_managers_publish_first_and_indexes_can_catch_up_without_model_calls(self):
        observations = []
        def outage(url):
            if any("/"+s+"?" in url for s in arena.PASSIVE.values()):
                observations.append((self.analyst.call_count, f.read(self.root/"dashboard.json")["days"]))
                raise OSError("index outage")
            return self.fetch(url)
        self.feed.side_effect = outage
        r = arena.run("tick")
        self.assertEqual(observations, [(2, SESSIONS[1:2])]*2)
        self.assertTrue(all("unavailable" in v for v in r["benchmarks"].values()))
        self.assertEqual(set(r["accounts"]), set(arena.MODELS))
        self.assertEqual(r["reviews"], dict(astra="accepted", opus="accepted"))
        self.assertEqual(set(f.read(self.root/"days"/SESSIONS[1]/"result.json")["accounts"]), set(arena.MODELS))
        for call in self.analyst.call_args_list:
            self.assertEqual(set(call.args[1]["prompt"]["market"]), {"session", "as_of"})
        self.assertFalse((self.root/"days"/SESSIONS[1]/"prices").exists())
        self.feed.side_effect = self.fetch
        self.set_day(1)
        self.rows = {"astra":report(decision(target=None)), "opus":report(decision("OTHER",None))}
        r = arena.run("tick")
        self.assertEqual(r["benchmarks"]["spy"]["through"], SESSIONS[1])
        equity = r["benchmarks"]["spy"]["equity"]
        self.assertLess(equity, 100000)
        self.assertEqual(arena.run("indexes")["head"], r["head"])
        self.assertEqual(arena.run("verify")["benchmarks"]["spy"]["equity"], equity)
        self.assertEqual(self.analyst.call_count, 4)
        # Damage to a separate index receipt affects that comparison alone.
        (self.root/"indexes"/"spy"/"quotes"/(SESSIONS[1]+".json")).write_text("{}")
        self.set_day(2)
        r = arena.run("tick")
        self.assertIn("unavailable", r["benchmarks"]["spy"])
        self.assertEqual(r["benchmarks"]["qqq"]["through"], SESSIONS[2])
        self.assertEqual(r["reviews"], dict(astra="accepted", opus="accepted"))
        self.assertEqual(arena.run("verify")["head"], r["head"])
        self.assertEqual(self.analyst.call_count, 6)

    def test_revision_only_affects_the_index_with_the_changed_quote(self):
        arena.run("tick")
        self.set_day(1)
        self.rows = {"astra":report(decision(target=None)), "opus":report(decision("OTHER",None))}
        arena.run("tick")
        def revision(url):
            if "/SPY?" not in url:
                return self.fetch(url)
            pkg = chart("SPY", SESSIONS[:self.i+1])
            pkg["chart"]["result"][0]["indicators"]["quote"][0]["close"][-2] = revised
            return json.dumps(pkg)
        self.feed.side_effect = revision
        revised = 100.03
        self.set_day(2)
        r = arena.run("tick")
        self.assertEqual(r["benchmarks"]["spy"]["revisions"], [
            dict(booked=100., provider=100.03, session=SESSIONS[1])])
        self.assertEqual(r["benchmarks"]["spy"]["equity"], r["benchmarks"]["qqq"]["equity"])
        self.set_day(3)
        revised = 102.
        r = arena.run("tick")
        self.assertIn("Revised booked price", r["benchmarks"]["spy"]["unavailable"])
        self.assertEqual(r["benchmarks"]["qqq"]["through"], SESSIONS[3])
        self.assertEqual(r["reviews"], dict(astra="accepted", opus="accepted"))
        self.assertTrue(list((self.root/"indexes"/"spy"/"gaps").glob("*.json")))
        self.feed.side_effect = self.fetch
        result = arena.run("indexes")
        self.assertEqual(result["head"], r["head"])
        self.assertEqual(result["benchmarks"]["spy"]["through"], SESSIONS[3])
        self.assertEqual(self.analyst.call_count, 8)

    def test_manager_has_no_study_dependencies_or_optional_module_gate(self):
        import sys
        pinned = f.read(self.root/"manifest.json")["source"]
        self.assertTrue(all(p.startswith("arena_") or p == "paper_arena.py" for p in pinned))
        with patch.dict(sys.modules, {"arena_indexes": None, "paper_forward": None,
                                      "paper_pilot_engine": None, "app.assessments.opus": None}):
            r = arena.run("tick")
            self.assertEqual(r["reviews"], dict(astra="accepted", opus="accepted"))
            self.assertEqual(arena.run("verify")["head"], r["head"])
            self.assertIn("unavailable", r["benchmarks"])
        self.assertEqual(self.analyst.call_count, 2)

    def test_corroborated_close_only_on_disputed_bar_never_fills(self):
        pkg = chart("CAT", SESSIONS[:1])
        data = pkg["chart"]["result"][0]
        data["indicators"]["quote"][0].update(open=[565.755], low=[567.], high=[579.72], close=[None])
        close = int(datetime.fromisoformat("2026-12-15T21:00:00Z").timestamp())
        data["meta"].update(regularMarketTime=close+3, regularMarketVolume=1234, regularMarketDayLow=567.,
                            regularMarketDayHigh=579.72, regularMarketPrice=571.11)
        bar = market.parse("CAT", pkg, SESSIONS[:1], mark_only=True)[SESSIONS[0]]
        self.assertEqual(bar["close"], 571.11)
        self.assertEqual(bar["source"], "regularMarketPrice")
        self.assertNotIn("open", bar)
        with self.assertRaisesRegex(ValueError, "geometry"):
            market.parse("CAT", pkg, SESSIONS[:1])
        for change in [dict(regularMarketVolume=1), dict(regularMarketTime=close+640),
                       dict(regularMarketDayLow=565.), dict(regularMarketPrice=580.),
                       dict(regularMarketPrice=False), dict(regularMarketPrice=float("nan"))]:
            copy = deepcopy(pkg)
            copy["chart"]["result"][0]["meta"].update(change)
            with self.assertRaises(ValueError):
                market.parse("CAT", copy, SESSIONS[:1], mark_only=True)

    def isolate_after_opening(self):
        initial = arena.run("tick")
        with self.assertRaisesRegex(ValueError, "verified manager head"):
            arena.run("isolate", "wrong")
        prior = f.files(self.root/"days")
        migrated = arena.run("isolate", initial["head"])
        self.assertEqual(migrated["accounts"], initial["accounts"])
        self.assertEqual(f.files(self.root/"days"), prior)
        self.assertEqual(arena.run("verify")["head"], migrated["head"])
        self.analyst.reset_mock()
        self.rows = {"astra":report(decision(target=None)), "opus":report(decision("OTHER",None))}
        self.set_day(1)

    def test_price_gap_allows_peer_to_finish_and_retry_only_the_missing_manager(self):
        self.isolate_after_opening()
        def no_open(url):
            if "/EXTRA?" in url:
                pkg = chart("EXTRA", SESSIONS[:2])
                pkg["chart"]["result"][0]["indicators"]["quote"][0]["open"][-1] = 94.
                return json.dumps(pkg)
            return self.fetch(url)
        self.feed.side_effect = no_open
        partial = arena.run("tick")
        self.assertEqual(partial["reviews"], dict(astra="data_gap", opus="accepted"))
        self.assertEqual(partial["accounts"]["astra"]["pending"], 1)
        self.assertEqual(partial["accounts"]["opus"]["pending"], 0)
        self.assertEqual(partial["portfolios"]["astra"]["through"], SESSIONS[0])
        self.assertEqual(partial["portfolios"]["opus"]["through"], SESSIONS[1])
        self.assertEqual(partial["through"], SESSIONS[0])
        self.assertEqual(arena.run("verify")["reviews"], partial["reviews"])
        completed = self.root/"portfolios"/"opus"/"days"
        original = f.files(completed)
        self.assertEqual(self.analyst.call_count, 1)
        self.assertEqual(self.analyst.call_args.args[1]["author"], "opus")
        self.feed.side_effect = self.fetch
        caught_up = arena.run("tick")
        self.assertEqual(caught_up["actions"], dict(astra="recorded", opus="already_recorded"))
        self.assertEqual(caught_up["through"], SESSIONS[1])
        self.assertEqual(caught_up["accounts"]["astra"]["equity"], 99994.)
        self.assertEqual(caught_up["portfolios"]["opus"],partial["portfolios"]["opus"])
        self.assertEqual(original, f.files(completed))
        self.assertEqual(arena.run("tick",manager="astra")["status"], "already_recorded")
        self.assertEqual(self.analyst.call_count, 2)
        self.feed.reset_mock()
        self.assertEqual(arena.run("verify")["head"],caught_up["head"])
        self.feed.assert_not_called()

    def test_damaged_peer_or_interruption_does_not_freeze_other_book(self):
        self.isolate_after_opening()
        self.assertEqual(arena.run("tick")["reviews"],dict(astra="accepted",opus="accepted"))
        self.set_day(2)
        branch = self.root/"portfolios"/"opus"
        (branch/"attempts"/"incomplete").mkdir()
        r = arena.run("tick")
        self.assertEqual(r["reviews"],dict(astra="accepted", opus="blocked"))
        self.assertIn("Unsealed", r["portfolios"]["opus"]["blocked"])
        self.assertEqual(self.analyst.call_count, 3)
        self.set_day(3)
        (branch/"days"/SESSIONS[2]/"result.json").write_text("{}")
        r = arena.run("tick")
        self.assertIn("seal",r["portfolios"]["opus"]["blocked"])
        self.assertEqual(r["portfolios"]["astra"]["through"], SESSIONS[3])
        self.assertNotIn("opus",r["accounts"])
        self.assertEqual(self.analyst.call_count, 4)

    def test_fresh_portfolios_and_registration_guard(self):
        with patch.object(arena,"ROOT",self.root/"new"):
            arena.run("register")
            r = arena.run("tick")
            self.assertEqual(r["status"], "recorded")
            self.assertEqual(r["benchmarks"]["spy"]["through"], SESSIONS[0])
            for k in arena.MODELS:
                day = arena.ROOT/"portfolios"/k/"days"/SESSIONS[1]
                self.assertEqual(set(f.read(day/"result.json")["accounts"]), {k})
                self.assertEqual(set(f.model.load(day/"start.json")["jobs"]), {k})
            with patch.dict(book.RULES, slippage_bps=100):
                with self.assertRaisesRegex(ValueError,"protocol"):
                    arena.run("tick")
            self.assertEqual(self.analyst.call_count,2)

    def test_disputed_open_cannot_fill_or_override_an_unverified_mark(self):
        pkg = chart("EXTRA", SESSIONS[:1])
        data = pkg["chart"]["result"][0]
        data["indicators"]["quote"][0]["open"][0] = 94.
        close = int(datetime.fromisoformat("2026-12-15T21:00:00Z").timestamp())
        data["meta"].update(regularMarketTime=close+3, regularMarketVolume=1234, regularMarketDayLow=95,
                            regularMarketDayHigh=105, regularMarketPrice=100.)
        with self.assertRaisesRegex(ValueError, "geometry"):
            market.parse("EXTRA", pkg, SESSIONS[:1])
        bar = market.parse("EXTRA", pkg, SESSIONS[:1], mark_only=True)[SESSIONS[0]]
        self.assertEqual(bar["close"], 100.)
        self.assertNotIn("open", bar)
        for change in [dict(regularMarketTime=close-1), dict(regularMarketVolume=1),
                       dict(regularMarketPrice=102.), dict(regularMarketDayLow=94.)]:
            revised = deepcopy(pkg)
            revised["chart"]["result"][0]["meta"].update(change)
            with self.assertRaises(ValueError):
                market.parse("EXTRA", revised, SESSIONS[:1], mark_only=True)
        data["indicators"]["quote"][0]["close"][0] = 106.
        data["meta"]["regularMarketPrice"] = 106.
        with self.assertRaises(ValueError):
            market.parse("EXTRA", pkg, SESSIONS[:1], mark_only=True)

    def test_prior_equity_close_is_still_protected(self):
        arena.run("tick")
        self.set_day(1)
        def revised(url):
            if "/OTHER?" not in url:
                return self.fetch(url)
            pkg = chart("OTHER", SESSIONS[:2])
            pkg["chart"]["result"][0]["indicators"]["quote"][0]["close"][0] = 100.03
            return json.dumps(pkg)
        self.feed.side_effect = revised
        with self.assertRaisesRegex(ValueError, "Revised booked price for OTHER"):
            arena.run("tick")
        self.assertEqual(self.analyst.call_count, 2)
        self.assertEqual(arena.run("verify")["through"], SESSIONS[0])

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
        self.assertEqual(f.equity(result),100094)
        with self.assertRaises(ValueError):
            book.propose(state,report(),{},f.now())
        rows[SESSIONS[0]]["close"]=200
        with self.assertRaisesRegex(ValueError,"Revised"):
            book.advance(state, {"EXTRA":rows}, SESSIONS[:3])


if __name__ == "__main__":
    unittest.main()
