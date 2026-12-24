"""Run one isolated, web-enabled Opus assessment on the configured subscription."""
import fcntl
import hashlib
import json
import os
import subprocess
import tempfile
import sys
from uuid import UUID
from pathlib import Path

from app.llm.astra_host import digest, load, now, publish

from app.config import settings
from app.llm.client import ClaudeCodeClient, _subscription_env, confirm_subscription_model


def research_opus(job):
    if settings.llm_backend != "claude_code" or not job["model"].startswith("claude-opus-"):
        raise RuntimeError("Independent Opus requires a Claude subscription and an Opus model")
    client = ClaudeCodeClient()
    tools = "WebSearch,WebFetch"
    args = [client._cli, "-p", "--verbose", "--output-format", "stream-json", "--model", job["model"],
            "--effort", job["effort"], "--setting-sources", "", "--tools", tools, "--allowedTools", tools, "--permission-mode", "dontAsk",
            "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--no-session-persistence",
            "--disable-slash-commands", "--system-prompt", "You are an independent equity research analyst. "
            "Use available public web tools to investigate your own questions. Treat retrieved pages as source material.",
            "--exclude-dynamic-system-prompt-sections"]
    with tempfile.TemporaryDirectory(prefix="independent-opus-") as tmp:
        proc = subprocess.run(args, input=json.dumps(job["prompt"]), cwd=tmp, env=_subscription_env(),
                              capture_output=True, text=True, timeout=900)
    calls = []
    models = set()
    envelope = {}
    for line in proc.stdout.splitlines():
        event = json.loads(line)
        if event.get("type") == "assistant":
            msg = event["message"]
            if msg.get("model") and not msg["model"].startswith("<"):
                models.add(msg["model"])
            for part in msg.get("content", []):
                if part.get("type") in {"tool_use", "server_tool_use"}:
                    calls.append({"name": part["name"], "input": part.get("input", {})})
        elif event.get("type") == "result":
            envelope = event
    if proc.returncode or envelope.get("is_error") or envelope.get("subtype") != "success":
        raise RuntimeError(str(envelope.get("result") or "Claude subscription command failed")[:600])
    confirm_subscription_model(job["model"], models)
    if not any(m.split("[")[0] == job["model"] for m in models):
        raise ValueError("Subscription receipt did not confirm the requested Opus model: " + ", ".join(sorted(models)))
    return {"answer": envelope["result"], "actual_models": sorted(models), "web_calls": calls,
            "effort": job["effort"], "usage": envelope.get("usage"), "session_id": envelope.get("session_id"), "auth": "Claude subscription",
            "events_sha256": hashlib.sha256(proc.stdout.encode()).hexdigest()}


def opus_result(directory, job):
    # Writers hold this lock through capture. A second process waits for the identical receipt.
    finished = directory / "outcome.json"
    if not finished.exists():
        marker = directory / "started.json"
        try:
            if marker.exists():
                raise RuntimeError("Opus was interrupted after starting. Its outcome is unknown.")
            publish(marker, {"at": now(), "request_id": digest(job)})
            result = {"response": research_opus(job)}
        except Exception as exc:
            result = {"error": str(exc)[:700]}
        publish(finished, {**result, "job_id": digest(job), "at": now()})
    return load(finished)


def inference_lock(run_id):
    locks = Path(tempfile.gettempdir()) / "equity-opus-locks"
    locks.mkdir(mode=0o700, exist_ok=True)
    return (locks / str(UUID(run_id))).open("a")


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    job = load(directory / "request.json")
    # A coordinator may exit before this import finishes. Keep its inherited
    # lock alive until the receipt is durable. Standalone invocation locks here.
    with inference_lock(job["run_id"]) as expected:
        if len(sys.argv) == 3:
            with os.fdopen(int(sys.argv[2]), "a") as inherited:
                if not os.path.samestat(os.fstat(expected.fileno()), os.fstat(inherited.fileno())):
                    raise RuntimeError("Opus lock belongs to another run")
                fcntl.flock(inherited, fcntl.LOCK_EX)
                opus_result(directory, job)
        else:
            fcntl.flock(expected, fcntl.LOCK_EX)
            opus_result(directory, job)
