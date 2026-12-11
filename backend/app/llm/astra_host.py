"""macOS worker for filings-only forecasts and separate public-web assessments."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from datetime import datetime, timezone

MODEL = "gpt-6.2-astra"
INDEPENDENT_MODEL = "gpt-6.3-astra"
EFFORT = "high"
DISABLE = ("shell_tool", "unified_exec", "apps", "plugins", "hooks", "memories",
           "multi_agent", "multi_agent_v2", "browser_use", "browser_use_external",
           "browser_use_full_cdp_access", "computer_use", "in_app_browser", "skill_search",
           "view_image", "image_generation", "workspace_dependencies", "goals", "sleep_tool",
           "code_mode", "code_mode_host", "remote_plugin")


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def publish(path, obj):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        try:
            json.dump({"record": obj, "digest": digest(obj)}, f, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
            os.link(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def load(path):
    v = json.loads(path.read_text())
    if digest(v["record"]) != v["digest"]:
        raise ValueError("Damaged subscription analyst receipt")
    return v["record"]


def inspect_turn(raw, web_calls=None):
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
            if turn and web_calls is not None and item["type"] == "web_search":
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


def run_job(root, key, binary):
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise ValueError("Invalid job id")
    dest = root / "jobs" / key
    if any((dest / f).exists() for f in ("response.json", "failure.json")):
        return
    job = load(dest / "request.json")
    model = INDEPENDENT_MODEL if job.get("kind") in ("independent-web-v1", "technical-paper-v1") else MODEL
    if digest(job) != key or (job["model"], job["effort"]) != (model, EFFORT):
        raise ValueError("Analyst request identity mismatch")
    open_research = job.get("kind") == "independent-web-v1"
    if open_research and job.get("author") != "astra":
        raise ValueError("Wrong analyst for this request")
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG", "USER", "LOGNAME") if k in os.environ}
    status = subprocess.run([binary, "login", "status"], env=env, capture_output=True, text=True, timeout=20)
    if status.returncode or "Logged in using ChatGPT" not in (status.stdout + status.stderr):
        raise RuntimeError("The host CLI requires a ChatGPT subscription login")
    if (dest / "started.json").exists():
        raise RuntimeError("An interrupted analyst attempt requires review")
    with tempfile.TemporaryDirectory(prefix="alphabet-astra-") as tmp:
        schema = Path(tmp) / "output-schema.json"
        schema.write_text(json.dumps(job["schema"]))
        args = [binary, "--no-daemon", "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral",
                "--skip-git-repo-check", "--sandbox", "read-only", "--json", "--color", "never", "--output-schema", str(schema),
                "--model", model, "-c", 'forced_login_method="chatgpt"', "-c", 'model_provider="openai"',
                "-c", 'approval_policy="never"', "-c", 'web_search="live"' if open_research else 'web_search="disabled"', "-c", "project_doc_max_bytes=0",
                "-c", 'model_reasoning_effort="' + EFFORT + '"', "-c", "suppress_unstable_features_warning=true",
                "--enable", "skip_host_skill_discovery"]
        if open_research:
            # This CLI exposes live research through the standalone search tool and host.
            args.insert(2, "--search")
            args.extend(["--enable", "standalone_web_search"])
        for flag in DISABLE:
            if not (open_research and flag == "code_mode_host"):
                args.extend(["--disable", flag])
        started = now()
        publish(dest / "started.json", {"job_id": key, "started_at": started, "auth": "ChatGPT"})
        result = subprocess.run([*args, "-"], cwd=tmp, env=env, input=json.dumps(job["prompt"]),
                                text=True, capture_output=True, timeout=900 if open_research else 560)
        if result.returncode:
            raise RuntimeError(f"Codex exited {result.returncode}: " + (result.stderr.strip()[-400:] or "inspect local CLI availability"))
        calls = [] if open_research else None
        answer, usage = inspect_turn(result.stdout, calls)
        publish(dest / "response.json", {"job_id": key, "model": model, "reasoning": EFFORT, "auth": "ChatGPT",
                "started_at": started, "received_at": now(), "accepted_tool_calls": len(calls or []), "usage": usage,
                **({"web_calls": calls, "run_id": job["run_id"]} if open_research else {}),
                "events_sha256": hashlib.sha256(result.stdout.encode()).hexdigest(), "answer": answer if open_research else json.loads(answer)})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("queue", type=Path)
    parser.add_argument("binary")
    args = parser.parse_args()
    root = args.queue
    with (root / "worker.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for signal in sorted((root / "inbox").glob("*.job")):
            key = signal.stem
            if not re.fullmatch("[a-f0-9]{64}", key):
                continue
            dest = root / "jobs" / key
            try:
                run_job(root, key, args.binary)
            except Exception as exc:
                if dest.is_dir() and not (dest / "failure.json").exists():
                    publish(dest / "failure.json", {"job_id": key, "at": now(), "error": str(exc)[:550]})
            finally:
                signal.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
