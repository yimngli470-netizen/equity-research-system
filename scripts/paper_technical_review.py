"""Shared technical pre-open review. Data retries end before any analyst can run.

Supersedes the 034 entry point for live work. The original registration, controllers,
anchors and ledgers remain in place. No initialization or backfill command.
"""
import argparse
import fcntl
import json
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path

import paper_technical_phase as p
from paper_technical_phase import f, m, o, require
import paper_technical_data as data


def amendment(phase):
    return dict(parent=f.digest(phase), first=p.FIRST, attempts=data.MAX_ATTEMPTS,
                spacing_seconds=data.SPACING, retry_reserve_seconds=data.RESERVE,
                minimum_percent_each=data.MIN_PERCENT, mandatory="SPY and all held and pending symbols",
                snapshot="latest attempt only", calls_per_strategy=1,
                sources={path.name: f.checksum(path) for path in (Path(__file__), Path(data.__file__))})


def required_on(day, prior):
    """The books BEFORE this review determine mandatory symbols, even after a missed day."""
    books = list(prior["accounts"].values())
    for root in (m.ROOT, o.ROOT):
        path = max(d for d in (root / "days").glob("????-??-??") if d.name < day)
        row = f.read(path / "result.json")
        books.extend([row["account"]] if root == m.ROOT else row["accounts"].values())
    return data.required(books)


def failure_directory():
    return f.ROOT / p.PHASE / "unavailable"


def failed_index(day):
    return failure_directory() / (day + ".json")


def check_failures():
    """Only a sealed, data-only failure may roll over to a later scheduled morning."""
    attempts = {d.name for d in (f.RUN / "attempts").glob("*") if not d.name.startswith(".")}
    recorded = {d.stem for d in failure_directory().glob("*.json")}
    require(attempts == recorded, "Unresolved capture, revised observation or incomplete decision. Review required.")
    for day in attempts:
        folder = f.RUN / "attempts" / day
        require(not (f.RUN / "days" / day).exists() and not (folder / "decision-started.json").exists()
                and not (folder / "revision.json").exists() and (folder / "failure.json").is_file()
                and f.read(failed_index(day)) == f.files(folder), "Changed failed attempt " + day)
    return sorted(attempts)


def finish_failure(folder, status):
    require(not (folder / "decision-started.json").exists(), "Cannot retry interrupted decision")
    f.write_once(folder / "failure.json", dict(at=f.now(), status=status))
    f.write_once(failed_index(folder.name), f.files(folder))
    return status


def tick(clock, phase, pin, head, prior):
    today = clock.date().isoformat()
    if today < p.FIRST or not f.sessions(today, (clock.date() + timedelta(days=1)).isoformat()):
        return "outside_schedule"
    if (f.RUN / "days" / today).exists():
        return "already_recorded"
    folder = f.RUN / "attempts" / today
    if folder.exists():
        return "attempt_already_recorded"
    if not (8, 30) <= (clock.hour, clock.minute) < (9, 30):
        return "outside_review_window"
    session = f.sessions((clock.date() - timedelta(days=14)).isoformat(), today)[-1]
    cfg = phase["rules"]
    needed = required_on(today, prior)
    deadline = m.opening(today)
    folder.mkdir(parents=True, exist_ok=False)
    try:
        prices, attempts, status = data.collect(folder, session, cfg, prior, needed, deadline)
    except Exception as exc:
        # A runtime error, revision or unexpected exception is NOT a transient data failure.
        f.write_once(folder / "revision.json", {"at": f.now(), "error": str(exc)[:400]})
        raise
    f.write_once(folder / "market.json", dict(review=today, session=session, amendment=pin,
                 required=sorted(needed), attempts=attempts, status=status))
    if prices is None:
        return finish_failure(folder, status)
    f.write_once(folder / "prices.json", prices)
    effective = data.policy(cfg, prices["excluded"])
    status = commit(folder, today, session, effective, head, prior, prices, deadline)
    if status != "recorded":
        return finish_failure(folder, status)
    p.indexed(f.RUN, phase, today, status)
    return status


