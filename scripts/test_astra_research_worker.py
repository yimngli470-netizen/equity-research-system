"""Offline regression tests for the installed subscription worker."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/app/llm"))
import astra_host as host
import astra_research_worker as worker


def item(kind, name, key, **fields):
    return {"type": "item." + kind, "item": dict(type=name, id=key, **fields)}


def turn(*events):
    return "\n".join(map(json.dumps, (
        {"type": "thread.started"}, {"type": "turn.started"}, *events,
        item("completed", "agent_message", "last", text='{"ok":true}'),
        {"type": "turn.completed", "usage": {"input_tokens": 42}})))


OPEN = item("started", "tool_call", "job", tool="exec")
CLOSE = item("completed", "tool_call", "job", tool="exec")
START = item("started", "web_search", "search", query="example")
END = item("completed", "web_search", "search", query="example", results=["private"])
WAIT = item("started", "tool_call", "waiter", tool="wait")
DONE = item("completed", "tool_call", "waiter", tool="wait")


class SubscriptionWorker(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def test_standalone_install_without_project_modules(self):
        # Mirror the files available to the macOS LaunchAgent in a clean directory.
        for module in (host, worker):
            shutil.copyfile(module.__file__, self.root / Path(module.__file__).name)
        result = subprocess.run([sys.executable, "-B", str(self.root / "astra_research_worker.py"), "--help"],
                                cwd=self.root, env={}, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("queue", result.stdout)

    def test_current_client_counts_only_completed_searches(self):
        for index, events in enumerate(((OPEN, START, END, CLOSE),
                                        (OPEN, START, CLOSE, WAIT, END, DONE))):
            path = self.root / str(index)
            path.mkdir()
            raw = turn(*events)
            calls = []
            with self.assertRaisesRegex(ValueError, "tool_call"):
                host.inspect_turn(raw, [])
            answer, usage = worker.inspect_research(raw, calls, path, "example")
            self.assertEqual((answer, usage["input_tokens"]), ('{"ok":true}', 42))
            self.assertEqual(calls, [{"type": "web_search", "query": "example"}])
            audit = host.load(path / "web-events.json")
            self.assertEqual(audit["events_sha256"], hashlib.sha256(raw.encode()).hexdigest())
            self.assertEqual((audit["searches"], len(audit["wrappers"])), (1, index + 1))
            self.assertNotIn("private", json.dumps(audit))

    def test_search_mismatch_has_content_free_position_and_counts(self):
        other = item("started", "tool_call", "another", tool="exec")
        done = item("completed", "tool_call", "another", tool="exec")
        with self.assertRaisesRegex(ValueError, "not associated"):
            worker.inspect_research(turn(OPEN, START, END, CLOSE, other, done),
                                    [], self.root, "offline")
        record = host.load(self.root / "web-events.json")
        self.assertEqual(record["status"], "rejected")
        self.assertEqual(record["completed_search_events"], 1)
        self.assertEqual(record["preceding_searches"], 1)
        self.assertEqual(record["unassociated_wrapper_number"], 2)
        self.assertNotIn("private", json.dumps(record))
        self.assertNotIn("example", json.dumps(record))

    def test_original_streams(self):
        calls = []
        for events in ((), (END,)):
            raw = turn(*events)
            self.assertEqual(host.inspect_turn(raw, []),
                             worker.inspect_research(raw, calls, self.root, "old"))
        self.assertEqual(len(calls), 1)
        self.assertFalse((self.root / "web-events.json").exists())

    def test_strict_modes_still_reject_any_tool(self):
        for events in ((END,), (OPEN, START, END, CLOSE), (OPEN, CLOSE)):
            with self.assertRaises(ValueError):
                worker.inspect_research(turn(*events), None, self.root, "offline")
        self.assertFalse((self.root / "web-events.json").exists())

    def test_unknown_or_incomplete_activity_never_counts(self):
        invalid = [
            (OPEN, CLOSE), (OPEN, START, CLOSE), (OPEN, START, END), (CLOSE, END),
            (OPEN, START, END, DONE), (OPEN, START, END, CLOSE, OPEN, CLOSE),
            (dict(OPEN, arguments="hidden"), START, END, CLOSE),
            (item("started", "tool_call", "job", tool="exec", input="hidden"), START, END, CLOSE),
            (item("started", "tool_call", "job", tool="shell"), START, END, CLOSE),
            (OPEN, START, END, item("completed", "tool_call", "job", tool="wait")),
            (OPEN, START, END, item("completed", "command_execution", "bad"), CLOSE),
            (OPEN, START, item("completed", "mcp_tool_call", "bad"), END, CLOSE),
            (OPEN, START, END, CLOSE, item("completed", "file_change", "bad")),
            (OPEN, START, END, item("started", "web_search", "unfinished"), CLOSE),
            (OPEN, CLOSE, END),
            (OPEN, START, item("updated", "tool_call", "job", tool="exec"), END, CLOSE),
            (OPEN, START, OPEN, END, CLOSE),
            (OPEN, START, END, CLOSE, OPEN, item("completed", "web_search", "second"), CLOSE),
            (item("started", "tool_call", "", tool="exec"), START, END,
             item("completed", "tool_call", "", tool="exec")),
        ]
        for index, events in enumerate(invalid):
            with self.subTest(index=index):
                path = self.root / str(index)
                path.mkdir()
                calls = []
                with self.assertRaises(ValueError):
                    worker.inspect_research(turn(*events), calls, path, "example")
                self.assertEqual(calls, [])
                self.assertEqual(host.load(path / "web-events.json")["status"], "rejected")

    def test_queue_preserves_original_receipts_and_job_identity(self):
        job = dict(kind="independent-web-v1", run_id="fixture", author="astra",
                   model=host.INDEPENDENT_MODEL, effort=host.EFFORT, schema={}, prompt={})
        key = host.digest(job)
        path = self.root / "jobs" / key
        path.mkdir(parents=True)
        host.publish(path / "request.json", job)
        raw = turn(OPEN, START, END, CLOSE)
        def fake_cli(args, **kwargs):
            if args[1:] == ["login", "status"]:
                return subprocess.CompletedProcess(args, 0, "Logged in using ChatGPT", "")
            self.assertIn("--search", args)
            self.assertIn("read-only", args)
            return subprocess.CompletedProcess(args, 0, raw, "")
        with patch("subprocess.run", side_effect=fake_cli) as fake:
            worker.run_job(self.root, key, "cli")
            worker.run_job(self.root, key, "cli")
            self.assertEqual(fake.call_count, 2)
        receipt = host.load(path / "response.json")
        self.assertEqual((receipt["job_id"], receipt["run_id"], receipt["accepted_tool_calls"]),
                         (key, "fixture", 1))
        self.assertEqual(receipt["events_sha256"], host.load(path / "web-events.json")["events_sha256"])
        for marker in ("failure.json", "started.json"):
            job["run_id"] = marker
            key = host.digest(job)
            path = self.root / "jobs" / key
            path.mkdir()
            host.publish(path / "request.json", job)
            host.publish(path / marker, {"job_id": key})
            with patch("subprocess.run", side_effect=fake_cli) as fake:
                if marker == "failure.json":
                    worker.run_job(self.root, key, "cli")
                    fake.assert_not_called()
                else:
                    with self.assertRaisesRegex(RuntimeError, "interrupted"):
                        worker.run_job(self.root, key, "cli")
                    self.assertEqual(fake.call_count, 1)  # Login status only.
            self.assertFalse((path / "response.json").exists())
            self.assertEqual(host.load(path / marker), {"job_id": key})


if __name__ == "__main__":
    unittest.main()
