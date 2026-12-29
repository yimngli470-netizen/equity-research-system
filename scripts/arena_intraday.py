"""Append-only, twice daily Arena decisions with a separate mechanical closing mark."""
from copy import deepcopy
from datetime import timedelta

import arena_book as book
import arena_entries as purchase
import arena_managers as managers
import arena_market as market
import arena_quotes as quotes
from arena_market import f, require

SLOTS = ("1030", "1430")
CLOSE = "close"
POLICY = dict(entry_policy=purchase.VERSION, reviews_et=list(SLOTS), start_window_minutes=15, cutoff_minutes=45,
              price="Yahoo Finance regularMarketPrice", max_age_seconds=int(quotes.AGE.total_seconds()),
              expires_seconds=int(quotes.EXPIRY.total_seconds()), closing_mark="regular session")


# Keep the original intraday registration byte-identical for historical replay.
QUOTE_POLICY = dict(research_max_age_seconds=int(quotes.RESEARCH_AGE.total_seconds()),
                    max_age_seconds=POLICY["max_age_seconds"], expires_seconds=POLICY["expires_seconds"],
                    attempts_per_symbol=len(quotes.DELAYS))


def windows(day):
    opened, close = quotes.bounds(day)
    schedule = {s: opened.astimezone(f.NY).replace(hour=int(s[:2]), minute=int(s[2:])) for s in SLOTS}
    return {s: at for s, at in schedule.items() if opened <= at < close}


def slot_at(now):
    local = f.stamp(now).astimezone(f.NY)
    day = local.date().isoformat()
    if not f.sessions(day, (local.date()+timedelta(days=1)).isoformat()):
        return None
    for slot, start in windows(day).items():
        if start <= local < start + timedelta(minutes=POLICY["start_window_minutes"]):
            return day, slot
    # Avoid treating an afternoon wakeup on a half day as the evening run.
    if local.hour >= 17:
        return day, CLOSE
    return None


def cutoff(day, slot):
    return min(quotes.bounds(day)[1], windows(day)[slot] + timedelta(minutes=POLICY["cutoff_minutes"]))


def activate(root, protocol, origin, rows, expected):
    heads = {k:r["head"] for k,r in rows.items()}
    through = {r["through"] for r in rows.values()}
    require(len(through) == 1 and None not in through and not any(
        r.get("gap") or r.get("blocked") for r in rows.values()), "Verify both closing balances first")
    require(expected == f.digest(dict(previous=origin, heads=heads)) == f.read(root/"dashboard.json")["head"],
            "Expected the last verified portfolio head")
    first = f.next_session(through.pop())
    at = f.now()
    require(f.stamp(at) < quotes.bounds(first)[0], "Switch before the next opening bell")
    note = dict(protocol=protocol, policy=POLICY, at=at, first=first, previous=expected, heads=heads)
    f.model.publish(root/"intraday.json", note)
    return note


AMENDMENT = "purchase-policy.json"


def pre_entry_protocol(protocol):
    # These exact files were registered before the first intraday session.
    sources = dict(protocol["source"])
    del sources["arena_entries.py"]
    sources.update({
        "paper_arena.py": "542f3a9683e9a383e6a99c49488c8a03f10ca79e359f5017f6a92b37228743b8",
        "arena_intraday.py": "f173550007c2b203e7b6238d1d3c7704de8997a3343faa746a1406f10a45ec65",
        "arena_book.py": "f2c8b51cb8d9f5e17497247727c4ebc09e62077f0c4fb4e73228bbd854ac304d",
        "arena_managers.py": "e6ad7af9ee880316f91f9cb9de8ce7c63657fe5d94138e18efd6c3ee7ba77770",
    })
    return dict(protocol, source=sources)


