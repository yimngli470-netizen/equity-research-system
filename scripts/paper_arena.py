"""Paper Arena 013. One after-close review per manager, prospective simulation only."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import fcntl
import json
import os
from pathlib import Path
import tempfile

import arena_average as average
import arena_book as book
import arena_market as market
from arena_market import f, require, PASSIVE
from arena_managers import MODELS, decode, offer, question, receipt

ROOT = f.ROOT / "arena-013"
stamp = f.eng.stamp


def bounds(session):
    times = f.cal.session_times(session)
    day = f.eng.next_session(session)
    return stamp(times["decision_time_utc"]), stamp(f.cal.session_times(day)["market_open_utc"])


def review_session(now):
    local = stamp(now).astimezone(f.NY)
    # The evening window extends until 05:00 Eastern if a host wakes late.
    session = (local - timedelta(hours=5)).date()
    day = session.isoformat()
    if f.sessions(day, (session+timedelta(days=1)).isoformat()) and bounds(day)[0] <= stamp(now) < bounds(day)[1]:
        return day
    return None


def registration(first):
    api = f.APP/"backend/app"
    paths = [Path(__file__), Path(f.__file__), Path(f.eng.__file__), Path(f.cal.__file__),
             Path(f.model.__file__), api/"assessments/opus.py", api/"llm/client.py"]
    paths.extend(Path(__file__).with_name(name+".py") for name in
                 ("arena_managers", "arena_market", "arena_book", "arena_astra", "arena_average"))
    return dict(study="arena-013", first=first, models=MODELS, rules=book.RULES, passive=PASSIVE,
                source={p.name: f.checksum(p) for p in paths},
                universe="Open US exchange-listed equities", horizon="3–5 years",
                outcome="Change in marked equity after costs versus SPY and QQQ from the same start")


def mark(path, states, session, record):
    first = states["astra"]["last_session"] or session
    days = f.sessions(first, f.eng.next_session(session))
    symbols = set(PASSIVE.values())
    for state in states.values():
        symbols.update(state["positions"])
        symbols.update(o["symbol"] for o in state["pending"])
    quotes = market.prices(path/"prices", symbols, days, record)
    books = {k: book.advance(s, quotes, days) for k, s in states.items()}
    return books, {s: quotes[s][session]["close"] for s in PASSIVE.values()}


def prepare(session, at, head, states, memory, benchmarks, directory):
    earliest, deadline = bounds(session)
    require(earliest <= stamp(at) < deadline and review_session(at) == session, "Invalid review time")
    day = f.eng.next_session(session)
    public = dict(session=session, as_of=at, reference_closes=benchmarks)
    jobs = {k: question(k, day, public, states[k], book.RULES, memory.get(k)) for k in MODELS}
    for key, s in PASSIVE.items():
        book.benchmark(states[key], s, benchmarks[s], at)
    start = dict(day=day, session=session, at=at, previous=head, directory=f.digest(directory),
                 jobs={k: f.model.digest(v) for k,v in jobs.items()},
                 passive={k: states[k]["pending"] for k in PASSIVE})
    return start, jobs


def assessment(path, job, start, at):
    response = receipt(path, job, start["at"], at)
    return decode(response["answer"], job), len(response["web_calls"]), response.get("usage")


def plan(folder, start, job, state, listed, at, record):
    if "original_at" in start and job["author"] == "opus":
        original = ROOT/"days"/start["day"]/"opus"
        report, count, usage = assessment(original, job, {"at": start["original_at"]}, start["at"])
    else:
        report, count, usage = assessment(folder, job, start, at)
    session = start["session"]
    held = state["positions"]
    fresh = {d["symbol"] for d in report["decisions"] if d["symbol"] not in held and d["symbol"] in listed}
    evidence = market.prices(folder / "candidates", fresh, [session], record, optional=True)
    marks = {s: data[session]["close"] for s, data in evidence.items() if data}
    marks.update({s: p["last_close"] for s,p in held.items()})
    if record:
        at = f.now()
    for symbol in fresh:
        observed = f.read(folder/"candidates"/(symbol + ".json"))["at"]
        require(stamp(start["at"]) <= stamp(observed) <= stamp(at), "Candidate quote outside window")
    checks = book.propose(state, report, marks, at)
    return dict(status="accepted", at=at, report=report, searches=count, usage=usage, checks=checks,
                orders=state["pending"])


def attempt(path, start, job, state, listed):
    name = job["author"]
    folder = path / name
    deadline = bounds(start["session"])[1]
    if deadline - stamp(f.now()) < timedelta(seconds=1300):
        return dict(status="insufficient_time", at=start["at"])
    try:
        offer(folder, job)
        result = plan(folder, start, job, state, listed, f.now(), True)
        require(stamp(f.now()) < deadline - timedelta(seconds=5), "Late submission")
    except Exception as exc:
        f.write_once(path / (name + "-failure.json"), dict(at=f.now(), error=str(exc)[:500]))
        return dict(status="failed", at=start["at"])
    f.model.publish(path / (name + "-accepted.json"), dict(at=result["at"], orders=result["orders"]))
    require(stamp(f.now()) < deadline, "Commit crossed market open. Preserve for review.")
    return dict(status="accepted", at=result["at"])


def resolve(path, start, states, jobs, listed, outcomes, memory):
    require(set(outcomes) == set(MODELS), "Missing outcome")
    records = {}
    for name, job in jobs.items():
        status, at = outcomes[name]["status"], outcomes[name]["at"]
        accepted = path / (name + "-accepted.json")
        failed = path / (name + "-failure.json")
        require(stamp(start["at"]) <= stamp(at) < bounds(start["session"])[1], "Invalid decision time")
        if status == "accepted":
            require(not failed.exists(), "Conflicting receipts")
            r = plan(path/name, start, job, states[name], listed, at, False)
            require(f.model.load(accepted) == dict(at=at, orders=r["orders"]), "Changed intent")
            memory[name] = dict(session=start["session"], **r["report"], checks=r["checks"])
            records[name] = r
        else:
            require(status in ("failed", "insufficient_time") and not accepted.exists()
                    and (status == "failed") == failed.exists() and at == start["at"], "Invalid fallback")
            records[name] = dict(status=status, at=at, report=None, searches=0, usage=None, checks=[], orders=[])
    return dict(day=start["day"], session=start["session"], eligible=len(listed), accounts=states, managers=records)


def tick(reg, head, states, memory, last):
    session = review_session(f.now())
    if not session or session < reg["first"]:
        return "outside_window"
    if last and session <= last:
        return "already_recorded"
    day = f.eng.next_session(session)
    path = ROOT / "attempts" / day
    path.mkdir(parents=True, exist_ok=False)
    try:
        directory = market.fetch(market.DIRECTORY)
        f.write_once(path/"listings.json", directory)
        marked, benchmarks = mark(path, states, session, True)
        at = f.now()
        listed = market.listings(directory, session, at)
        start, jobs = prepare(session, at, head, marked, memory, benchmarks, directory)
    except Exception as exc:
        # A data gap before research produces no decision. Retain the evidence separately.
        f.write_once(path/"gap.json", dict(at=f.now(), error=str(exc)[:350]))
        dest = ROOT/"gaps"/(day + "-" + f.digest(f.files(path))[:12])
        dest.parent.mkdir(exist_ok=True)
        path.rename(dest)
        raise
    f.model.publish(path/"start.json", start)
    require(stamp(f.now()) < bounds(session)[1], "Late opening instruction")
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {k: pool.submit(attempt, path, start, job, dict(marked[k], pending=[]), listed)
                   for k, job in jobs.items()}
        outcomes = {k: v.result() for k, v in futures.items()}
    f.write_once(path/"outcomes.json", outcomes)
    result = resolve(path, start, marked, jobs, listed, outcomes, memory)
    f.write_once(path/"result.json", result)
    f.write_once(path/"seal.json", dict(previous=head, hashes=f.files(path)))
    dest = ROOT/"days"/day
    dest.parent.mkdir(exist_ok=True)
    path.rename(dest)
    return "recorded"


# The launch reader predated the CLI web envelopes and had a text/citation ceiling
# absent from the actual mandate. Only that precise protocol can be continued.
LAUNCH = {"arena_managers.py": "506b0e8ec0842d63d3567e088a0ba3d3487e3821247842774fb21b2865c4c908",
          "paper_arena.py": "90e0872058af1cd33269b58cc9f1d690c0e234d5bcd2c401703d517063324aa9"}


def launch_protocol(current):
    hashes = dict(current["source"])
    del hashes["arena_astra.py"]
    return dict(current, source={**hashes, **LAUNCH})


def launch_amendment(original, start, head, states, jobs, listed, memory, current, command):
    """An append-only, pre-open technical correction. The original sealed day is never edited."""
    dest = ROOT / "launch-receipt"
    record = command in ("repair-opus", "repair-both")
    require(f.read(original/"opus-failure.json")["error"] == "Missing or excessive citations"
            and f.read(original/"astra-failure.json")["error"] == "Rejected non-analyst event: tool_call"
            and not any((original/"astra").glob("jobs/*/response.json"))
            and all(not states[k]["pending"] for k in MODELS), "Not the launch transport failure")
    if record:
        require(not dest.exists() and len(list((ROOT/"days").iterdir())) == 1,
                "The launch correction can be issued only once")
        at, retry = f.now(), command == "repair-both"
    else:
        seal = f.read(dest/"seal.json")
        require(seal == dict(previous=head, hashes=f.files(dest)), "Changed launch correction")
        saved = f.model.load(dest/"start.json")
        at, retry = saved["at"], saved["astra_recovery"]
    deadline = bounds(start["session"])[1]
    require(stamp(start["at"]) <= stamp(at) < deadline and type(retry) is bool, "Invalid correction time")
    revised = dict(jobs, astra=dict(jobs["astra"], attempt=2))
    note = dict(session=start["session"], day=start["day"], at=at, previous=head,
                original_at=start["at"], protocol=current, astra_recovery=retry,
                jobs={k:f.model.digest(j) for k,j in revised.items() if retry or k != "astra"})
    if record:
        require(deadline-stamp(at) >= timedelta(seconds=1300), "Insufficient pre-open time")
        path = ROOT/"attempts"/"launch-receipt"
        path.mkdir(parents=True, exist_ok=False)
        f.model.publish(path/"start.json", note)
        # Parse the exact first response. There is no code path to commission a second Opus opinion.
        opus = plan(path/"opus", note, jobs["opus"], dict(states["opus"],pending=[]), listed, f.now(), True)
        f.model.publish(path/"opus-accepted.json", dict(at=opus["at"], orders=opus["orders"]))
        require(stamp(f.now()) < deadline, "Late launch correction")
        results = {"opus":dict(status="accepted", at=opus["at"])}
        if retry:
            results["astra"] = attempt(path, note, revised["astra"], dict(states["astra"],pending=[]), listed)
        else:
            f.write_once(path/"astra-failure.json", f.read(original/"astra-failure.json"))
            results["astra"] = dict(status="failed", at=at)
        f.write_once(path/"outcomes.json", results)
    else:
        path = dest
        require(note == saved, "Changed source or correction request")
    outcomes = f.read(path/"outcomes.json")
    require(outcomes["opus"]["status"] == "accepted" and (retry or outcomes["astra"]["status"] == "failed"),
            "Wrong opening correction")
    expected = resolve(path, note, states, revised, listed, outcomes, memory)
    expected["launch_correction"] = dict(at=at, astra_recovery=retry)
    if record:
        f.write_once(path/"result.json", expected)
        seal = dict(previous=head, hashes=f.files(path))
        f.write_once(path/"seal.json", seal)
        path.rename(dest)
    else:
        require(f.read(path/"result.json") == expected, "Corrected launch replay mismatch")
    return f.digest(seal), expected["accounts"]



def replay(reg, command="verify", expected_head=None):
    current = registration(reg["first"])
    prior = average.prior_protocol(current)
    upgraded = reg == launch_protocol(prior)
    base = prior if upgraded else current
    legacy = reg != base
    repairing = command in ("repair-opus", "repair-both")
    issuing = command == "assume-dec17"
    require(reg == (launch_protocol(base) if legacy else base)
            and (legacy or not repairing) and (upgraded or not issuing), "Changed Arena protocol")
    require(not upgraded or issuing or (ROOT/average.FOLDER).exists(), "Missing average correction")
    require(upgraded or not (ROOT/average.FOLDER).exists(), "Unexpected average correction")
    require(not legacy or repairing or (ROOT/"launch-receipt").exists(), "Missing launch correction")
    require(not any((ROOT/"attempts").glob("*")), "Unsealed Arena attempt. Preserve for inspection.")
    head = f.digest(reg)
    states = {k: book.empty() for k in (*MODELS, *PASSIVE)}
    memory, days = {}, []
    last_review = None
    for path in sorted((ROOT/"days").glob("*")):
        seal = f.read(path / "seal.json")
        require(seal == dict(previous=head, hashes=f.files(path)), "Changed Arena seal " + path.name)
        start = f.model.load(path/"start.json")
        session = start["session"]
        require(session >= reg["first"] and f.eng.next_session(session) == path.name
                and (not last_review or session > last_review), "Review sequence mismatch")
        last_review = session
        marked, benchmarks = mark(path, states, session, False)
        directory = f.read(path/"listings.json")
        listed = market.listings(directory, session, start["at"])
        inputs, jobs = prepare(session, start["at"], head, marked, memory, benchmarks, directory)
        require(start == inputs, "Changed decision inputs")
        expected = resolve(path, inputs, marked, jobs, listed, f.read(path/"outcomes.json"), memory)
        require(expected == f.read(path/"result.json"), "Research or portfolio replay mismatch")
        head, states = f.digest(seal), expected["accounts"]
        if legacy and not days:
            head, states = launch_amendment(path, start, head, states, jobs, listed, memory, base, command)
        if upgraded and path.name == average.DAY:
            if issuing:
                require(expected_head == head == f.read(ROOT/"dashboard.json")["head"],
                        "Expected the last verified pre-correction head")
            head, states = average.continuation(ROOT, head, current, states, memory, start,
                                                jobs["astra"], listed, issue=issuing)
        days.append(path.name)
    require(not legacy or days, "Missing initial failed receipt")
    require(not upgraded or average.DAY in days, "No original average correction review")
    return head, states, memory, days


def run(command, expected_head=None):
    manifest = ROOT / "manifest.json"
    session = review_session(f.now())
    if command == "preview":
        return dict(status="preview", registered=manifest.exists(), models=MODELS,
                    eligible_close=session, rules=book.RULES, benchmarks=PASSIVE)
    if command == "register":
        require(not manifest.exists() and not (ROOT/"days").exists()
                and not (ROOT/"attempts").exists(), "Existing registration or receipts")
        local = stamp(f.now()).astimezone(f.NY).date()
        first = session or f.eng.next_session((local-timedelta(days=1)).isoformat())
        f.write_once(manifest, registration(first))
    reg = f.read(manifest)
    if command in ("repair-opus", "repair-both", "assume-dec17"):
        replay(reg, command, expected_head)
    head, states, memory, days = replay(reg)
    status = "registered" if command == "register" else "verified"
    if command == "tick":
        # An accounting correction can mark a close before its scheduled review.
        last_review = f.read(ROOT/"days"/days[-1]/"result.json")["session"] if days else None
        status = tick(reg, head, states, memory, last_review)
        if status == "recorded":
            head, states, _, days = replay(reg)
    last = days[-1] if days else None
    source = ROOT/"days"/last if last else None
    if last and len(days)==1 and (ROOT/"launch-receipt").exists():
        source = ROOT/"launch-receipt"
    through = states["astra"]["last_session"]
    expected = f.sessions(reg["first"], last) if last else []
    snapshot = dict(head=head, verified=f.now(), days=days,
                    missed=[d for d in expected if f.eng.next_session(d) not in days])
    with tempfile.NamedTemporaryFile("w", dir=ROOT, delete=False) as fp:
        json.dump(snapshot, fp, allow_nan=False)
    os.replace(fp.name, ROOT/"dashboard.json")
    reviews = {k: v["status"] for k,v in f.read(source/"result.json")["managers"].items()} if last else {}
    if last == average.DAY and (ROOT/average.FOLDER).is_dir():
        reviews["astra"] = "assumed"
    return dict(status=status, first_close=reg["first"], next_open=f.eng.next_session(through) if through else None, head=head,
                missed=snapshot["missed"], through=through,
                accounts={k: dict(equity=f.eng.equity(v), pending=len(v["pending"])) for k,v in states.items()},
                reviews=reviews)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["preview", "register", "verify", "tick", "repair-opus", "repair-both",
                                            "assume-dec17"])
    parser.add_argument("--expected-head", help="Required for the one-time December 17 correction")
    args = parser.parse_args()
    command = args.command
    if bool(args.expected_head) != (command == "assume-dec17"):
        parser.error("--expected-head is required only for assume-dec17")
    f.activate()
    if command == "preview":
        print(json.dumps(run(command)))
        return
    if command == "register":
        ROOT.mkdir(exist_ok=True, mode=0o700)
    if not ROOT.is_dir():
        raise SystemExit("Inactive arena. No registration found.")
    with (ROOT / "writer.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("in_progress")
            return
        print(json.dumps(run(command, args.expected_head)))


if __name__ == "__main__":
    main()