def verify_market(path, phase, pin, prior, review):
    """Rebuild the effective screen from the last, unmerged capture. Check the audit trail."""
    day = path.name
    market = f.read(path / "market.json")
    cfg = phase["rules"]
    attempts = market["attempts"]
    needed = required_on(day, prior)
    require(market["amendment"] == pin and market["required"] == sorted(needed)
            and market["review"] == day and market["session"] == review["session"]
            and 1 <= len(attempts) <= data.MAX_ATTEMPTS
            and {d.name for d in (path / "captures").iterdir()} == {str(i+1) for i in range(len(attempts))},
            "Incorrect capture series on " + day)
    previous = None
    for i, receipt in enumerate(attempts, 1):
        folder = path / "captures" / str(i)
        started, finished = map(f.eng.stamp, (receipt["started"], receipt["finished"]))
        require(f.read(folder / "start.json") == dict(at=receipt["started"], number=i, session=review["session"])
                and receipt == f.read(folder / "outcome.json") and receipt["number"] == i
                and m.opening(day) - timedelta(hours=1) <= started <= finished < m.opening(day)
                and (previous is None or previous <= started)
                and (i == len(attempts) or receipt["status"] != "complete"), "Changed retry " + day)
        if previous is not None:
            require(started - f.eng.stamp(attempts[i-2]["started"]) >= timedelta(seconds=data.SPACING-1)
                    and started < m.opening(day) - timedelta(seconds=data.RESERVE),
                    "Outside the registered retry window")
        previous = finished
    prices = data.qualify(f.read(folder / "prices.json"), review["session"], cfg)
    report = data.classify(cfg, prices["excluded"], needed)
    require(market["status"] == report["status"] and market["status"] in {"complete", "partial"}
            and all(receipt[k] == v for k, v in report.items())
            and prices == f.read(path / "prices.json") and review["gaps"] == prices["excluded"]
            and finished <= f.eng.stamp(f.read(path / "decision-started.json")["committed"]),
            "Unqualified or mixed market snapshot on " + day)
    data.reconcile(prior, prices)
    effective = data.policy(cfg, prices["excluded"])
    row = p.replay_control(path, prior, effective)
    require(row["booked_observations"] == data.booked(prior, prices), "Changed observation pins on " + day)
    return row, effective


def control_state(parent, phase, pin):
    days = p.check_days(f.RUN, phase)
    head, tail, reviews = f.verify(parent)
    require(days == {r["review"] for r in reviews}, "Unexpected control day")
    policies = {}
    prior = f.read(f.RUN / "days" / p.ANCHOR / "result.json")
    for r in reviews:
        day = r["review"]
        path = f.RUN / "days" / day
        policy = parent["rules"]
        if day >= p.FIRST:
            prior, policy = verify_market(path, phase, pin, prior, r)
        else:
            require(not r["gaps"], "Changed original data")
        packet = f.read(path / "decision-started.json")["packet"]
        require(packet["policy"] == policy
                and set(packet["features"]) == policy["universe"].keys() | set(policy["context_symbols"])
                and packet["candidate_rank_order"] == r["picks"] ==
                f.eng.shortlist(packet["features"], policy, r["session"]), "Mismatched screen " + day)
        policies[day] = policy
    return head, tail, reviews, policies


