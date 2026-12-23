"""Deterministic tests of the web worker. No login, network, or model calls."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import arena_astra as worker
from arena_managers import question, decode, receipt
from paper_arena import book, f


def tool(kind, key="item_1", name="exec"):
    return dict(type="item."+kind, item=dict(type="tool_call", id=key, tool=name))


START, END = tool("started"), tool("completed")
WAIT = tool("completed", "item_3", "wait")
SEARCH = dict(type="item.completed", item=dict(type="web_search", id="item_2", query="test"))
ANSWER = json.dumps(dict(summary="Example review", decisions=[], sources=["https://www.sec.gov/"]))
AT = "2026-12-22T19:33:00Z"


def stream(*steps):
    events = [dict(type="thread.started"), dict(type="turn.started"), *steps,
              dict(type="item.completed", item=dict(id="item_4", type="agent_message", text=ANSWER)),
              dict(type="turn.completed", usage={"input_tokens":120})]
    return "".join(json.dumps(e)+"\n" for e in events)


class AstraTransport(unittest.TestCase):
    def test_completed_wait_without_a_start_is_not_a_search(self):
        for steps in ((START, SEARCH, END, WAIT), (START, END, SEARCH, WAIT),
                      (START, SEARCH, END, tool("started","item_3","wait"), WAIT)):
            with self.subTest(steps=steps):
                calls, wrappers = [], []
                self.assertEqual(worker.inspect_web(stream(*steps), calls, wrappers)[0], ANSWER)
                self.assertEqual([c["type"] for c in calls], ["web_search"])
                self.assertEqual([w["tool"] for w in wrappers], ["exec", "wait"])
                self.assertEqual(wrappers[-1].get("completion_only", False), len(steps) == 4)

    def test_ambiguous_and_forbidden_events_fail_closed(self):
        for steps in (
            (SEARCH, WAIT), (SEARCH, END), (START, END, WAIT), (START, SEARCH),
            (START, START, SEARCH, END), (START, SEARCH, END, END),
            (START, SEARCH, END, WAIT, WAIT), (START, SEARCH, tool("completed","item_1","wait")),
            (START, SEARCH, END, tool("completed","item_1","wait")),
            (START, SEARCH, END, tool("completed","item_3","shell")),
            (START, SEARCH, END, dict(WAIT, item=dict(WAIT["item"], args="unexpected"))),
            (START, SEARCH, END, WAIT, dict(type="item.completed",item={"type":"command_execution"})),
            (START, SEARCH, END, WAIT, dict(type="item.completed",item={"type":"mcp_tool_call"})),
        ):
            with self.subTest(steps=steps):
                calls, wrappers = [], []
                with self.assertRaises(ValueError):
                    worker.inspect_web(stream(*steps), calls, wrappers)
                self.assertFalse(calls or wrappers)
        with self.assertRaisesRegex(ValueError,"event 3"):
            worker.inspect_web(stream(END, SEARCH), [], [])

    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.job = question("astra", "2026-12-22", {}, book.empty(), book.RULES, None, slot="1430")
        self.key = f.model.digest(self.job)
        self.dest = self.folder/"jobs"/self.key
        self.dest.mkdir(parents=True)
        f.model.publish(self.dest/"request.json", self.job)
        self.enterContext(patch.object(worker, "now", return_value=AT))
        self.cli = self.enterContext(patch.object(worker.subprocess, "run", side_effect=self.fake_cli))
        self.output = stream(START, SEARCH, END, WAIT)
        self.final = ANSWER

    def fake_cli(self, args, **options):
        if args[1:3] == ["login","status"]:
            return subprocess.CompletedProcess(args,0,"Logged in using ChatGPT","")
        self.assertIn("--ephemeral", args)
        self.assertIn("--json", args)
        options["stdout"].write(self.output.encode())
        Path(args[args.index("--output-last-message")+1]).write_text(self.final+"\n")
        return subprocess.CompletedProcess(args,0,None,"")

    def run_once(self):
        worker.run_web(self.folder, self.key, "mock-codex")

    def test_offline_recheck_retains_rejected_answer_without_a_second_call(self):
        with patch.object(worker,"inspect_web",side_effect=ValueError("Unmatched tool event")):
            with self.assertRaisesRegex(ValueError,"Unmatched tool event"):
                self.run_once()
        raw = self.dest/"events.jsonl"
        self.assertEqual(raw.stat().st_mode & 0o777, 0o600)
        self.assertEqual(raw.read_text(), self.output)
        self.assertEqual(f.model.load(self.dest/"capture.json")["last_message"].strip(),ANSWER)
        self.assertTrue((self.dest/"rejected.json").exists())
        before = f.files(self.folder)
        audit, response = worker.read_capture(self.dest, self.job)
        self.assertEqual(audit["searches"], 1)
        self.assertEqual(decode(response["answer"], self.job), json.loads(ANSWER))
        self.assertFalse((self.dest/"response.json").exists())
        self.assertEqual(f.files(self.folder), before)
        with self.assertRaisesRegex(RuntimeError,"Preserve"):
            self.run_once()
        self.assertEqual(self.cli.call_count,2)  # login check plus exactly one simulated job

    def test_invalid_output_is_inspectable_but_never_accepted(self):
        self.output = stream(START, SEARCH, END, WAIT, WAIT)
        with self.assertRaisesRegex(ValueError,"Repeated tool completion"):
            self.run_once()
        self.assertIn("event 7", f.model.load(self.dest/"rejected.json")["reason"])
        with self.assertRaisesRegex(ValueError,"Repeated tool completion"):
            worker.read_capture(self.dest, self.job)
        self.assertFalse((self.dest/"response.json").exists())

    def test_separate_final_message_cannot_bypass_validation(self):
        self.final = "different"
        with self.assertRaisesRegex(ValueError, "final message differs"):
            self.run_once()
        self.assertFalse((self.dest/"response.json").exists())

    def test_receipt_rechecks_the_underlying_events(self):
        self.run_once()
        self.assertEqual(receipt(self.folder, self.job, AT, AT)["answer"],ANSWER)
        (self.dest/"events.jsonl").write_text(stream(SEARCH))
        with self.assertRaisesRegex(ValueError,"Mismatched Arena Astra capture"):
            receipt(self.folder, self.job, AT, AT)
        self.assertEqual(self.cli.call_count,2)


class CaptureRegistration(unittest.TestCase):
    def test_transport_anchors_current_heads_and_checks_each_branch_independently(self):
        import paper_arena as arena
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(arena, "ROOT", root))
        protocol = arena.registration("2026-12-15")
        old = dict(protocol, source={**protocol["source"], **arena.BEFORE_CAPTURE})
        f.model.publish(root/arena.intraday.AMENDMENT, dict(protocol=old))
        origin = "origin"
        day, key = "2026-12-22", "2026-12-22-close"
        rows, heads = {}, {}
        for name in arena.MODELS:
            folder = root/"portfolios"/name/"sessions"/key
            seal = dict(previous=name)
            f.write_once(folder/"seal.json", seal)
            f.model.publish(folder/"start.json", dict(started="2026-12-23T01:30:00Z"))
            heads[name] = f.digest(seal)
            rows[name] = dict(head=heads[name], slots=[key], through=day, as_of=key)
        current = f.digest(dict(previous=origin, heads=heads))
        f.write_once(root/"dashboard.json",dict(head=current))
        with self.assertRaisesRegex(ValueError,"verified portfolio heads"):
            arena.activate_transport(protocol, origin, rows, "stale")
        with patch.object(f,"now",return_value="2026-12-23T02:00:00Z"):
            record = arena.activate_transport(protocol, origin, rows, current)
        self.assertEqual(arena.transport_protocol(protocol, origin, False), (old, record))
        with self.assertRaisesRegex(ValueError,"already registered"):
            arena.transport_protocol(protocol, origin, True)
        modified = dict(protocol, source={**protocol["source"],"arena_astra.py":"changed"})
        with self.assertRaisesRegex(ValueError,"Changed Astra transport"):
            arena.transport_protocol(modified, origin, False)
        (root/"portfolios/astra/sessions"/key/"seal.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "boundary"):
            arena.check_transport_boundary("astra", rows["astra"], record)
        arena.check_transport_boundary("opus", rows["opus"], record)
