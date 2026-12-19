"""Prospective 34-name amendment for 010/011/014/015. Run on the Mac host.

Use this entry point exclusively after registration. The original three modules
remain byte-pinned. Append to their sealed chains, continuing all positions,
pending orders, costs, random controls and dates. Never initialize an account.
"""
import argparse
import fcntl
import json
import os
import tempfile
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path

import paper_methods as m
import paper_open_market as o
from paper_methods import f, require

ANCHOR = "2026-12-18"  # review day, not the last booked candle
FIRST = "2026-12-21"
PHASE = "technical-034"
# Risk buckets, not issuer classifications. FLKR is a Korea ETF grouped
# with the owner's semiconductor exposure for the shared concentration cap.
ADDITIONS = {
    "AMAT": "XLK", "ASML": "XLK", "CEG": "XLU", "DIS": "XLC", "ETN": "XLI",
    "FLEX": "XLK", "FLKR": "XLK", "INTU": "XLK", "NOW": "XLK", "SOFI": "XLF", "TTD": "XLC",
}
# These are the actual sealed Friday heads, including the outstanding 014 order.
HEADS = {
    "forward-010": "e6996b71607fe90321fa0a4056a5be281126b11a4a31f0eaf049c8c289589205",
    "methods-011": "c13490a3b9ca4df1bb9c2533a6e7cef0b681359897f570322225b11da7423c06",
    "open-014-015": "99c22840676e750585898aa346ebb06ae78b4d8c1d34409c9a9c7a28b4f28b61",
}


def expanded(rules):
    names, context = rules["universe"], set(rules["context_symbols"])
    require(len(names) == 23 and len(context) == 13 and rules["shortlist_size"] == 5
            and len(ADDITIONS) == 11 and set(ADDITIONS.values()) <= context
            and not (names.keys() & ADDITIONS.keys() or context & (names.keys() | ADDITIONS.keys())),
            "Unexpected stock list, risk group or benchmark overlap")
    return dict(rules, universe=dict(sorted((names | ADDITIONS).items())))


def registration():
    parent = f.read(f.RUN / "manifest.json")
    require(parent == f.manifest() and f.eng.next_session(ANCHOR) == FIRST,
            "Original control, runtime sources or calendar changed")
    methods, pair = m.registration(parent), o.registration(parent)
    require(methods == f.read(m.ROOT / "manifest.json") and pair == f.read(o.ROOT / "manifest.json"),
            "Changed companion registration or library")
    parents = {root.name: f.digest(reg) for root, reg in
               ((f.RUN, parent), (m.ROOT, methods), (o.ROOT, pair))}
    accounts = {}
    for root in (f.RUN, m.ROOT, o.ROOT):
        anchor = root / "days" / ANCHOR
        require(f.digest(f.read(anchor / "seal.json")) == HEADS[root.name], "Changed anchor " + root.name)
        row = f.read(anchor / "result.json")
        accounts[root.name] = f.digest(row["account"] if root == m.ROOT else row["accounts"])
    return dict(phase=PHASE, anchor=ANCHOR, first=FIRST, heads=HEADS, accounts=accounts,
                parents=parents, additions=ADDITIONS, rules=expanded(parent["rules"]),
                protocol=f.checksum(Path(__file__))), parent, methods, pair


def indexed(root, phase, day, result=None):
    """A missing day or index after a write must never cause another assessment."""
    path = root / "days" / day
    receipt = f.ROOT / PHASE / root.name / (day + ".json")
    entry = dict(phase=f.digest(phase), review=day, head=f.digest(f.read(path / "seal.json")))
    if result == "recorded":
        f.write_once(receipt, entry)
    require(f.read(receipt) == entry, "Missing or changed phase receipt for " + day)


def check_days(root, phase):
    days = {p.name for p in (root / "days").iterdir() if not p.name.startswith(".")}
    require(ANCHOR in days and not any(ANCHOR < day < FIRST for day in days), "Invalid phase boundary")
    new = {day for day in days if day >= FIRST}
    indexes = {p.stem for p in (f.ROOT / PHASE / root.name).glob("*.json")}
    require(new == indexes, "Incomplete or missing phase day in " + root.name)
    for day in new:
        indexed(root, phase, day)
    return days