def activate_entries(root, protocol, origin, rows, expected):
    """One explicit transition before either book has an intraday decision."""
    note = f.model.load(root/"intraday.json")
    require(all(r.get("slots") == [] and not (r.get("blocked") or r.get("gap"))
                for r in rows.values()), "Both books must be verified before any intraday slots")
    heads = {k:r["head"] for k,r in rows.items()}
    require(expected == f.digest(dict(previous=origin, heads=heads)) == f.read(root/"dashboard.json")["head"],
            "Expected the last verified intraday head")
    at = f.now()
    require(f.stamp(note["at"]) <= f.stamp(at) < quotes.bounds(note["first"])[0],
            "Register the purchase policy before the first opening")
    f.model.publish(root/AMENDMENT, dict(protocol=protocol, policy=POLICY, previous=expected,
                                       heads=heads, at=at, first=note["first"]))
    return registration(root, protocol, origin)


def registration(root, protocol, origin, *, amending=False):
    note = f.model.load(root/"intraday.json")
    old = note["protocol"] == pre_entry_protocol(protocol)
    expected = {k:v for k,v in POLICY.items() if k != "entry_policy"} if old else POLICY
    require((old or note["protocol"] == protocol) and note["policy"] == expected
            and set(note["heads"]) == set(managers.MODELS)
            and note["previous"] == f.digest(dict(previous=origin, heads=note["heads"]))
            and f.stamp(note["at"]) < quotes.bounds(note["first"])[0], "Changed intraday policy")
    if amending:
        require(old and not (root/AMENDMENT).exists(), "Purchase policy already active")
        return note
    if not old:
        require(not (root/AMENDMENT).exists(), "Unexpected purchase policy amendment")
        return note
    require((root/AMENDMENT).is_file(), "Missing purchase policy amendment")
    change = f.model.load(root/AMENDMENT)
    heads = {k:f.digest(dict(previous=v, intraday=f.digest(note), manager=k)) for k,v in note["heads"].items()}
    require(change["protocol"] == protocol and change["policy"] == POLICY
            and change["heads"] == heads and change["previous"] == f.digest(dict(previous=origin, heads=heads))
            and change["first"] == note["first"]
            and f.stamp(note["at"]) <= f.stamp(change["at"]) < quotes.bounds(note["first"])[0],
            "Changed purchase policy or parent")
    return dict(note, amendment=change)


def begin(state, day, actions):
    """Apply ex-date actions and opening commitments once, before the first review."""
    if state["last_session"] == day:
        require(state["history"][-1]["session"] < day and not state["pending"], "Repeated session")
        require(all(actions[s][k] == a[k] for s,a in state["opening_actions"].items()
                    if s in actions for k in ("split", "dividend")), "Revised corporate action")
        return
    require(f.next_session(state["history"][-1]["session"]) == day, "Missing prior close")
    state["last_session"] = day
    state["opening_actions"] = actions
    for symbol in sorted(actions):
        book.corporate_actions(state, symbol, actions[symbol])
    for order in sorted(state["pending"], key=lambda o: o["action"] == "buy"):
        book.fill(state, order, actions[order["symbol"]]["open"])
    state["pending"] = []


def symbols(state):
    return set(state["positions"]) | {o["symbol"] for o in state["pending"]}


def close_session(path, state, day, at, record):
    require(f.stamp(at) >= f.stamp(f.session_times(day)["decision_time_utc"]), "Premature close")
    pending = {o["symbol"] for o in state["pending"]}
    names = symbols(state) | set(state.get("opening_actions", {}))
    bars = market.prices(path/"prices", names, [day], record, marks_only=names-pending)
    actions = {s: {k:bars[s][day][k] for k in ("split", "dividend")} for s in names}
    for s in pending:
        actions[s]["open"] = bars[s][day]["open"]
    begin(state, day, actions)
    del state["opening_actions"]
    book.close_session(state, bars)


