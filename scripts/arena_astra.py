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
    """Validate CLI transport separately from the actual web-only turn.

    Codex exec 0.180 JSONL starts Code Mode exec before its nested tools. A
    raw function call such as wait can first receive its ID on completion.
    See EventProcessorWithJsonOutput::{raw_tool_event,complete_raw_tool}.
    """
    if calls is None:
        raise ValueError("Expected a web-enabled request")
    normal, active, seen, envelopes = [], {}, set(), []
    in_turn = had_exec = False
    for number, line in enumerate(raw.splitlines(), 1):
        e = json.loads(line)
        kind, item = e["type"], e.get("item", {})
        if kind in ("turn.started", "turn.completed"):
            in_turn = kind == "turn.started"
        if item.get("type") != "tool_call":
            normal.append(line)
            continue
        key, tool = item.get("id"), item.get("tool")
        if (not in_turn or set(e) != {"type", "item"} or set(item) != {"type", "id", "tool"}
                or not isinstance(key, str) or not key.strip() or tool not in ("exec", "wait")):
            raise ValueError(f"Unexpected research tool at event {number}")
        where = f"event {number} ({tool} {key[:64]})"
        if kind == "item.started":
            if key in seen:
                raise ValueError(f"Repeated tool start at {where}")
            active[key] = tool
            seen.add(key)
        elif kind == "item.completed":
            if key in active:
                if active.pop(key) != tool:
                    raise ValueError(f"Tool name changed at {where}")
                envelopes.append(dict(id=key, tool=tool))
                had_exec |= tool == "exec"
            elif key in seen:
                raise ValueError(f"Repeated tool completion at {where}")
            elif tool == "wait" and had_exec:
                # An observed exec is required. Never invent a start or count
                # this as a search. All inner events still pass inspect_turn.
                seen.add(key)
                envelopes.append(dict(id=key, tool=tool, completion_only=True))
            else:
                raise ValueError(f"Tool completion without a start at {where}")
        else:
            raise ValueError(f"Unexpected tool lifecycle at {where}")
    if active:
        key = next(iter(active))
        raise ValueError(f"Incomplete tool lifecycle ({active[key]} {key[:64]})")
    searches = []
    result = inspect_turn("\n".join(normal), searches)
    if not searches:
        raise ValueError("No completed web research")
    calls.extend(searches)
    wrappers.extend(envelopes)
    return result


CAPTURE = "arena-astra-jsonl-v2"


def read_capture(dest, job):
    """Offline only. Rebuild the response from retained output without placing orders."""
    key = digest(job)
    start = load(dest/"started.json")
    saved = load(dest/"capture.json")
    data = (dest/"events.jsonl").read_bytes()
    checksum = hashlib.sha256(data).hexdigest()
    if (load(dest/"request.json") != job or start["job_id"] != key or start["auth"] != "ChatGPT"
            or saved["format"] != CAPTURE or saved["job_id"] != key or saved["events_sha256"] != checksum):
        raise ValueError("Mismatched Arena Astra capture")
    if saved["exit_code"] != 0:
        raise ValueError(f"Codex exited {saved['exit_code']}. Output preserved for inspection.")
    calls, wrappers = [], []
    answer, usage = inspect_web(data.decode("utf-8"), calls, wrappers)
    if saved["last_message"] is not None and saved["last_message"].strip() != answer.strip():
        raise ValueError("Astra final message differs from the event stream")
    audit = dict(job_id=key, wrappers=wrappers, events_sha256=checksum, searches=len(calls))
    response = dict(job_id=key, model=job["model"], reasoning=job["effort"], auth=start["auth"],
                    started_at=start["started_at"], received_at=saved["received_at"],
                    accepted_tool_calls=len(calls), usage=usage, web_calls=calls, run_id=job["run_id"],
                    events_sha256=checksum, answer=answer, capture=CAPTURE)
    return audit, response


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
        last = Path(tmp) / "last-message.txt"
        args.extend(["--output-last-message", str(last)])
        started = now()
        publish(dest / "started.json", {"job_id": key, "started_at": started, "auth": "ChatGPT"})
        # Keep the CLI ephemeral. Save its stdout directly in the private
        # job, even on timeout or rejection, before any parser can discard it.
        events = dest / "events.jsonl"
        with os.fdopen(os.open(events, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as output:
            result = subprocess.run([*args, "-"], cwd=tmp, env=env, input=json.dumps(job["prompt"]),
                                    text=True, stdout=output, stderr=subprocess.PIPE, timeout=900)
            os.fsync(output.fileno())
        saved = dict(format=CAPTURE, job_id=key, exit_code=result.returncode, received_at=now(),
                     events_sha256=hashlib.sha256(events.read_bytes()).hexdigest(),
                     last_message=last.read_text() if last.is_file() else None)
        publish(dest/"capture.json", saved)
        try:
            audit, response = read_capture(dest, job)
        except Exception as exc:
            publish(dest/"rejected.json", dict(job_id=key, events_sha256=saved["events_sha256"],
                                                reason=str(exc)[:300], at=now()))
            raise
        publish(dest/"web-events.json", audit)
        publish(dest/"response.json", response)