# These replay loops retain the original receipt checks but resolve the rules
# by review date. All execution, packet and account logic stays in the pinned modules.
def replay_methods(reg, phase, sources, policies):
    p.check_days(m.ROOT, phase)
    require(not list((m.ROOT/"attempts").glob("*")), "Incomplete transaction. Preserve the receipt for review.")
    previous = dict(hash=f.digest(reg), day=m.ANCHOR)
    account = f.read(f.RUN / "days" / m.ANCHOR / "result.json")["accounts"]["ai"]
    reviews = []
    require(all(x.name in policies and x.is_dir() for x in (m.ROOT/"days").glob("*") if not x.name.startswith(".")),
            "Unknown companion day")
    for path in sorted((m.ROOT/"days").glob("????-??-??")):
        day = path.name
        cfg = policies[day]
        seal = f.read(path/"seal.json")
        require(day >= m.START and day in policies and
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


def replay_open_market(reg, phase, sources, policies):
    p.check_days(o.ROOT, phase)
    require(not any((o.ROOT/"attempts").glob("*")), "Incomplete transaction. Preserve receipts for review.")
    head, last = f.digest(reg), o.ANCHOR
    states = {k:f.eng.new_account(phase["rules"]) for k in o.ARMS}
    reviews = []
    # A lost tail must not permit the same morning to launch another pair of calls.
    if (o.ROOT/"dashboard.json").exists():
        previous = f.read(o.ROOT/"dashboard.json")
        recorded = previous["last"]
        last_hash = f.digest(f.read(o.ROOT/"days"/recorded/"seal.json")) if recorded else head
        require(previous["head"] == last_hash, "Missing or changed previously verified head")
    for path in sorted((o.ROOT/"days").glob("*")):
        day = path.name
        cfg = policies[day]
        require(path.is_dir() and day in policies and day >= o.FIRST, "Unknown or unregistered session")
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


def commit(attempt, today, session, cfg, previous, prior, prices, deadline):
    # Preserve the original 010 mechanical commitment, per-analyst deadline and receipts.
    state = f.base.advance_accounts(prior["accounts"], prices, cfg)
    f.audit(state, cfg)
    if data.now() >= deadline - timedelta(seconds=30):
        return "too_late"
    committed = f.now()
    fallback, picks = f.propose(state, prices, cfg, committed)
    packet, _ = f.base.make_packet(prices, dict(articles={}, earnings={}, frozen_at=committed, gaps={}),
                                 state["ai"], picks, cfg)
    f.write_once(attempt / "decision-started.json", {"packet": packet, "committed": committed,
               "intents": {a: s["pending"] for a, s in fallback.items()}})
    if f.eng.stamp(f.now()) >= deadline:
        raise RuntimeError("Mechanical commit crossed the opening")
    decisions, status, usage = f.assess(attempt, packet, deadline)
    if decisions:
        try:
            at = f.now()
            updated = f.eng.submit(state["ai"], decisions, prices["features"], cfg, at, picks)
            if f.eng.stamp(f.now()) >= deadline:
                raise ValueError("Late response")
            fallback["ai"] = updated
            committed = at
        except Exception as exc:
            f.write_once(attempt / "rejection.json", {"error": str(exc)[:500], "at": f.now()})
            status, decisions = "rejected", None
    f.audit(fallback, cfg)
    if decisions and status == "accepted":
        # The order must be durably on disk before the opening, even if sealing takes longer.
        f.write_once(attempt / "accepted.json", {"orders": fallback["ai"]["pending"], "committed": committed})
        if f.eng.stamp(f.now()) >= deadline:
            raise RuntimeError("Commit crossed the opening. Review interrupted decision.")
    f.write_once(attempt / "result.json", dict(session=session, review=today, accounts=fallback,
               booked_observations=data.booked(prior, prices), committed=committed, picks=picks, status=status,
               gaps=prices["excluded"], decisions=decisions, usage=usage))
    f.write_once(attempt / "seal.json", {"previous": previous, "hashes": f.files(attempt)})
    dest = f.RUN / "days" / today
    dest.parent.mkdir(exist_ok=True)
    attempt.rename(dest)
    return "recorded"


def run(command):
    phase, parent, methods, pair = p.registration()
    directory = f.ROOT / p.PHASE
    require(phase == f.read(directory / "manifest.json"), "Registered technical phase changed")
    path = directory / "data-policy.json"
    rule = amendment(phase)
    pin = f.digest(rule)
    clock = datetime.now(f.NY)
    today = clock.date().isoformat()
    if command == "admit":
        require(not path.exists() and (today < p.FIRST or today == p.FIRST and (clock.hour, clock.minute) < (8, 30)),
                "Amendment already present or admission window closed")
    else:
        require(f.read(path) == rule, "Changed market data policy. Review required.")
    failed = check_failures()
    head, last, reviews, policies = control_state(parent, phase, pin)
    sources = m.library()
    studies = (("011", m, methods, replay_methods), ("014/015", o, pair, replay_open_market))
    # Confirm the actual holdings and pending intents of ALL books before collecting.
    previous = {k: replay(reg, phase, sources, policies) for k, _, reg, replay in studies}
    if command == "admit":
        require(not failed and max(policies) == p.ANCHOR, "Cannot amend a started comparison")
        f.source.verified_runtime(f.read(f.source.AMENDMENT)["runtime"])
        for k, module, reg, _ in studies:
            require(previous[k] == module.replay(reg, parent["rules"], sources, set(policies)),
                    "Frozen verification mismatch " + k)
        f.write_once(path, rule)
        return dict(status="admitted", amendment=pin, first=p.FIRST, required=sorted(required_on(p.FIRST, last)))

    status = command
    if command == "tick":
        status = tick(clock, phase, pin, head, last)
        if status == "recorded":
            head, last, reviews, policies = control_state(parent, phase, pin)
        else:
            failed = check_failures()
    # Never re-enter the analyst paths on a duplicate tick, verification or data failure.
    proceed = status == "recorded" and last["review"] == today
    cfg = policies[last["review"]]
    f.dashboard(parent, last, reviews)
    report = dict(phase=p.PHASE, amendment=pin, through=last["session"], studies={}, errors={})
    if failed and failed[-1] > last["review"]:
        report["market"] = f.read(f.RUN / "attempts" / failed[-1] / "market.json")
    elif last["review"] >= p.FIRST:
        report["market"] = f.read(f.RUN / "days" / last["review"] / "market.json")
    report["studies"]["010"] = dict(status=status, last=last["review"], head=head,
                                      assessment=last["status"], picks=last["picks"],
                                      pending=last["accounts"]["ai"]["pending"])
    for key, module, reg, replay in studies:
        try:
            state = previous[key]
            result = "verify" if command == "verify" else "no_new_control"
            if proceed:
                if module is m:
                    prev, account, _ = state
                    result = m.tick(today, account, cfg, sources, prev)
                else:
                    prev, day, accounts, _ = state
                    result = o.tick(today, day, prev, accounts, cfg, sources)
                if result == "recorded":
                    p.indexed(module.ROOT, phase, today, result)
                    state = replay(reg, phase, sources, policies)
            snapshot = module.summary(reg, cfg, set(policies), *state)
            p.publish(module.ROOT, snapshot)
            report["studies"][key] = dict(status=result, last=snapshot["last"], behind=snapshot["behind"],
                                          head=snapshot["head"], through=snapshot["through"],
                                          missed=snapshot["missed"], latest=snapshot["reviews"][-1:])
        except Exception as exc:
            # A local 011 failure today must not suppress an otherwise sound 014/015 pair.
            report["errors"][key] = f"{type(exc).__name__}: {exc}"[:500]
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["admit", "tick", "verify"])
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
