"""Arena-only web transport. The subscription CLI runs in an empty temporary directory."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from arena_receipts import EFFORT, INDEPENDENT_MODEL, digest, load, publish
from arena_runtime import now

DISABLE = ("shell_tool", "unified_exec", "apps", "plugins", "hooks", "memories",
           "multi_agent", "multi_agent_v2", "browser_use", "browser_use_external",
           "browser_use_full_cdp_access", "computer_use", "in_app_browser", "skill_search",
           "view_image", "image_generation", "workspace_dependencies", "goals", "sleep_tool",
           "code_mode", "remote_plugin")


def inspect_turn(raw, web_calls):
    started = turn = done = False
    final = None
    usage = None
    for line in raw.splitlines():
        e = json.loads(line)
        t = e.get("type")
        if done:
            raise ValueError("Unexpected activity after completed turn")
        if t == "thread.started" and not started:
            started = True
        elif t == "turn.started" and started and not turn:
            turn = True
        elif t in {"item.started", "item.updated", "item.completed"}:
            item = e["item"]
            if (not turn and t == "item.completed" and item["type"] == "error"
                    and item.get("message", "").startswith("Code Mode is unavailable because code-mode host is disabled.")):
                continue
            if turn and item["type"] == "web_search":
                if t == "item.completed":
                    web_calls.append({k: v for k, v in item.items() if k in {"query", "action", "type"}})
                continue
            if not turn or item["type"] not in {"agent_message", "reasoning"}:
                raise ValueError(f"Rejected non-analyst event: {item['type']}")
            if t == "item.completed" and item["type"] == "agent_message":
                final = item["text"]
        elif t == "turn.completed" and turn and final:
            usage = e.get("usage")
            done = True
        else:
            raise ValueError(f"Rejected subscription event: {t}")
    if not done:
        raise ValueError("Incomplete subscription turn")
    return final, usage


def inspect_web(raw, calls, wrappers):
    if calls is None:
        raise ValueError("Expected a web-enabled request")
    # Recent builds wrap JS-hosted web searches in tool_call start/end events.
    # These are separate from command_execution, MCP and other child events.
    # Keep the host policy and delegate every inner event to its normal validator.
    normal, active, seen = [], {}, set()
    in_turn = False
    for line in raw.splitlines():
        e = json.loads(line)
        kind, item = e["type"], e.get("item", {})
        if kind == "turn.started":
            in_turn = True
        if kind == "turn.completed":
            in_turn = False
        if item.get("type") != "tool_call":
            normal.append(line)
            continue
        key, tool = item.get("id"), item.get("tool")
        if (not in_turn or not key or set(item) != {"type", "id", "tool"}
                or tool not in {"exec", "wait"}):
            raise ValueError("Unexpected research tool")
        if kind == "item.started" and key not in seen:
            active[key] = tool
            seen.add(key)
        elif kind == "item.completed" and active.pop(key, None) == tool:
            wrappers.append(dict(id=key, tool=tool))
        else:
            raise ValueError("Unmatched tool event")
    if active:
        raise ValueError("Incomplete tool lifecycle")
    result = inspect_turn("\n".join(normal), calls)
    if not calls:
        raise ValueError("No completed web research")
    return result


def run_web(root, key, binary):
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise ValueError("Invalid job id")
    dest = root / "jobs" / key
    if any((dest / f).exists() for f in ("started.json", "response.json", "failure.json")):
        raise RuntimeError("Preserve the existing analyst attempt")
    job = load(dest / "request.json")
    if (digest(job) != key or job.get("kind") != "independent-web-v1" or job.get("author") != "astra"
            or (job["model"], job["effort"]) != (INDEPENDENT_MODEL, EFFORT)):
        raise ValueError("Unexpected Arena request")
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG", "USER", "LOGNAME") if k in os.environ}
    status = subprocess.run([binary, "login", "status"], env=env, capture_output=True, text=True, timeout=20)
    if status.returncode or "Logged in using ChatGPT" not in (status.stdout + status.stderr):
        raise RuntimeError("The host CLI requires a ChatGPT subscription login")

    with tempfile.TemporaryDirectory(prefix="arena-astra-") as tmp:
        schema = Path(tmp) / "output-schema.json"
        schema.write_text(json.dumps(job["schema"]))
        args = [binary, "--no-daemon", "--search", "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral",
                "--skip-git-repo-check", "--sandbox", "read-only", "--json", "--color", "never",
                "--output-schema", str(schema), "--model", INDEPENDENT_MODEL,
                "-c", 'forced_login_method="chatgpt"', "-c", 'model_provider="openai"',
                "-c", 'approval_policy="never"', "-c", 'web_search="live"', "-c", "project_doc_max_bytes=0",
                "-c", 'model_reasoning_effort="' + EFFORT + '"', "-c", "suppress_unstable_features_warning=true",
                "--enable", "skip_host_skill_discovery", "--enable", "standalone_web_search"]
        for flag in DISABLE:
            args.extend(["--disable", flag])
        started = now()
        publish(dest / "started.json", {"job_id": key, "started_at": started, "auth": "ChatGPT"})
        result = subprocess.run([*args, "-"], cwd=tmp, env=env, input=json.dumps(job["prompt"]),
                                text=True, capture_output=True, timeout=900)
        if result.returncode:
            raise RuntimeError(f"Codex exited {result.returncode}: " + (result.stderr.strip()[-400:] or "inspect local CLI availability"))

        calls, wrappers = [], []
        answer, usage = inspect_web(result.stdout, calls, wrappers)
        events = hashlib.sha256(result.stdout.encode()).hexdigest()
        publish(dest / "web-events.json", dict(job_id=key, wrappers=wrappers, events_sha256=events, searches=len(calls)))
        publish(dest / "response.json", dict(job_id=key, model=INDEPENDENT_MODEL, reasoning=EFFORT, auth="ChatGPT",
                started_at=started, received_at=now(), accepted_tool_calls=len(calls), usage=usage,
                web_calls=calls, run_id=job["run_id"], events_sha256=events, answer=answer))