def prepare(path, name, state, prior, start, record):
    day, slot = start["session"], start["slot"]
    since = f.stamp(start["started"])
    require(slot_at(start["started"]) == (day, slot), "Wrong review window")
    names, deadline = symbols(state), cutoff(day, slot)
    if record:
        start["quote_policy"] = QUOTE_POLICY
    phase = None
    if "quote_policy" in start:
        require(start["quote_policy"] == QUOTE_POLICY, "Changed quote policy")
        phase = "research"
        deadline = min(deadline, windows(day)[slot] + timedelta(minutes=POLICY["start_window_minutes"]))
    if record:
        f.write_once(path/"listings.json", market.fetch(market.DIRECTORY))
        start["at"] = quotes.capture(path/"marks", names, day, since, deadline, phase=phase)
    at = f.stamp(start["at"])
    require(since <= at and slot_at(start["at"]) == (day, slot), "Missed start window")
    directory = f.read(path/"listings.json")
    eligible = market.listings(directory, day, start["at"])
    pending = {o["symbol"] for o in state["pending"]}
    marks, actions = quotes.batch(path/"marks", names, day, since, deadline, at,
                                  actions_for=pending, phase=phase)
    require(set(marks) == names, "No valid research price for " + ", ".join(sorted(names-set(marks))))
    begin(state, day, actions)
    for s, position in state["positions"].items():
        position["last_close"] = marks[s]["price"]
    book.audit(state)
    public = dict(session=day, slot_et=slot, as_of=start["at"], regular_quotes=marks)
    if phase == "research":
        public["research_max_age_seconds"] = QUOTE_POLICY["research_max_age_seconds"]
        for mark in marks.values():
            mark["age_seconds"] = (at - f.stamp(mark["at"])).total_seconds()
    job = managers.question(name, day, public, state, book.RULES, prior, slot=slot)
    # The original jobs are immutable. Only new requests include the tool guide.
    if record:
        start["research"] = "public-v1"
    if "research" in start:
        require(start["research"] == "public-v1", "Unknown research protocol")
        job["prompt"]["research_tools"] = managers.research.GUIDE
    inputs = dict(directory=f.digest(directory), job=f.model.digest(job))
    if record:
        start.update(inputs)
    require(all(start[k] == value for k,value in inputs.items()), "Changed intraday inputs")
    return job, eligible


def plan(path, start, job, state, listed, record):
    day, slot, name = start["session"], start["slot"], job["author"]
    deadline = cutoff(day, slot)
    if record:
        answered = f.now()
    else:
        saved = f.model.load(path/"orders.json")
        answered = saved["answered"]
    response = managers.receipt(path/name, job, start["at"], answered)
    report = managers.decode(response["answer"], job)
    held = set(state["positions"])
    requested = {d["symbol"] for d in report["decisions"] if d["action"] != "hold"
                 and (d["symbol"] in held or d["symbol"] in listed)}
    names = held | requested if requested else set()
    since = f.stamp(answered)
    # Only the retry behavior changes here. Never size from a research snapshot.
    phase = "sizing" if "quote_policy" in start else None
    if record:
        at = quotes.capture(path/"sizing", names, day, since, deadline, phase=phase)
    else:
        at = saved["at"]
    committed = f.stamp(at)
    require(since <= committed < deadline, "Review expired")
    marks, _ = quotes.batch(path/"sizing", names, day, since, deadline, committed, phase=phase)
    for s in held.intersection(marks):
        state["positions"][s]["last_close"] = marks[s]["price"]
    # A missing holding mark compromises percentage sizing. Exact exits can still proceed.
    exits = {d["symbol"] for d in report["decisions"] if d["action"] == "sell"}
    prices = {s:q["price"] for s,q in marks.items() if held <= marks.keys() or s in exits}
    checks = book.size_targets(state, report, prices, at, day, reviewed=job["prompt"]["portfolio"])
    intent = dict(answered=answered, at=at, job=start["job"], previous=start["previous"],
                  report=f.digest(report), marks=marks, orders=state["pending"])
    if record:
        f.model.publish(path/"orders.json", intent)
    else:
        require(saved == intent, "Changed intraday commitment")
    return dict(status="accepted", at=at, report=report, searches=len(response["web_calls"]),
                usage=response.get("usage"), checks=checks, orders=state["pending"])


