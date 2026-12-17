"""Paired technical paper portfolios 014 and 015. Only the SPY eligibility veto is lifted.

Read a verified 010 capture, never collect prices or invoke another study here.
The two isolated subscriptions see their own books. Only 015 gets the 011 notes.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import tempfile

import paper_methods as m
from paper_methods import f, require

ROOT = f.ROOT / "open-014-015"
STUDY = "open-014-015"
ARMS = ("014", "015")
ANCHOR = "2026-12-16"
FIRST = "2026-12-17"


def registration(parent):
    cfg = parent["rules"]
    methods = m.registration(parent)
    require(f.read(m.ROOT/"manifest.json") == methods and f.eng.next_session(ANCHOR) == FIRST,
            "Changed 011 references or start date")
    base = f.RUN/"days"/ANCHOR
    notes = m.ROOT/"days"/ANCHOR
    account = f.read(base/"result.json")["accounts"]["ai"]
    require(f.read(notes/"seal.json")["hashes"] == f.files(notes) and
            f.read(notes/"result.json")["account"] == account and
            account["cash"] == cfg["initial_cash"] == 100_000 and
            not any(account[k] for k in ("positions", "trades", "events", "pending", "decisions")),
            "Expected matching untouched controls at registration")
    return dict(study=STUDY, first=FIRST, anchor=ANCHOR, control=f.digest(parent), methods=f.digest(methods),
                anchor_seal=f.digest(f.read(base/"seal.json")), methods_seal=f.digest(f.read(notes/"seal.json")),
                protocol=f.checksum(Path(__file__)), initial_cash=cfg["initial_cash"], model=cfg["model"],
                policies={"014":"010 without the SPY veto", "015":"011 without the SPY veto"},
                comparisons=["014 vs 010", "015 vs 011", "015 vs 014"],
                measure="Net equity including costs from common flat start. Report exposure and missed reviews.")


def shortlist(features, cfg):
    names = [s for s in cfg["universe"] if features[s]["momentum"] > 0
             and features[s]["close"] > features[s]["sma200"]]
    return sorted(names, key=lambda s: (-features[s]["momentum"], s))[:cfg["shortlist_size"]]


def prepare(day, accounts, cfg, sources):
    path = f.RUN/"days"/day
    prices = f.read(path/"prices.json")
    start = f.read(path/"decision-started.json")
    original = start["packet"]
    control = f.read(path/"result.json")
    session = prices["session"]
    features = prices["features"]
    require(f.eng.next_session(session) == day == control["review"] and session == control["session"]
            and not prices["gaps"] and set(features) == set(cfg["universe"]) | set(cfg["context_symbols"]),
            "Unaligned or incomplete control snapshot")
    spy = features["SPY"]
    veto = spy["close"] <= spy["sma200"]
    picks = shortlist(features, cfg)
    require(control["picks"] == f.eng.shortlist(features, cfg, session) == ([] if veto else picks),
            "Control shortlist differs beyond the SPY rule")
    context = dict(articles={}, earnings={}, frozen_at=start["committed"], gaps={})
    # Rebuild from captured adjusted histories. A vetoed 010 packet has no candidate candles.
    prior = original["portfolio"]
    check, _ = f.base.make_packet(prices, context, dict(prior, trades=prior["recent_exits"]),
                                  control["picks"], cfg)
    require(check == original, "Unable to reproduce the 010 observations")
    current = f.base.advance_accounts(accounts, prices, cfg)
    f.audit(current, cfg)
    jobs = {}
    for arm, state in current.items():
        packet, _ = f.base.make_packet(prices, context, state, picks, cfg)
        require(all(len(packet["split_adjusted_recent_daily"][s]) == 60 and
                    packet["split_adjusted_recent_daily"][s][-1][0] == session
                    for s in packet["decision_symbols"]), "Missing recent daily bars")
        job = f.request(packet) if arm == "014" else m.question(packet, state, sources)
        require(packet == job["prompt"]["observations"], "The lessons changed the underlying observations")
        jobs[arm] = job
    obs = [jobs[k]["prompt"]["observations"] for k in ARMS]
    common = sorted(set(picks).difference(*(s["positions"] for s in current.values())))
    match = dict(day=day, session=session, parent=f.digest(f.read(path/"seal.json")),
                 committed=control["committed"], picks=picks, spy_veto=veto, spy=spy["close"],
                 sma200=spy["sma200"], identical=obs[0] == obs[1], common=common)
    return jobs, current, match


def validate(arm, job, receipt, started, committed):
    require(receipt["job_id"] == f.model.digest(job) and receipt["model"] == job["model"] and
            receipt["reasoning"] == job["effort"] and receipt["auth"] == "ChatGPT" and
            receipt["accepted_tool_calls"] == 0 and
            f.eng.stamp(started) <= f.eng.stamp(receipt["started_at"]) <=
            f.eng.stamp(receipt["received_at"]) <= f.eng.stamp(committed), "Invalid analyst receipt")
    obs = job["prompt"]["observations"]
    rows = receipt["answer"]["decisions"]
    require(sorted(x["symbol"] for x in rows) == obs["decision_symbols"], "Different decision symbols")
    for row in rows:
        symbol = row["symbol"]
        allowed = (("sell",) if symbol in obs["forced_sells"] else
                   ("hold", "sell") if symbol in obs["portfolio"]["positions"] else ("buy", "looking"))
        require(row["action"] in allowed and row["thesis"].strip()
                and set(row) == {"symbol", "action", "thesis"}, "Invalid decision or omitted exit")
    return m.validate(receipt, job) if arm == "015" else rows


def offer(path, arm, job, state, start, deadline):
    folder = path/arm
    status, at, rows = "no_candidates", start, None
    if job["prompt"]["observations"]["decision_symbols"]:
        status = "insufficient_time"
        if (deadline - f.eng.stamp(f.now())).total_seconds() >= 630:
            try:
                response = m.offer(folder, job)
                stamp = f.now()
                accepted = validate(arm, job, response, start, stamp)
                proposal = m.orders(state, job, accepted, stamp)
                require(f.eng.stamp(f.now()) < deadline, "Late answer")
            except Exception as exc:
                status = "failed"
                f.write_once(folder/"failure.json", dict(at=f.now(), error=str(exc)[:420]))
            else:
                f.write_once(folder/"accepted.json", dict(at=stamp, orders=proposal["pending"]))
                require(f.eng.stamp(f.now()) < deadline, "Opening crossed during commit. Preserve for review.")
                status, at, rows = "accepted", stamp, accepted
    return dict(status=status, at=at, decisions=rows)


def protection(previous, jobs, states, match, at):
    return dict(previous=previous, match=match, at=at, jobs={k:f.model.digest(jobs[k]) for k in ARMS},
                orders={k:m.orders(states[k], jobs[k], None, at)["pending"] for k in ARMS})


def tick(day, last, previous, accounts, cfg, sources):
    clock = datetime.now(f.NY)
    if day <= last:
        return "already_recorded"
    if day < FIRST or day != clock.date().isoformat() or not (8, 30) <= (clock.hour, clock.minute) < (9, 30):
        return "outside_review_window"
    deadline = m.opening(day)
    jobs, states, match = prepare(day, accounts, cfg, sources)
    start = f.now()
    if f.eng.stamp(start) >= deadline - timedelta(seconds=20):
        return "late_collection"
    require(f.eng.stamp(match["committed"]) <= f.eng.stamp(start), "Future control")
    path = ROOT/"attempts"/day
    path.mkdir(exist_ok=False, parents=True)
    f.write_once(path/"started.json", protection(previous, jobs, states, match, start))
    require(f.eng.stamp(f.now()) < deadline, "Late protective commitment")
    # Two distinct private hosts and job folders. Neither results nor failures feed the other call.
    with ThreadPoolExecutor(max_workers=2) as workers:
        tasks = {k:workers.submit(offer, path, k, jobs[k], states[k], start, deadline) for k in ARMS}
        answers = {k:v.result() for k, v in tasks.items()}
    out = {k:m.orders(states[k], jobs[k], v["decisions"], v["at"]) for k, v in answers.items()}
    f.audit(out, cfg)
    f.write_once(path/"result.json", dict(match=match, answers=answers, accounts=out))
    f.write_once(path/"seal.json", dict(previous=previous, hashes=f.files(path)))
    (ROOT/"days").mkdir(exist_ok=True)
    path.rename(ROOT/"days"/day)
    return "recorded"

def review_arm(path, arm, job, state, answer, started, deadline):
    folder = path/arm
    at, rows, status = answer["at"], answer["decisions"], answer["status"]
    require(f.eng.stamp(started) <= f.eng.stamp(at) < deadline, "Invalid order time")
    work = folder/"jobs"/f.model.digest(job)
    require(all(d == work for d in (folder/"jobs").glob("*")), "Unexpected second job")
    usage = None
    if work.exists():
        require(f.model.load(work/"request.json") == job, "Request changed")
    if status == "accepted":
        response = f.model.load(work/"response.json")
        require(rows and rows == validate(arm, job, response, started, at), "Answer differs")
        usage = response["usage"]
    else:
        eligible = bool(job["prompt"]["observations"]["decision_symbols"])
        require(status in ("no_candidates", "failed", "insufficient_time") and not rows and at == started
                and eligible == (status != "no_candidates") and (status == "failed" or not work.exists()),
                "Invalid protection-only session")
    require((status == "failed") == (folder/"failure.json").exists() and
            (status == "accepted") == (folder/"accepted.json").exists(), "Inconsistent receipts")
    result = m.orders(state, job, rows, at)
    if status == "accepted":
        require(f.read(folder/"accepted.json") == dict(at=at, orders=result["pending"]), "Order mismatch")
    return result, dict(answer, usage=usage, orders=result["pending"],
                        episodes=list(job["prompt"].get("method_references", {})) if rows else [])


def replay(reg, cfg, sources, controls):
    require(not any((ROOT/"attempts").glob("*")), "Incomplete transaction. Preserve receipts for review.")
    head, last = f.digest(reg), ANCHOR
    states = {k:f.eng.new_account(cfg) for k in ARMS}
    reviews = []
    # A lost tail must not permit the same morning to launch another pair of calls.
    if (ROOT/"dashboard.json").exists():
        previous = f.read(ROOT/"dashboard.json")
        recorded = previous["last"]
        last_hash = f.digest(f.read(ROOT/"days"/recorded/"seal.json")) if recorded else head
        require(previous["head"] == last_hash, "Missing or changed previously verified head")
    for path in sorted((ROOT/"days").glob("*")):
        day = path.name
        require(path.is_dir() and day in controls and day >= FIRST, "Unknown or unregistered session")
        seal = f.read(path/"seal.json")
        require(seal == dict(previous=head, hashes=f.files(path)), "Changed paper seal " + day)
        jobs, states, match = prepare(day, states, cfg, sources)
        start = f.read(path/"started.json")
        saved = f.read(path/"result.json")
        require(start == protection(head, jobs, states, match, start["at"]) and saved["match"] == match
                and set(saved["answers"]) == set(ARMS), "Changed control, jobs or protective orders")
        deadline = m.opening(day)
        require(f.eng.stamp(match["committed"]) <= f.eng.stamp(start["at"]) < deadline and
                f.eng.stamp(start["at"]) >= deadline - timedelta(hours=1), "Invalid start time")
        arms = {}
        for k in ARMS:
            states[k], arms[k] = review_arm(path, k, jobs[k], states[k], saved["answers"][k], start["at"], deadline)
        require(saved["accounts"] == states, "Paper accounting mismatch")
        f.audit(states, cfg)
        paired = all(r["status"] == "accepted" for r in arms.values())
        actions = {k:{v["symbol"]:v["action"] for v in r["decisions"] or []} for k,r in arms.items()}
        pairs = [{k:actions[k][s] for k in ARMS} | {"symbol":s} for s in match["common"]] if paired else []
        reviews.append(dict(match, arms=arms, paired=paired, pairs=pairs))
        head, last = f.digest(seal), day
    return head, last, states, reviews


def summary(reg, cfg, controls, head, last, states, reviews):
    through = f.read(f.RUN/"days"/last/"result.json")["session"]
    require(not reviews or all(v["last_session"] == through for v in states.values()), "Unaligned books")
    books = {k:dict(f.eng.account_summary(v, cfg), pending=v["pending"], holdings=list(v["positions"]),
                    trades=v["trades"], curve=[[h["session"], h["equity"]] for h in v["history"]])
             for k,v in states.items()}
    recorded = {r["day"] for r in reviews}
    return dict(study=STUDY, first=FIRST, verified=f.now(), head=head, last=last if reviews else None,
                through=through, control_review=max(controls), behind=last < max(controls),
                control_seal=f.digest(f.read(f.RUN/"days"/last/"seal.json")),
                missed=sorted(d for d in controls if FIRST <= d < last and d not in recorded),
                books=books, reviews=reviews)


def run(command):
    parent = f.read(f.RUN/"manifest.json")
    require(parent == f.manifest(), "Control registration changed")
    for name in ("revision.json", "decision-started.json"):
        require(not any((f.RUN/"attempts").glob("*/"+name)), "Unresolved control transaction or revision")
    _, _, records = f.verify(parent)
    controls = {r["review"] for r in records}
    reg, cfg, sources = registration(parent), parent["rules"], m.library()
    path = ROOT/"manifest.json"
    clock = datetime.now(f.NY)
    today = clock.date().isoformat()
    if command == "register":
        require(max(controls) == ANCHOR and (today < FIRST or today == FIRST and (clock.hour, clock.minute) < (8, 30))
                and not any((ROOT/k).exists() for k in ("manifest.json", "days", "attempts", "dashboard.json")),
                "Registration closed or already present")
        f.write_once(path, reg)
    require(f.read(path) == reg, "Changed protocol, control anchor or method library")
    head, last, states, reviews = replay(reg, cfg, sources, controls)
    result = command
    if command == "tick":
        result = "awaiting_control"
        if max(controls) == today:
            result = tick(today, last, head, states, cfg, sources)
            head, last, states, reviews = replay(reg, cfg, sources, controls)
    snapshot = summary(reg, cfg, controls, head, last, states, reviews)
    with tempfile.NamedTemporaryFile("w", dir=ROOT, delete=False) as tmp:
        json.dump(snapshot, tmp, allow_nan=False)
    os.replace(tmp.name, ROOT/"dashboard.json")
    print(json.dumps(dict(status=result, last=snapshot["last"], head=head, missed=snapshot["missed"],
                          behind=snapshot["behind"], through=snapshot["through"], latest=reviews[-1:],
                          books={k:dict(equity=v["equity"], holdings=v["holdings"], pending=v["pending"],
                                       trades=v["trades"][-2:]) for k,v in snapshot["books"].items()})))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["register", "tick", "verify"])
    command = parser.parse_args().command
    f.activate()
    if command == "register":
        ROOT.mkdir(exist_ok=True)
    with (f.RUN/"writer.lock").open("r") as control, (ROOT/"writer.lock").open("a") as lock:
        try:
            fcntl.flock(control, fcntl.LOCK_SH | fcntl.LOCK_NB)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("in_progress")
        else:
            run(command)