def replay_control(path, prior, cfg):
    """Check that every affected account starts from the actual preceding book."""
    prices = f.read(path / "prices.json")
    started = f.read(path / "decision-started.json")
    row = f.read(path / "result.json")
    require(prices["session"] == row["session"] and not prices["gaps"], "Unaligned capture")
    at = started["committed"]
    state = f.base.advance_accounts(prior["accounts"], prices, cfg)
    books, picks = f.propose(state, prices, cfg, at)
    context = dict(articles={}, earnings={}, frozen_at=at, gaps={})
    packet, _ = f.base.make_packet(prices, context, state["ai"], picks, cfg)
    require(packet == started["packet"] and started["intents"] == {k: b["pending"] for k, b in books.items()},
            "Changed control evidence, orders or inherited accounts")
    if row["status"] == "accepted":
        job = f.request(packet)
        folder = path / "jobs" / f.model.digest(job)
        answer = f.model.load(folder / "response.json")
        require(f.model.load(folder / "request.json") == job and answer["job_id"] == folder.name
                and answer["model"] == job["model"] and answer["auth"] == "ChatGPT"
                and answer["accepted_tool_calls"] == 0 and answer["answer"]["decisions"] == row["decisions"],
                "Control analyst receipt mismatch")
        books["ai"] = f.eng.submit(state["ai"], row["decisions"], prices["features"], cfg,
                                   row["committed"], picks)
        require(f.read(path / "accepted.json") == dict(orders=books["ai"]["pending"], committed=row["committed"]),
                "Control acceptance mismatch")
    else:
        require(not row["decisions"] and row["committed"] == at and not (path / "accepted.json").exists(),
                "Unaccepted control order")
    require(row["accounts"] == books, "Control or comparison book did not carry forward")
    return row


def control_state(parent, phase):
    for name in ("revision.json", "decision-started.json"):
        require(not any((f.RUN / "attempts").glob("*/" + name)), "Unresolved control transaction or revision")
    days = check_days(f.RUN, phase)
    head, tail, reviews = f.verify(parent)  # keep the chain rooted at the original manifest
    require(days == {r["review"] for r in reviews}, "Unexpected control day")
    prior = f.read(f.RUN / "days" / ANCHOR / "result.json")
    for r in reviews:
        day = r["review"]
        policy = phase["rules"] if day >= FIRST else parent["rules"]
        path = f.RUN / "days" / day
        packet = f.read(path / "decision-started.json")["packet"]
        require(packet["policy"] == policy and not r["gaps"]
                and set(packet["features"]) == policy["universe"].keys() | set(policy["context_symbols"])
                and packet["candidate_rank_order"] == r["picks"] ==
                f.eng.shortlist(packet["features"], policy, r["session"]), "Mismatched screen " + day)
        if day >= FIRST:
            prior = replay_control(path, prior, policy)
    return head, tail, reviews


def publish(root, snapshot):
    with tempfile.NamedTemporaryFile("w", dir=root, delete=False) as tmp:
        json.dump(snapshot, tmp, allow_nan=False)
    os.replace(tmp.name, root / "dashboard.json")


