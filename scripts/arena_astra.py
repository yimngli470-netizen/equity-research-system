"""Arena-only public research transport. The subscription CLI runs in an empty temporary directory."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import arena_research as research
from arena_receipts import EFFORT, INDEPENDENT_MODEL, digest, load, publish
from arena_runtime import now

DISABLE = ("shell_tool", "unified_exec", "apps", "plugins", "hooks", "memories",
           "multi_agent", "multi_agent_v2", "browser_use", "browser_use_external",
           "browser_use_full_cdp_access", "computer_use", "in_app_browser", "skill_search",
           "view_image", "image_generation", "workspace_dependencies", "goals", "sleep_tool",
           "code_mode", "remote_plugin")


def inspect_web(raw, calls, wrappers):
    """Check the completed review and actual capabilities, not CLI progress bookkeeping."""
    started = turn = done = False
    final = usage = None
    evidence, metadata = [], []
    for number, line in enumerate(raw.splitlines(), 1):
        event = json.loads(line)
        kind = event["type"]
        if done:
            raise ValueError("Unexpected activity after completed turn")
        if kind == "thread.started" and not started:
            started = True
        elif kind == "turn.started" and started and not turn:
            turn = True
        elif kind in ("item.started", "item.updated", "item.completed"):
            item = event["item"]
            name = item["type"]
            completed = kind == "item.completed"
            if (not turn and completed and name == "error" and item.get("message", "").startswith(
                    "Code Mode is unavailable because code-mode host is disabled.")):
                continue
            if not turn:
                raise ValueError("Research outside turn")
            if name == "tool_call" and item.get("tool") in ("exec", "wait", "tool_search"):
                # These wrap other operations. Only typed source calls count.
                if completed:
                    metadata.append(dict(tool=item["tool"], id=item.get("id")))
            elif name == "web_search":
                if completed and item.get("status") != "failed" and not item.get("error"):
                    evidence.append({k:v for k,v in item.items() if k in {"query", "action", "type"}})
            elif name == "mcp_tool_call" and item.get("server") == "arena" and item.get("tool") in research.TOOLS:
                if completed and item.get("status") == "completed" and not item.get("error"):
                    evidence.append(dict(type=name, server="arena", tool=item["tool"]))
            elif name == "agent_message":
                if completed:
                    final = item["text"]
            elif name != "reasoning":
                raise ValueError(f"Unexpected research tool or item at event {number}: {item.get('tool', name)}")
        elif kind == "turn.completed" and turn and final:
            done = True
            usage = event.get("usage")
        else:
            raise ValueError(f"Rejected subscription event: {kind}")
    if not done:
        raise ValueError("Incomplete subscription turn")
    if not research.verified(evidence, astra=True):
        raise ValueError("No completed public research")
    calls.extend(evidence)
    wrappers.extend(metadata)
    return final, usage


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
        args.extend(research.codex_args())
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
