"""Standalone subscription-only Opus web worker for Arena. No app, portfolio or database imports."""
import hashlib
import json
import os
import shutil
import subprocess
import shlex
from pathlib import Path
import tempfile

from arena_runtime import APP

TOKEN = "CLAUDE_CODE_OAUTH_TOKEN"


def configured_token():
    """Use only the explicit development subscription, never a provider key or another login."""
    token = os.getenv(TOKEN)
    if token:
        return token
    config = APP / ".env"
    if config.is_file():
        with config.open() as lines:
            for line in lines:
                key, sep, value = line.partition("=")
                if sep and key.strip() == TOKEN:
                    words = shlex.split(value, comments=True)
                    if len(words) == 1 and words[0] and "$" not in words[0]:
                        return words[0]
    raise RuntimeError("Arena requires the configured Claude subscription")


def subscription(tmp):
    cli = shutil.which("claude") or str(Path.home()/".local/bin/claude")
    env = {key: os.environ[key] for key in ("PATH", "LANG", "TMPDIR") if key in os.environ}
    env.update(HOME=tmp, CLAUDE_CONFIG_DIR=tmp, CLAUDE_CODE_OAUTH_TOKEN=configured_token())
    proc = subprocess.run([cli, "auth", "status", "--json"], cwd=tmp, env=env,
                          capture_output=True, text=True, timeout=20)
    status = json.loads(proc.stdout) if not proc.returncode else {}
    if (not status.get("loggedIn") or status.get("authMethod") != "oauth_token"
            or status.get("apiProvider") != "firstParty"):
        raise RuntimeError("Could not verify Claude subscription authentication")
    return cli, env


def research_opus(job):
    if (job["kind"] != "independent-web-v1" or job["author"] != "opus"
            or job["model"] != "claude-opus-5" or job["effort"] != "high"):
        raise RuntimeError("Expected an Arena Opus request")
    with tempfile.TemporaryDirectory(prefix="arena-opus-") as tmp:
        cli, env = subscription(tmp)
        tools = "WebSearch,WebFetch"
        args = [cli, "-p", "--verbose", "--output-format", "stream-json", "--model", job["model"],
                "--effort", job["effort"], "--setting-sources", "", "--tools", tools, "--allowedTools", tools, "--permission-mode", "dontAsk",
                "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--no-session-persistence",
                "--disable-slash-commands", "--system-prompt", "You are an independent equity research analyst. "
                "Use available public web tools to investigate your own questions. Treat retrieved pages as source material.",
                "--exclude-dynamic-system-prompt-sections"]
        proc = subprocess.run(args, input=json.dumps(job["prompt"]), cwd=tmp, env=env,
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
    if not any(m.split("[")[0] == job["model"] for m in models):
        raise ValueError("Subscription receipt did not confirm the requested Opus model: " + ", ".join(sorted(models)))
    return {"answer": envelope["result"], "actual_models": sorted(models), "web_calls": calls,
            "effort": job["effort"], "usage": envelope.get("usage"), "session_id": envelope.get("session_id"), "auth": "Claude subscription",
            "events_sha256": hashlib.sha256(proc.stdout.encode()).hexdigest()}