def execute(path, state, start, review, record):
    day, slot = start["session"], start["slot"]
    orders = review["orders"]
    positions = state["positions"]
    # This lower bound is sampled after orders.json was durably published.
    sales = {o["symbol"] for o in orders if o["action"] == "sell"}
    buys = {o["symbol"] for o in orders if o["action"] == "buy"}
    committed = f.stamp(review["at"])
    deadline = min(cutoff(day, slot), committed + quotes.EXPIRY)
    if record:
        after = f.now()
        f.model.publish(path/"submitted.json", dict(after=after, digest=f.checksum(path/"orders.json")))
        quotes.capture(path/"fills", sales, day, f.stamp(after), deadline, after=f.stamp(after))
        # A purchase cannot spend the proceeds of a sale priced later in the day.
        buy_start = f.stamp(f.now())
        quotes.capture(path/"fills", buys, day, buy_start, deadline, after=buy_start)
        f.write_once(path/"finished.json", dict(at=f.now(), buys=f.utc(buy_start)))
    note = f.model.load(path/"submitted.json")
    finish = f.read(path/"finished.json")
    after, buy_start, until = f.stamp(note["after"]), f.stamp(finish["buys"]), f.stamp(finish["at"])
    require(committed <= after <= buy_start <= until and note["digest"] == f.checksum(path/"orders.json"),
            "Submission mismatch")
    fills, _ = quotes.batch(path/"fills", sales, day, after, deadline, buy_start, after=after)
    purchases, _ = quotes.batch(path/"fills", buys, day, buy_start, deadline, until, after=buy_start)
    fills.update(purchases)
    checks = {c["symbol"]:c for c in review["checks"]}
    for order in sorted(orders, key=lambda o:o["action"] == "buy"):
        symbol = order["symbol"]
        check, quote = checks[symbol], fills.get(symbol)
        reason = None
        if not quote:
            reason = "No fresh post-order price before expiry"
        elif symbol not in positions and len(positions) >= book.RULES["max_positions"]:
            reason = "Position limit"
        if reason:
            f.event(state, "unfilled", symbol=symbol, quantity=order["quantity"], reason=reason)
            check.update(status="unfilled", reason=reason)
            continue
        book.settle(state, order, quote["price"], print_at=quote["at"])
        event = state["events"][-1]
        if event["kind"] == "unfilled":
            check.update(status="unfilled", reason=event["reason"])
        else:
            check.update(status="filled" if event["quantity"] == order["quantity"] else "partial",
                         price=event["price"], quantity=event["quantity"], print_at=quote["at"])
            if check["status"] == "partial":
                check["reason"] = "Available cash"
            if order["action"] == "buy":
                check["fill_return_pct"] = purchase.annual_return(
                    order["entry"]["target_3y_usd"], -event["cash_change"]/event["quantity"])
            if symbol in positions:
                positions[symbol]["last_close"] = quote["price"]
    state["pending"] = []
    book.audit(state)


def process(path, name, state, prior, start, offer=None):
    record = offer is not None
    day, slot = start["session"], start["slot"]
    if slot == CLOSE:
        close_session(path, state, day, start["started"], record)
        return dict(session=day, slot=slot, accounts={name:state}, managers={})
    job, listed = prepare(path, name, state, prior, start, record)
    failed = path/"failure.json"
    if record:
        f.model.publish(path/"start.json", start)
        try:
            offer(path/name, job)
            proposed = deepcopy(state)
            review = plan(path, start, job, proposed, listed, True)
        except Exception as exc:
            require(not (path/"orders.json").exists(), "Inspect committed orders")
            f.write_once(failed, dict(at=f.now(), error=str(exc)[:350]))
    if failed.exists():
        failure = f.read(failed)
        require(not (path/"orders.json").exists() and not (path/"submitted.json").exists()
                and f.stamp(failure["at"]) >= f.stamp(start["at"]), "Conflicting receipts")
        review = dict(status="failed", at=failure["at"], report=None, searches=0, checks=[], orders=[])
    else:
        if not record:
            proposed = deepcopy(state)
            review = plan(path, start, job, proposed, listed, False)
        state = proposed
        execute(path, state, start, review, record)
    return dict(session=day, slot=slot, eligible=len(listed), accounts={name:state}, managers={name:review})