# These replay loops retain the original receipt checks but resolve the rules
# by review date. All execution, packet and account logic stays in the pinned modules.
def replay_methods(reg, original, phase, sources, controls):
    check_days(m.ROOT, phase)
    require(not list((m.ROOT/"attempts").glob("*")), "Incomplete transaction. Preserve the receipt for review.")
    previous = dict(hash=f.digest(reg), day=m.ANCHOR)
    account = f.read(f.RUN / "days" / m.ANCHOR / "result.json")["accounts"]["ai"]
    reviews = []
    require(all(x.name in controls and x.is_dir() for x in (m.ROOT/"days").glob("*") if not x.name.startswith(".")),
            "Unknown companion day")
    for path in sorted((m.ROOT/"days").glob("????-??-??")):
        day = path.name
        cfg = phase["rules"] if day >= FIRST else original
        seal = f.read(path/"seal.json")
        require(day >= m.START and day in controls and
                seal == {"previous":previous["hash"], "hashes":f.files(path)}, "Changed seal or parent " + day)
        job, state, plain, match = m.prepare(day, account, cfg, sources)
        obs = job["prompt"]["observations"]
        start = f.read(path/"started.json")
        row = f.read(path/"result.json")
        require(start == dict(review=day, previous=previous["hash"], at=start["at"], packet=f.digest(job),
                          orders=m.orders(state, job, None, start["at"])["pending"], **match), "Commit mismatch")
        require(row["review"] == day and row["session"] == plain["session"] and
                f.eng.stamp(plain["committed"]) <= f.eng.stamp(start["at"]) <=
                f.eng.stamp(row["committed"]) < m.opening(day), "Invalid review timing")
        status, rows = row["status"], row["decisions"]
        usage = None
        if status == "accepted":
            work = path / "jobs" / f.model.digest(job)
            answer = f.model.load(work/"response.json")
            require(f.model.load(work/"request.json") == job and m.validate(answer, job) == rows and
                    f.eng.stamp(start["at"]) <= f.eng.stamp(answer["started_at"]) <=
                    f.eng.stamp(answer["received_at"]) <= f.eng.stamp(row["committed"]), "Analyst mismatch")
            usage = answer["usage"]
            require(f.read(path/"accepted.json") ==
                    dict(at=row["committed"], orders=row["account"]["pending"]), "Missing acceptance")
        else:
            require(status in ("no_candidates", "insufficient_time", "failed") and
                    (status == "no_candidates") == (not obs["decision_symbols"]) and
                    (status == "failed") == (path/"failure.json").exists() and
                    not (path/"accepted.json").exists() and rows is None and
                    row["committed"] == start["at"], "Inconsistent unassessed session")
        account = m.orders(state, job, rows, row["committed"])
        require(account == row["account"], "Paper order or cash mismatch on " + day)
        f.audit({"ai":account}, cfg)
        paired = status == plain["status"] == "accepted"
        a = {d["symbol"]: d["action"] for d in plain["decisions"] or []}
        b = {d["symbol"]: d["action"] for d in rows or []}
        pairs = [dict(symbol=k, plain=a[k], methods=b[k]) for k in match["common"]] if paired else []
        reviews.append(dict(day=day, session=plain["session"], status=status, control=plain["status"],
                            identical=match["identical_book"], paired=paired, pairs=pairs,
                            episodes=list(job["prompt"]["method_references"]) if rows else [],
                            decisions=rows or [], usage=usage, orders=account["pending"]))
        previous = dict(hash=f.digest(seal), day=day)
    return previous, account, reviews


def replay_open_market(reg, original, phase, sources, controls):
    check_days(o.ROOT, phase)
    require(not any((o.ROOT/"attempts").glob("*")), "Incomplete transaction. Preserve receipts for review.")
    head, last = f.digest(reg), o.ANCHOR
    states = {k:f.eng.new_account(original) for k in o.ARMS}
    reviews = []
    # A lost tail must not permit the same morning to launch another pair of calls.
    if (o.ROOT/"dashboard.json").exists():
        previous = f.read(o.ROOT/"dashboard.json")
        recorded = previous["last"]
        last_hash = f.digest(f.read(o.ROOT/"days"/recorded/"seal.json")) if recorded else head
        require(previous["head"] == last_hash, "Missing or changed previously verified head")
    for path in sorted((o.ROOT/"days").glob("*")):
        day = path.name
        cfg = phase["rules"] if day >= FIRST else original
        require(path.is_dir() and day in controls and day >= o.FIRST, "Unknown or unregistered session")
        seal = f.read(path/"seal.json")
        require(seal == dict(previous=head, hashes=f.files(path)), "Changed paper seal " + day)
        jobs, states, match = o.prepare(day, states, cfg, sources)
        start = f.read(path/"started.json")
        saved = f.read(path/"result.json")
        require(start == o.protection(head, jobs, states, match, start["at"]) and saved["match"] == match
                and set(saved["answers"]) == set(o.ARMS), "Changed control, jobs or protective orders")
        deadline = m.opening(day)
        require(f.eng.stamp(match["committed"]) <= f.eng.stamp(start["at"]) < deadline and
                f.eng.stamp(start["at"]) >= deadline - timedelta(hours=1), "Invalid start time")
        arms = {}
        for k in o.ARMS:
            states[k], arms[k] = o.review_arm(path, k, jobs[k], states[k], saved["answers"][k], start["at"], deadline)
        require(saved["accounts"] == states, "Paper accounting mismatch")
        f.audit(states, cfg)
        paired = all(r["status"] == "accepted" for r in arms.values())
        actions = {k:{v["symbol"]:v["action"] for v in r["decisions"] or []} for k,r in arms.items()}
        pairs = [{k:actions[k][s] for k in o.ARMS} | {"symbol":s} for s in match["common"]] if paired else []
        reviews.append(dict(match, arms=arms, paired=paired, pairs=pairs))
        head, last = f.digest(seal), day
    return head, last, states, reviews


