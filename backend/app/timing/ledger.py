"""016 receipt verification. Recompute both books without SQL, network or model calls."""
import hashlib
import json
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from .calendar import between, session, shift, stamp, window
from .engine import POLICY, equity, finish, initial, job_for, plan

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent / "config/research/paper/timing-016"


def sources():
    files = [APP/"timing"/name for name in
             ("calendar.py", "inputs.py", "engine.py", "ledger.py", "runner.py")]
    files += [APP/"llm/astra_host.py", APP/"decision/presentation.py"]
    return {p.name:hashlib.sha256(p.read_bytes().rstrip()).hexdigest() for p in files}


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def require(test, message):
    if not test:
        raise ValueError(message)


def load(path):
    wrapper = json.loads(path.read_text())
    require(digest(wrapper["record"]) == wrapper["digest"], f"Damaged 016 receipt {path.name}")
    return wrapper["record"]


def first_session(registered):
    day = stamp(registered).date() + timedelta(days=1)
    while not session(day):
        day += timedelta(days=1)
    return str(day)


def registration(snapshot):
    first = first_session(snapshot["observed"])
    return dict(study="timing-016", registered=snapshot["observed"], first=first,
                through=shift(first, -1), holdings=snapshot["holdings"], universe=snapshot["universe"],
                policy=POLICY, source=sources())


def timing(folder, pre, committed, finished):
    """Classify the sole permitted call from its original receipts. No rerolls."""
    job = job_for(pre)
    deadline = window(pre["state"]["last"])[1]
    if not job or (deadline-stamp(committed)).total_seconds() < 620:
        require(not (folder/"jobs").exists(), "Unexpected 016 analyst")
        return ("not_needed" if not job else "too_late"), None, None
    key = digest(job)
    dest = folder/"jobs"/key
    require(list((folder/"jobs").iterdir()) == [dest] and load(dest/"request.json") == job,
            "016 chart request changed")
    result, failure = dest/"response.json", dest/"failure.json"
    require(result.exists() != failure.exists(), "Unresolved 016 attempt")
    began = dest/"started.json"
    start = load(began) if began.exists() else None
    if start:
        require(start["job_id"] == key and start["auth"] == "ChatGPT"
                and stamp(committed) <= stamp(start["started_at"]) <= stamp(finished),
                "Invalid 016 call start")
    if failure.exists():
        error = load(failure)
        require(error["job_id"] == key, "Failure receipt mismatch")
        return "failed", None, digest([start, error])
    response = load(result)
    require(start and response["started_at"] == start["started_at"] and response["job_id"] == key
            and response["model"] == POLICY["model"] and response["reasoning"] == POLICY["effort"]
            and response["auth"] == "ChatGPT" and response["accepted_tool_calls"] == 0
            and stamp(start["started_at"]) <= stamp(response["received_at"]) <= stamp(finished),
            "Cannot verify isolated chart assessment")
    link = digest([start, response])
    if stamp(finished) >= deadline:
        return "late", None, link
    answer = response["answer"]
    try:
        require(answer is not None, "No decision")
        finish(pre, answer)
    except ValueError:
        return "invalid", None, link
    return "accepted", answer, link


def prepare(state, manifest, day, snap, committed):
    start, deadline = window(day)
    require(day >= manifest["first"] and start <= stamp(snap["observed"]) <= stamp(committed) < deadline,
            "Outside 016 review window")
    require(all(d < day for history in snap["bars"].values() for d in history), "Future bar")
    require(snap["universe"] and set(snap["holdings"]) <= set(snap["universe"]),
            "Holdings outside 016 universe")
    for op in snap["opinions"].values():
        if op["status"] in ("buy", "reduce", "sell"):
            age = (date.fromisoformat(day) - date.fromisoformat(op["as_of"])).days
            require(stamp(manifest["registered"]) < stamp(op["requested"]) <= stamp(op["issued"])
                    <= stamp(snap["observed"])
                    and 0 <= age <= POLICY["validity_days"], "Opinion outside 016 vintage")
    return plan(state, snap, day)


def result(folder, record, pre, finished):
    require(stamp(finished) >= stamp(record["committed"]), "Invalid result clock")
    status, answer, receipt = timing(folder, pre, record["committed"], finished)
    state, events = finish(pre, answer)
    return dict(plan=digest(record), finished=finished, analyst=status, receipt=receipt,
                state=state, events=events)


def replay(root=ROOT):
    manifest = load(root/"manifest.json")
    require(manifest == registration(dict(manifest, observed=manifest["registered"])),
            "016 registration or source drift")
    state = initial(manifest["through"])
    head, history, activity = digest(manifest), [], []
    sample, prior = manifest, manifest["registered"]
    for folder in sorted((root/"days").glob("*")):
        day = folder.name
        record = load(folder/"plan.json")
        sample = record["snapshot"]
        require(record["parent"] == head and record["day"] == day and
                stamp(prior) < stamp(sample["observed"]), "016 chain gap")
        pre = prepare(state, manifest, day, sample, record["committed"])
        require(record["base"] == pre["state"] and record["job"] == digest(job_for(pre)),
                "016 precommit mismatch")
        saved = load(folder/"result.json")
        require(result(folder, record, pre, saved["finished"]) == saved, "016 accounting mismatch")
        head, state, prior = digest(saved), saved["state"], saved["finished"]
        require(load(root/"index"/(day+".json")) == head, "016 session index mismatch")
        history.append(dict(day=day, timing=saved["analyst"], candidates=sorted(pre["candidates"])))
        activity.extend(saved["events"])
    # An independent, write-once index catches an accidentally removed latest day.
    index = sorted((root/"index").glob("*.json"))
    require([p.stem for p in index] == [r["day"] for r in history], "016 session index mismatch")
    return manifest, head, state, history, activity, sample


def dashboard(verified):
    manifest, head, state, history, activity, sample = verified
    books = {}
    for name, book in state["books"].items():
        value = equity(book)
        books[name] = dict(book, equity=value, net=round(value-POLICY["cash"], 2),
                           exposure=1-book["cash"]/value if value else 0)
    reviewed = {r["day"] for r in history}
    missing = [d for d in between(manifest["through"], state["last"]) if d not in reviewed] if history else []
    opinions = sample.get("opinions", {})
    by_status = {s: opinions.get(s, {}).get("status", "awaiting") for s in sample["universe"]}
    return dict(verified=True, head=head, first=manifest["first"], registered=manifest["registered"],
                through=state["through"], last=state["last"], books=books, holdings=sample["holdings"],
                universe=sample["universe"], waiting=state["waiting"], missed=missing, policy=POLICY,
                reviews=len(history), latest=history[-1] if history else None, statuses=by_status,
                counts=dict(Counter(by_status.values())), timing=dict(Counter(r["timing"] for r in history)),
                difference=round(books["B"]["equity"]-books["A"]["equity"], 2),
                spy=round(state["spy"], 2) if state["spy"] else None, curve=[e for e in activity if e["event"] == "mark"],
                events=[e for e in reversed(activity) if e["event"] != "mark"])