def replay(folder, name, row, states, memory, note, published, *, quotes_from=None):
    states[name] = deepcopy(states[name])
    require(row["head"] == note["heads"][name] and f.next_session(row["through"]) == note["first"],
            "Changed pre-switch portfolio")
    original = {k:v for k,v in note.items() if k != "amendment"}
    head = f.digest(dict(previous=row["head"], intraday=f.digest(original), manager=name))
    if "amendment" in note:
        head = f.digest(dict(previous=head, purchase_policy=f.digest(note["amendment"]), manager=name))
    entries = sorted((folder/"sessions").glob("*"))
    keys = [p.name for p in entries]
    prior = published.get("slots", [])
    require(keys[:len(prior)] == prior, "Missing published Arena session")
    if not prior and "slots" in published:
        require(head == published["head"] or ("amendment" in note and
                note["amendment"]["heads"][name] == published["head"]), "Changed initial session head")
    for i, path in enumerate(entries):
        seal = f.read(path/"seal.json")
        require(seal == dict(previous=head, hashes=f.files(path)), "Changed session seal " + path.name)
        start = f.model.load(path/"start.json")
        day, slot = start["session"], start["slot"]
        require(path.name == day+"-"+slot and day >= note["first"] and start["previous"] == head
                and start["manager"] == name, "Out-of-sequence review")
        if quotes_from and slot != CLOSE:
            require(("quote_policy" in start) == (day >= quotes_from), "Wrong quote policy for session")
        result = process(path, name, states[name], memory.get(name), start)
        require(result == f.read(path/"result.json"), "Portfolio replay mismatch")
        states[name] = result["accounts"][name]
        if slot != CLOSE:
            r = result["managers"][name]
            row.update(last_review=day, last_slot=slot, review=r["status"], last_at=r["at"], checks=r["checks"])
            if r["report"]:
                memory[name] = dict(session=day, slot_et=slot, **r["report"], checks=r["checks"])
        head = f.digest(seal)
        if i+1 == len(prior):
            require(head == published["head"], "Changed published session head")
    state = states[name]
    row.update(head=head, slots=keys, through=state["history"][-1]["session"])
    if keys:
        last_key = keys[-1]
        sessions = f.sessions(note["first"], f.next_session(state["last_session"]))
        row["missed_slots"] = [d+"-"+s for d in sessions for s in windows(d)
                               if d+"-"+s < last_key and d+"-"+s not in keys]
        row["as_of"] = last_key
    if row.get("gap") and keys and keys[-1] >= row["gap"]+"-"+row.get("gap_slot",""):
        row.pop("gap")
        row.pop("gap_slot", None)


def append(folder, name, state, prior, head, day, slot, offer):
    key = day+"-"+slot
    path = folder/"attempts"/key
    path.mkdir(parents=True, exist_ok=False)
    start = dict(session=day, slot=slot, manager=name, started=f.now(), previous=head)
    try:
        result = process(path, name, deepcopy(state), prior, start, offer)
    except Exception as exc:
        if not (path/"start.json").exists():
            f.write_once(path/"gap.json", dict(at=f.now(), session=day, slot=slot, error=str(exc)[:300]))
            target = folder/"gaps"/(key+"-"+f.digest(f.files(path))[:12])
            target.parent.mkdir(exist_ok=True)
            path.rename(target)
        raise
    if slot == CLOSE:
        f.model.publish(path/"start.json", start)
    f.write_once(path/"result.json", result)
    seal = dict(previous=head, hashes=f.files(path))
    f.write_once(path/"seal.json", seal)
    dest = folder/"sessions"/key
    dest.parent.mkdir(exist_ok=True)
    path.rename(dest)
    return f.digest(seal), result["accounts"][name]


def tick(folder, name, row, state, prior, note, offer):
    slot = slot_at(f.now())
    if not slot or slot[0] < note["first"]:
        return "outside_window"
    day, tag = slot
    if row["slots"] and row["slots"][-1] >= day+"-"+tag:
        return "already_recorded"
    head = row["head"]
    # Make up missing mechanical closes. Never manufacture a missed opinion.
    outstanding = f.next_session(state["history"][-1]["session"])
    while outstanding < day:
        head, state = append(folder, name, state, prior, head, outstanding, CLOSE, offer)
        outstanding = f.next_session(outstanding)
    append(folder, name, state, prior, head, day, tag, offer)
    return "recorded"
