"""Offline replay of a model change across two independent Arena books."""
from copy import deepcopy
import json
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch

import arena_intraday as live
import arena_opus
import paper_arena as arena
from paper_arena import f
import test_paper_arena as legacy


class OpusVersion(unittest.TestCase):
    def test_model_follows_the_review_session_and_must_match_every_response(self):
        def job(day):
            return arena.question("opus", day, {"session":day}, arena.book.empty(),
                                  arena.book.RULES, None, slot="1030")

        old, new = job("2026-12-23"), job("2026-12-24")
        self.assertEqual(old["model"], "claude-opus-5")
        self.assertEqual(new["model"], "claude-opus-5-6")
        self.assertEqual(arena.registration("2026-12-24")["models"],
                         dict(arena.MODELS, opus=new["model"]))
        self.assertEqual(list(live.windows("2026-12-24")), ["1030"])
        with patch.object(arena_opus, "subscription", return_value=("cli", {})) as login, \
             patch("subprocess.run") as cli:
            with self.assertRaisesRegex(RuntimeError, "Expected an Arena"):
                arena_opus.research_opus(dict(new, model=old["model"]))
            login.assert_not_called()
            for models in [[new["model"]], [old["model"]], [new["model"], old["model"]]]:
                messages = [dict(type="assistant", message=dict(model=m)) for m in models]
                messages.append(dict(type="result", subtype="success", result="OK"))
                cli.return_value = CompletedProcess([], 0, "\n".join(map(json.dumps, messages)), "")
                if models == [new["model"]]:
                    self.assertEqual(arena_opus.research_opus(new)["actual_models"], models)
                else:
                    with self.assertRaisesRegex(ValueError, "did not confirm"):
                        arena_opus.research_opus(new)
                args = cli.call_args.args[0]
                self.assertEqual(args[args.index("--model")+1], new["model"])
            self.assertEqual(cli.call_count, 3)


class Amendment(unittest.TestCase):
    def setUp(self):
        days = ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"]
        self.enterContext(patch.object(legacy, "SESSIONS", days))
        fixture = legacy.Arena()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture, self.root = fixture, fixture.root
        fixture.rows = {name:legacy.report() for name in arena.MODELS}
        fixture.feed.side_effect = lambda url: fixture.fetch(url).replace("1215202617:", "1221202617:")
        first = arena.run("tick")
        boundary = arena.run("isolate", first["head"])
        link = f.model.load(self.root/"portfolios.json")
        origin = f.digest(link)
        current = link["protocol"]
        research = dict(current, source={**current["source"], **arena.BEFORE_OPUS_56})
        capture = arena.pre_research(research)
        purchase = dict(capture, source={**capture["source"], **arena.BEFORE_CAPTURE})
        previous = {k:v for k,v in live.POLICY.items() if k != "entry_policy"}
        rows = deepcopy(boundary["portfolios"])
        with patch.object(live, "POLICY", previous):
            note = live.activate(self.root, live.pre_entry_protocol(purchase), origin, rows, boundary["head"])
        for k, row in rows.items():
            row.update(head=f.digest(dict(previous=row["head"], intraday=f.digest(note), manager=k)), slots=[])
        parent, states, history, days = arena.replay(f.read(self.root/"manifest.json"))

        def publish():
            return arena.publish_branches(parent, origin, days, rows)["head"]

        amendment = live.activate_entries(self.root, purchase, origin, rows, publish())["amendment"]
        for k, row in rows.items():
            row.update(head=f.digest(dict(previous=row["head"], purchase_policy=f.digest(amendment), manager=k)))

        def append(day, slot):
            for name, row in rows.items():
                head, states[name] = live.append(self.root/"portfolios"/name, name, states[name],
                                                 history.get(name), row["head"], day, slot, fixture.offer)
                key = day+"-"+slot
                row.update(head=head, slots=row["slots"]+[key], as_of=key, through=states[name]["history"][-1]["session"])

        fixture.set_day(1)
        append("2026-12-22", "close")
        closing = publish()
        arena.activate_transport(capture, origin, rows, closing)
        arena.activate_transport(research, origin, rows, closing, arena.RESEARCH_TOOLS)
        fixture.clock.return_value = "2026-12-23T19:30:01Z"
        append("2026-12-23", "1430")
        fixture.set_day(2)
        self.head = publish()
        fixture.analyst.reset_mock()

    def test_cutover_preserves_old_jobs_and_defers_new_model_until_next_session(self):
        before = f.files(self.root/"portfolios")
        update = arena.run("opus-56", self.head)
        self.assertEqual(update["status"], "activated", update["portfolios"])
        self.assertEqual(update["head"], self.head)
        self.assertEqual(before, f.files(self.root/"portfolios"))
        self.assertEqual(arena.run("verify")["head"], self.head)
        with self.assertRaisesRegex(ValueError, "already registered"):
            arena.run("opus-56", self.head)
        self.assertEqual(arena.run("tick")["through"], "2026-12-23")
        self.fixture.analyst.assert_not_called()
        self.fixture.clock.return_value = "2026-12-24T15:30:01Z"
        tomorrow = arena.run("tick")
        self.assertEqual(tomorrow["reviews"], {"astra":"accepted", "opus":"accepted"}, tomorrow)
        jobs = [c.args[1] for c in self.fixture.analyst.call_args_list]
        self.assertEqual({j["author"]:j["model"] for j in jobs}, dict(arena.MODELS, opus="claude-opus-5-6"))
        self.assertEqual(arena.run("verify")["head"], tomorrow["head"])
        self.assertEqual(arena.run("tick")["status"], "already_recorded")
        self.assertEqual(self.fixture.analyst.call_count, 2)

    def test_missing_stale_early_late_and_damaged_registration_block_research(self):
        for command in ["tick", "verify"]:
            with self.assertRaisesRegex(ValueError, "Missing Opus"):
                arena.run(command)
        with self.assertRaisesRegex(ValueError, "verified portfolio heads"):
            arena.run("opus-56", "stale")
        for at in ["2026-12-23T20:59:59Z", "2026-12-24T14:30:00Z"]:
            self.fixture.clock.return_value = at
            with self.assertRaisesRegex(ValueError, "December 23 close"):
                arena.run("opus-56", self.head)
        self.fixture.set_day(2)
        arena.run("opus-56", self.head)
        path = self.root/arena.OPUS_56
        change = f.model.load(path)
        change["protocol"]["models"]["opus"] = "claude-opus-5"
        path.write_text(json.dumps(dict(record=change, digest=f.model.digest(change))))
        with self.assertRaisesRegex(ValueError, "Changed Opus"):
            arena.run("tick")
        self.fixture.analyst.assert_not_called()