def run(command):
    phase, parent, methods, pair = registration()
    path = f.ROOT / PHASE / "manifest.json"
    clock = datetime.now(f.NY)
    today = clock.date().isoformat()
    if command == "register":
        require(not path.parent.exists() and
                (today < FIRST or today == FIRST and (clock.hour, clock.minute) < (8, 30)),
                "Phase already present or registration window closed")
    else:
        require(f.read(path) == phase, "Changed phase. Review required.")
    old, cfg = parent["rules"], phase["rules"]
    sources = m.library()
    head, last, reviews = control_state(parent, phase)
    controls = {r["review"] for r in reviews}
    if command == "register":
        require(max(controls) == ANCHOR and head == HEADS[f.RUN.name], "New control already exists")
        f.source.verified_runtime(f.read(f.source.AMENDMENT)["runtime"])
        # Cross-check both mixed-calendar replay paths against the frozen verifiers
        # before admitting the amendment. The original registrations stay untouched.
        for module, reg, replay in ((m, methods, replay_methods), (o, pair, replay_open_market)):
            require(replay(reg, old, phase, sources, controls) == module.replay(reg, old, sources, controls),
                    "Historical replay differs for " + module.ROOT.name)
        f.write_once(path, phase)
        return dict(status="registered", phase=PHASE, first=FIRST, heads=HEADS,
                    manifest=f.digest(phase), names=len(cfg["universe"]))

    report = dict(phase=PHASE, first=FIRST, eligible=len(cfg["universe"]), context=len(cfg["context_symbols"]),
                  added=sorted(ADDITIONS), manifest=f.digest(phase), studies={}, errors={})
    status = command
    if command == "tick":
        status = "before_phase"
        if today >= FIRST:
            status = f.tick(dict(parent, rules=cfg), head, last)
            if status == "recorded":
                indexed(f.RUN, phase, today, status)
                head, last, reviews = control_state(parent, phase)
                controls = {r["review"] for r in reviews}
    # Only a freshly committed, verified same-day control may launch companions.
    # A repeated invocation (even after a missed companion) is verification only.
    proceed = status == "recorded" and last["review"] == today
    f.dashboard(parent, last, reviews)
    report["through"] = last["session"]
    report["studies"]["010"] = dict(status=status, last=last["review"], head=head,
                                      assessment=last["status"], picks=last["picks"],
                                      pending=last["accounts"]["ai"]["pending"])
    for key, module, reg, replay in (("011", m, methods, replay_methods),
                                      ("014/015", o, pair, replay_open_market)):
        try:
            state = replay(reg, old, phase, sources, controls)
            result = "verify" if command == "verify" else "no_new_control"
            if proceed:
                if module is m:
                    previous, account, _ = state
                    result = m.tick(today, account, cfg, sources, previous)
                else:
                    previous, day, accounts, _ = state
                    result = o.tick(today, day, previous, accounts, cfg, sources)
                if result == "recorded":
                    indexed(module.ROOT, phase, today, result)
                    state = replay(reg, old, phase, sources, controls)
            snapshot = module.summary(reg, cfg, controls, *state)
            publish(module.ROOT, snapshot)
            report["studies"][key] = dict(status=result, last=snapshot["last"], behind=snapshot["behind"],
                                          head=snapshot["head"], through=snapshot["through"],
                                          missed=snapshot["missed"], latest=snapshot["reviews"][-1:])
        except Exception as exc:
            # A local 011 fault must not cancel a sound 014/015 opportunity.
            # Failed or partial receipts remain in place and block that study.
            report["errors"][key] = f"{type(exc).__name__}: {exc}"[:500]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["register", "tick", "verify"])
    args = parser.parse_args()
    f.activate()
    with ExitStack() as stack:
        for root in (f.RUN, m.ROOT, o.ROOT):
            lock = stack.enter_context((root / "writer.lock").open("r"))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("in_progress")
                return
        report = run(args.command)
        print(json.dumps(report, allow_nan=False))
        if report.get("errors"):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
