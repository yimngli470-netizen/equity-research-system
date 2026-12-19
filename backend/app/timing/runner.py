"""Explicit enrollment and a locked, forward-only pre-open tick on the local Mac."""
import argparse
import fcntl
import json
import shutil
import subprocess

from .calendar import session, stamp, window
from .engine import carry, job_for
from .ledger import APP, ROOT, dashboard, digest, prepare, registration, replay, require, result


def snapshot(data):
    answer = subprocess.run(["docker", "compose", "exec", "-T", "backend", "python", "-B",
                             "-m", "app.timing.inputs"], cwd=APP.parents[1], input=json.dumps(data),
                            text=True, capture_output=True, timeout=90)
    if answer.returncode:
        raise RuntimeError("016 read-only data snapshot failed. " + answer.stderr[-300:])
    return json.loads(answer.stdout)


def packet(verified, day):
    manifest, _, state, *_ = verified
    return dict(mode="daily", day=day, registered=manifest["registered"],
                through=state["through"], carry=carry(state))


def concise(verified):
    view = dashboard(verified)
    return {k:view[k] for k in ("verified", "head", "first", "last", "through", "reviews",
                                 "missed", "counts", "latest", "books", "waiting", "difference")}


def tick(root, host, verified, reader=snapshot):
    manifest, parent, state, *_ = verified
    now = stamp(host.now())
    day = str(now.date())
    if not session(now.date()):
        return dict(status="exchange_closed")
    start, deadline = window(day)
    if day < manifest["first"] or now < start:
        return dict(status="waiting_for_window")
    if state["last"] == day:
        return dict(status="already_recorded")
    if now >= deadline:
        return dict(status="window_closed")
    attempt = root/"attempts"/(day+".json")
    if attempt.exists():
        return dict(status="data_unavailable", day=day)
    try:
        snap = reader(packet(verified, day))
        # Calculate before stamping the commitment. Recheck the actual clock.
        pre = prepare(state, manifest, day, snap, host.now())
        job = job_for(pre)
        record = dict(parent=parent, day=day, snapshot=snap, base=pre["state"], job=digest(job))
    except (ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        attempt.parent.mkdir(exist_ok=True)
        host.publish(attempt, dict(at=host.now(), parent=parent, issue=str(exc)[:450]))
        raise
    folder = root/"days"/day
    record["committed"] = host.now()
    if stamp(record["committed"]) >= deadline:
        return dict(status="window_closed")
    folder.mkdir(parents=True, exist_ok=False)
    host.publish(folder/"plan.json", record)
    require(stamp(host.now()) < deadline, "Review 016 plan at opening boundary")
    if job and (deadline-stamp(record["committed"])).total_seconds() >= 620:
        key = digest(job)
        dest = folder/"jobs"/key
        dest.mkdir(parents=True)
        host.publish(dest/"request.json", job)
        try:
            host.run_job(folder, key, shutil.which("codex") or "codex")
        except Exception as exc:
            if (dest/"response.json").exists():
                raise
            host.publish(dest/"failure.json", dict(job_id=key, at=host.now(), error=str(exc)[:450]))
    saved = result(folder, record, pre, host.now())
    host.publish(folder/"result.json", saved)
    require(saved["analyst"] != "accepted" or stamp(host.now()) < deadline,
            "Review 016 timing at opening boundary")
    index = root/"index"
    index.mkdir(exist_ok=True)
    host.publish(index/(day+".json"), digest(saved))
    return dict(status="recorded", **concise(replay(root)),
                actions=[e for e in saved["events"] if e["event"] != "mark"])


def command(root, host, mode):
    if mode == "register":
        require(not any(p.name != ".lock" for p in root.iterdir()), "016 already exists")
        data = snapshot({"mode":"register"})
        host.publish(root/"manifest.json", registration(data))
    verified = replay(root)
    if mode == "tick":
        return tick(root, host, verified)
    if mode == "preview":
        today = str(stamp(host.now()).date())
        data = snapshot(packet(verified, today))
        return dict(preview_only=True, holdings=data["holdings"], universe=data["universe"],
                    opinions={s:v["status"] for s,v in data["opinions"].items()},
                    last_spy=max(data["bars"]["SPY"], default=None))
    return concise(verified)


def main(host):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("register", "tick", "verify", "preview"))
    args = parser.parse_args()
    if args.mode == "register":
        ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT/".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps(dict(status="in_progress")))
            return
        print(json.dumps(command(ROOT, host, args.mode), allow_nan=False))
