"""Paper Arena 013. Independent reviews, prospective simulation only."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
import fcntl
import json
from pathlib import Path

import arena_average as average
import arena_book as book
import arena_market as market
import arena_intraday as intraday
from arena_market import f, require, PASSIVE
from arena_managers import MODELS, OPUS_56_FIRST, decode, models_on, offer, question, receipt

ROOT = f.ROOT / "arena-013"
stamp = f.stamp


def bounds(session):
    times = f.session_times(session)
    day = f.next_session(session)
    return stamp(times["decision_time_utc"]), stamp(f.session_times(day)["market_open_utc"])


def review_session(now):
    local = stamp(now).astimezone(f.NY)
    # The evening window extends until 05:00 Eastern if a host wakes late.
    session = (local - timedelta(hours=5)).date()
    day = session.isoformat()
    if f.sessions(day, (session+timedelta(days=1)).isoformat()) and bounds(day)[0] <= stamp(now) < bounds(day)[1]:
        return day
    return None


# Immutable dependency identities for replay of the original, combined ledger.
# None of those external studies, libraries or source files are loaded at runtime.
ARCHIVED_SOURCES = {
    "arena_astra.py": "6d010be3fa4da0aa804e84540c7dac0d37e2d637e4fcce34db8e7c84bb9913bc",
    "arena_average.py": "e461210c0339a043bb86799ad8253aea55ccacc775cad6def4a4aff3c7133786",
    "arena_book.py": "2812a85ec006db7db93906095d07082fd5f1a777a3f3456d5b2ce410b46aa5af",
    "arena_managers.py": "be2073b3aefb318867f1d19800f6b06baaba449e8a9e7033b803782157233688",
    "arena_market.py": "c34afd9e8a6b4ff91c4bea62ed52b0ff97def583973bc82de880ca2568b5bd65",
    "astra_host.py": "3f60578826b4e3840be619b4141f38cd3e9500d6db6ddf936e31b09d7f90f62f",
    "client.py": "0b1a4a48e5409ffede5fea3812bd7d886bccc006ad1ea845e06b993bc53dd0f5",
    "opus.py": "c03532503a085f3ee37da2901bfa9c2a49348c582abe04eac13de4e7c3ecd4a6",
    "paper_arena.py": "c7cf612a72d9fc51a8bfc2646f41af1ed97bb7a02af5dce0af823e0645b1a322",
    "paper_forward.py": "f282b6df986ad80612c94a82a81fe0fb09d760fe9d2d99669dc2e77debb18b4b",
    "paper_pilot_engine.py": "27a4de7817d2ce3ea1b1caeb712fd79d8b4ba000d33ab8a910ab644889e694b9",
    "qualify_replay_data.py": "36caef9837d35136cfa2fb0d198d1f4ba2fbb769dcbd02d1d2461ec233383e84",
}


def registration(first):
    paths = [Path(__file__)]
    paths.extend(Path(__file__).with_name(name+".py") for name in
                 ("arena_managers", "arena_market", "arena_book", "arena_astra", "arena_average",
                  "arena_runtime", "arena_receipts", "arena_opus", "arena_intraday", "arena_quotes",
                  "arena_entries", "arena_research"))
    paths.append(Path(__file__).with_name("arena_quant.Dockerfile"))
    return dict(study="arena-013", first=first, models=models_on(first), rules=book.RULES, passive=PASSIVE,
                scope="managers", source={p.name: f.checksum(p) for p in paths},
                universe="Open US exchange-listed equities", horizon="3–5 years",
                outcome="Change in marked equity after costs versus SPY and QQQ from the same start")


# This amendment only changes how Astra's CLI output is retained and checked.
# The positions, mandate, execution rules, and both portfolio chains stay intact.
ASTRA_TRANSPORT = "astra-transport.json"
BEFORE_CAPTURE = {
    "paper_arena.py": "724f9da50980bdc0d22b74057c4851f0bc2d6286a22cdba6cbd24d9dd829a645",
    "arena_managers.py": "d4e71bf3125efcf32440a5bef6e11cf44b769c05da6686356060dac9db87103c",
    "arena_astra.py": "5eb144b6c1dd661cd6b48af24aead425c988e4c7d055b066c569d489186520fc",
}


RESEARCH_TOOLS = "research-tools.json"
BEFORE_RESEARCH = {
    "paper_arena.py": "2ad81eb4c3503013c95207bbfa384bdb16475a803e0cc1238350fa048eeebc1b",
    "arena_managers.py": "b7910601d0aa3ab4086700af6f6340547d5c94dd73dd9acdd474bffbf2d3e29a",
    "arena_intraday.py": "20d45ec9e3115cc168267fc0e62e1b70f34c2279ddd449156ec6307be2577f82",
    "arena_astra.py": "fd28003e5866865bdc3bddcd455a2e929e0662e00155316c9d8414801e20bb4e",
    "arena_opus.py": "339eeb89c44744066d9154b0d1cbea52b9966bd81424fac580b4da692de92e50",
}


OPUS_56 = "opus-56.json"
BEFORE_OPUS_56 = {
    "paper_arena.py": "65fa5420fee5c98a40af3de6811eca10f0da23a91cefbb2226890984ee6a9fd6",
    "arena_managers.py": "44d5b146addaef46c4c30700df517c4c4f919c46a2869b288d3e757298ae1a36",
    "arena_opus.py": "a90677efb31af78619c5f7aab8f8a771d929e40d11879c3130d12dd9aa2292a1",
}


REVIEW_QUOTES = "review-quotes.json"
BEFORE_REVIEW_QUOTES = {
    "paper_arena.py": "85c89bbae2a12eeae24dbb9f6b3301cae81404e42cc4cbb3261414936fbcb05b",
    "arena_quotes.py": "5de9a04449c7aa8ad80bc45cc8eefa5101396d0e782e04804f6c421f4df3ed81",
    "arena_intraday.py": "54a12e533dd18baf26f0c505644071fd067731e00af5fb8d789edf1274a21488",
    "arena_managers.py": "06407d80fb0560fe5bb8a7b9cf97730501478b9cab23439508a29b24e782b672",
}


def check_opus_window(change):
    # Both decision windows must have ended. The mechanical closing mark
    # can still run on its normal schedule after this switch.
    require(change["effective"] == OPUS_56_FIRST
            and change["after"] in ("2026-12-23-1430", "2026-12-23-close")
            and stamp(f.session_times("2026-12-23")["market_close_utc"]) <= stamp(change["at"])
            < stamp(f.session_times(OPUS_56_FIRST)["market_open_utc"]),
            "Register Opus 5.6 after the December 23 close and before the December 24 opening")


def pre_research(protocol):
    source = {**protocol["source"], **BEFORE_RESEARCH}
    source.pop("arena_research.py", None)
    source.pop("arena_quant.Dockerfile", None)
    return dict(protocol, source=source)


def transport_protocol(protocol, origin, installing, filename=ASTRA_TRANSPORT):
    """Verify each prospective research change against the exact prior protocol."""
    path = ROOT / filename
    if not installing and not path.exists():
        if filename == OPUS_56 and (ROOT/RESEARCH_TOOLS).exists():
            raise ValueError("Missing Opus 5.6 registration")
        return protocol, None
    require(not installing or not path.exists(), "Transport already registered")
    if filename == REVIEW_QUOTES:
        # The original manifest predates the model upgrade. Keep the upgraded
        # model in the new receipt and in the check against its predecessor.
        protocol = dict(protocol, models=models_on(OPUS_56_FIRST))
        prior = dict(protocol, source={**protocol["source"], **BEFORE_REVIEW_QUOTES})
        predecessor, label = OPUS_56, "review quotes"
    elif filename == OPUS_56:
        require(protocol["first"] < OPUS_56_FIRST, "Opus 5.6 already active at registration")
        prior = dict(protocol, source={**protocol["source"], **BEFORE_OPUS_56}, models=MODELS)
        protocol = dict(protocol, models=models_on(OPUS_56_FIRST))
        predecessor, label = RESEARCH_TOOLS, "Opus 5.6"
    elif filename == RESEARCH_TOOLS:
        prior = pre_research(protocol)
        predecessor, label = ASTRA_TRANSPORT, "research tools"
    else:
        prior = dict(protocol, source={**protocol["source"], **BEFORE_CAPTURE})
        predecessor, label = intraday.AMENDMENT, "Astra transport"
    require(f.model.load(ROOT/predecessor)["protocol"] == prior, "Unrecognized sources before "+label)
    if installing:
        return prior, None
    receipt = f.model.load(path)
    require(receipt["protocol"] == protocol and set(receipt["heads"]) == set(MODELS)
            and receipt["previous"] == f.digest(dict(previous=origin, heads=receipt["heads"])),
            "Changed "+label+" registration")
    if filename == OPUS_56:
        check_opus_window(receipt)
    else:
        require(receipt["after"] == receipt["through"]+"-close"
                and stamp(receipt["at"]) >= stamp(f.session_times(receipt["through"])["decision_time_utc"]),
                "Changed "+label+" registration")
    if filename == REVIEW_QUOTES:
        require(receipt["policy"] == intraday.QUOTE_POLICY
                and receipt["effective"] == f.next_session(receipt["through"]),
                "Changed review quote policy or effective date")
    return prior, receipt


def activate_transport(protocol, origin, rows, expected, filename=ASTRA_TRANSPORT):
    heads = {k:r["head"] for k,r in rows.items()}
    require(all(not (r.get("blocked") or r.get("gap") or r.get("unavailable")) for r in rows.values())
            and expected == f.digest(dict(previous=origin, heads=heads)) == f.read(ROOT/"dashboard.json")["head"],
            "Expected both verified portfolio heads for the research update")
    if filename == OPUS_56:
        after = rows["astra"].get("as_of")
        require(all(r.get("as_of") == after for r in rows.values()), "Expected matching Arena slots")
        change = dict(protocol=dict(protocol, models=models_on(OPUS_56_FIRST)), previous=expected,
                      heads=heads, effective=OPUS_56_FIRST, after=after, at=f.now())
        check_opus_window(change)
        for name, row in rows.items():
            check_transport_boundary(name, row, change)
    else:
        day = rows["astra"]["through"]
        require(day and all(r["through"] == day and r.get("as_of") == day+"-close" for r in rows.values()),
                "Register the research update after both closing marks")
        change = dict(protocol=protocol, previous=expected, heads=heads, through=day, after=day+"-close", at=f.now())
        if filename == REVIEW_QUOTES:
            change.update(protocol=dict(protocol, models=models_on(OPUS_56_FIRST)),
                          policy=intraday.QUOTE_POLICY, effective=f.next_session(day))
            for name, row in rows.items():
                check_transport_boundary(name, row, change)
    f.model.publish(ROOT/filename, change)
    return transport_protocol(protocol, origin, False, filename)[1]


def check_transport_boundary(name, row, change):
    # Verify each branch against its own anchor. No sibling files are read.
    path = ROOT/"portfolios"/name/"sessions"
    boundary = change["after"]
    require(boundary in row["slots"] and
            f.digest(f.read(path/boundary/"seal.json")) == change["heads"][name] and
            stamp(f.model.load(path/boundary/"start.json")["started"]) <= stamp(change["at"]),
            "Research update boundary does not match the sealed portfolio")


def at_open_policy(policy):
    # Frozen identities at the final next-open review. Current code is pinned
    # separately by the prospective intraday receipt.
    sources = pre_research(policy)["source"]
    del sources["arena_entries.py"]
    del sources["arena_intraday.py"], sources["arena_quotes.py"]
    sources.update({
        "arena_astra.py": BEFORE_CAPTURE["arena_astra.py"],
        "paper_arena.py": "eb7a669c32cb13348a8af307586f2db2edcda9ccef7458d19af234f66ab8fb15",
        "arena_book.py": "4dc5a55da44d20cc3269255e03fdef7b651e164de5393c02732a9817826e8481",
        "arena_managers.py": "50c81f387ac76c3acf6681d430d3223ede2dc1e623fbb22e0bef84c7e620be75",
    })
    return dict(policy, source=sources)


def previous_policy(policy):
    # Exact versions in the signed-off combined manager protocol. Keep the original
    # evidence verifiable even though new reviews use independent files and clocks.
    sources = at_open_policy(policy)["source"]
    sources["paper_arena.py"] = "6b60451945c805257587c1905dbb8a08c10c88c7afe128e469d6b146ff137ed5"
    sources["arena_market.py"] = "6e34a5f9867028206e7e7e6a3fad4c14db6986b1c7632db6ab6337e7b006ee3d"
    return dict(policy, source=sources)


def original_registration(first):
    current = registration(first)
    del current["scope"]
    return dict(current, source=ARCHIVED_SOURCES)


def mark(path, states, session, record):
    anchor = next(iter(states.values()))["last_session"]
    days = f.sessions(anchor or session, f.next_session(session))
    combined = set(states) == set(MODELS) | set(PASSIVE)
    require(combined or set(states) <= set(MODELS), "Unexpected Arena accounts")
    pending = {o["symbol"] for state in states.values() for o in state["pending"]}
    held = {s for state in states.values() for s in state["positions"]}
    symbols = pending | held
    if combined:  # Exact replay of sealed jobs from before the separation.
        symbols.update(PASSIVE.values())
    else:
        require(not symbols.intersection(PASSIVE.values()), "Index in manager account")
    quotes = market.prices(path/"prices", symbols, days, record, anchor=None if combined else anchor,
                           marks_only=() if combined else held - pending)
    books = {k: book.advance(v, quotes, days) for k, v in states.items()}
    return books, {s: quotes[s][session]["close"] for s in PASSIVE.values()} if combined else None


def prepare(session, at, head, states, memory, benchmarks, directory):
    earliest, deadline = bounds(session)
    require(earliest <= stamp(at) < deadline and review_session(at) == session, "Invalid review time")
    day = f.next_session(session)
    public = dict(session=session, as_of=at)
    if benchmarks is not None:
        public["reference_closes"] = benchmarks
        for key, symbol in PASSIVE.items():
            book.benchmark(states[key], symbol, benchmarks[symbol], at)
    jobs = {k: question(k, day, public, states[k], book.RULES, memory.get(k)) for k in MODELS if k in states}
    start = dict(day=day, session=session, at=at, previous=head, directory=f.digest(directory),
                 jobs={k: f.model.digest(v) for k,v in jobs.items()})
    if benchmarks is not None:
        start["passive"] = {k: states[k]["pending"] for k in PASSIVE}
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
    require(set(outcomes) == set(jobs) == set(states).intersection(MODELS), "Missing outcome")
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


def tick(reg, head, states, memory, last, *, folder=None):
    folder = ROOT if folder is None else folder
    session = review_session(f.now())
    if not session or session < reg["first"]:
        return "outside_window"
    if last and session <= last:
        return "already_recorded"
    day = f.next_session(session)
    path = folder / "attempts" / day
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
        f.write_once(path/"gap.json", dict(at=f.now(), session=session, error=str(exc)[:350]))
        dest = folder/"gaps"/(day + "-" + f.digest(f.files(path))[:12])
        dest.parent.mkdir(exist_ok=True)
        path.rename(dest)
        raise
    f.model.publish(path/"start.json", start)
    require(stamp(f.now()) < bounds(session)[1], "Late opening instruction")
    # Each live branch has one manager. The legacy launch fixture also supports a joint day.
    outcomes = {k: attempt(path, start, job, dict(marked[k], pending=[]), listed)
                for k, job in jobs.items()}
    f.write_once(path/"outcomes.json", outcomes)
    result = resolve(path, start, marked, jobs, listed, outcomes, memory)
    f.write_once(path/"result.json", result)
    f.write_once(path/"seal.json", dict(previous=head, hashes=f.files(path)))
    dest = folder/"days"/day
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



def read_day(reg, path, head, states, memory, last_review):
    seal = f.read(path / "seal.json")
    require(seal == dict(previous=head, hashes=f.files(path)), "Changed Arena seal " + path.name)
    start = f.model.load(path/"start.json")
    session = start["session"]
    require(session >= reg["first"] and f.next_session(session) == path.name
            and (not last_review or session > last_review), "Review sequence mismatch")
    marked, benchmarks = mark(path, states, session, False)
    directory = f.read(path/"listings.json")
    listed = market.listings(directory, session, start["at"])
    inputs, jobs = prepare(session, start["at"], head, marked, memory, benchmarks, directory)
    require(start == inputs, "Changed decision inputs")
    expected = resolve(path, inputs, marked, jobs, listed, f.read(path/"outcomes.json"), memory)
    require(expected == f.read(path/"result.json"), "Research or portfolio replay mismatch")
    head, states = f.digest(seal), expected["accounts"]
    return head, states, start, jobs, listed


def replay(reg, command="verify", expected_head=None):
    active = registration(reg["first"])
    standalone = reg.get("scope") == "managers"
    link = ROOT / "independent.json"
    transition = f.model.load(link) if link.exists() else None
    if transition:
        require(not standalone and transition["protocol"] in (active, previous_policy(active)),
                "Changed independent Arena protocol")
    current = active if standalone else original_registration(reg["first"])
    prior = average.prior_protocol(current)
    upgraded = reg == launch_protocol(prior)
    base = prior if upgraded else current
    legacy = reg != base
    repairing = command in ("repair-opus", "repair-both")
    issuing = command == "assume-dec17"
    require((not standalone or reg == active) and reg == (launch_protocol(base) if legacy else base)
            and (legacy or not repairing) and (upgraded or not issuing), "Changed Arena protocol")
    require(not upgraded or issuing or (ROOT/average.FOLDER).exists(), "Missing average correction")
    require(upgraded or not (ROOT/average.FOLDER).exists(), "Unexpected average correction")
    require(not legacy or repairing or (ROOT/"launch-receipt").exists(), "Missing launch correction")
    require(not any((ROOT/"attempts").glob("*")), "Unsealed Arena attempt. Preserve for inspection.")
    head = f.digest(reg)
    states = {k: book.empty() for k in (MODELS if standalone else (*MODELS, *PASSIVE))}
    transitioned = False
    memory, days = {}, []
    last_review = None
    for path in sorted((ROOT/"days").glob("*")):
        head, states, start, jobs, listed = read_day(reg, path, head, states, memory, last_review)
        last_review = start["session"]
        if legacy and not days:
            head, states = launch_amendment(path, start, head, states, jobs, listed, memory, base, command)
        if upgraded and path.name == average.DAY:
            if issuing:
                require(expected_head == head == f.read(ROOT/"dashboard.json")["head"],
                        "Expected the last verified pre-correction head")
            head, states = average.continuation(ROOT, head, current, states, memory, start,
                                                jobs["astra"], listed, issue=issuing)
        days.append(path.name)
        if transition and path.name == transition["after"]:
            require(head == transition["previous"] and states["astra"]["last_session"] == transition["through"],
                    "Independent protocol does not follow the verified ledger")
            head = f.digest(transition)
            states = {k: states[k] for k in MODELS}
            transitioned = True
    require(not transition or transitioned, "Missing independent protocol boundary")
    require(not legacy or days, "Missing initial failed receipt")
    require(not upgraded or average.DAY in days, "No original average correction review")
    return head, states, memory, days


def branch_history(name, spec, origin, initial, prior, old_days, last):
    """Recompute only this manager's decisions. Nothing in a sibling's folder is read."""
    folder = ROOT/"portfolios"/name
    head = f.digest(dict(previous=origin, manager=name))
    states = {name: initial}
    memory = {name: prior} if prior else {}
    days = []
    for path in sorted((folder/"days").glob("*")):
        head, states, start, _, _ = read_day(spec, path, head, states, memory, last)
        last = start["session"]
        days.append(path.name)
    all_days = old_days + days
    due = f.sessions(spec["first"], all_days[-1]) if all_days else []
    summary = dict(head=head, days=days, through=states[name]["last_session"], last_review=last,
                   missed=[d for d in due if f.next_session(d) not in all_days])
    if days:
        manager = f.read(folder/"days"/days[-1]/"result.json")["managers"][name]
        summary["review"] = manager["status"]
    elif old_days:
        path = ROOT/"days"/old_days[-1]
        if len(old_days) == 1 and (ROOT/"launch-receipt").exists():
            path = ROOT/"launch-receipt"
        summary["review"] = f.read(path/"result.json")["managers"][name]["status"]
        if name == "astra" and old_days[-1] == average.DAY and (ROOT/average.FOLDER).is_dir():
            summary["review"] = "assumed"
    if any((folder/"attempts").glob("*")):
        summary["blocked"] = "Unsealed attempt. Preserve for inspection."
    gaps = sorted((folder/"gaps").glob("*/gap.json"), key=lambda p: f.read(p)["at"])
    if gaps:
        gap = f.read(gaps[-1])
        if not last or gap["session"] > last:
            summary["gap"] = gap["session"]
            if "slot" in gap:
                summary["gap_slot"] = gap["slot"]
    return summary, states, memory


def publish_branches(parent, origin, old_days, summaries):
    heads = {k: v["head"] for k, v in summaries.items()}
    head = f.digest(dict(previous=origin, heads=heads))
    common_misses = sorted(set.intersection(*(set(v["missed"]) for v in summaries.values())))
    projection = dict(head=head, verified=f.now(), days=old_days, missed=common_misses,
                      parent=parent, portfolios=summaries)
    f.snapshot(ROOT/"dashboard.json", projection)
    return projection


def run_portfolios(command, reg, parent, initial, prior, old_days, link, manager, expected_head=None):
    protocol = registration(reg["first"])
    switching = command == "intraday"
    active = (ROOT/"intraday.json").exists()
    amending = command == "entry-policy"
    require(active or not (amending or (ROOT/intraday.AMENDMENT).exists()), "Missing intraday registration")
    require(not (switching and active), "Intraday trading already active")
    allowed = (protocol, at_open_policy(protocol)) if switching or active else (protocol,)
    require(link["previous"] == parent and link["protocol"] in allowed
            and link["after"] == (old_days[-1] if old_days else None), "Changed portfolio protocol or parent")
    origin = f.digest(link)
    last = f.read(ROOT/"days"/old_days[-1]/"result.json")["session"] if old_days else None
    summary, states, memory, status = {}, {}, {}, {}
    prev = ROOT/"dashboard.json"
    published = f.read(prev).get("portfolios", {}) if prev.exists() else {}

    installing = command == "astra-transport"
    adding_tools = command == "research-tools"
    upgrading = command == "opus-56"
    pricing = command == "review-quotes"
    before_pricing, quote_change = transport_protocol(protocol, origin, pricing, REVIEW_QUOTES)
    research_protocol, opus = transport_protocol(before_pricing, origin, upgrading, OPUS_56)
    require(not (pricing or quote_change) or opus, "Missing predecessor for review quotes")
    previous, tools = transport_protocol(research_protocol, origin, adding_tools, RESEARCH_TOOLS)
    require(not (upgrading or opus) or (active and tools), "Missing Arena research registration")
    registered, transport = transport_protocol(previous, origin, installing)
    note = intraday.registration(ROOT, registered, origin, amending=amending) if active else None
    require(active or not any("slots" in v for v in published.values()), "Missing intraday receipt")

    def verify(name):
        try:
            row, account, history = branch_history(name, reg, origin, initial[name], prior.get(name), old_days, last)
            prior_days = published.get(name, {}).get("days", [])
            require(row["days"][:len(prior_days)] == prior_days, "Previously published decision missing")
            if note:
                intraday.replay(ROOT/"portfolios"/name, name, row, account, history, note,
                                published.get(name, {}),
                                quotes_from=quote_change["effective"] if quote_change else None)
                for change in (transport, tools, opus, quote_change):
                    if change:
                        check_transport_boundary(name, row, change)
            summary[name], states[name], memory[name] = row, account, history
        except Exception as exc:
            # Preserve the last published commitment. The affected book is withheld.
            summary[name] = dict(published.get(name, dict(head=None, days=[], missed=[], through=None)),
                                 blocked=str(exc)[:250], unavailable=True)

    for k in MODELS:
        verify(k)
    if pricing or upgrading or adding_tools or installing:
        if pricing:
            quote_change = activate_transport(protocol, origin, summary, expected_head, REVIEW_QUOTES)
        elif upgrading:
            opus = activate_transport(protocol, origin, summary, expected_head, OPUS_56)
        elif adding_tools:
            tools = activate_transport(protocol, origin, summary, expected_head, RESEARCH_TOOLS)
        else:
            transport = activate_transport(protocol, origin, summary, expected_head)
        for k in MODELS:
            verify(k)
    if switching or amending:
        if switching:
            note = intraday.activate(ROOT, protocol, origin, summary, expected_head)
        else:
            note = intraday.activate_entries(ROOT, protocol, origin, summary, expected_head)
        for k in MODELS:
            verify(k)
    if command == "tick":
        with ThreadPoolExecutor(max_workers=len(MODELS)) as pool:
            tasks = {}
            for k, row in summary.items():
                if row.get("blocked") or (manager and manager != k):
                    continue
                folder = ROOT/"portfolios"/k
                if note:
                    task = pool.submit(intraday.tick, folder, k, row, states[k][k], memory[k].get(k), note, offer)
                else:
                    task = pool.submit(tick, reg, row["head"], states[k], memory[k], row["last_review"], folder=folder)
                tasks[task] = k
            for task in as_completed(tasks):
                name = tasks[task]
                try:
                    status[name] = task.result()
                except Exception as exc:
                    status[name] = "failed"
                    failure = str(exc)[:250]
                verify(name)
                if status[name] == "failed":
                    summary[name]["error"] = failure
                # The faster peer is visible even while the other is researching.
                publish_branches(parent, origin, old_days, summary)
    projection = publish_branches(parent, origin, old_days, summary)
    head = projection["head"]
    through = min((r["through"] for r in summary.values() if r["through"] and not r.get("unavailable")),
                  default=None)
    comparisons = {}
    if through:
        try:
            import arena_indexes
            days = sorted(set(old_days).union(*(r["days"] for r in summary.values() if not r.get("unavailable"))))
            closing = not note or intraday.slot_at(f.now()) == (through, intraday.CLOSE)
            comparisons = arena_indexes.update(ROOT, head, days, through,
                                               fetch=command == "indexes" or (command == "tick" and closing))
        except Exception as exc:
            comparisons = {"unavailable": str(exc)[:180]}
    result = {"register":"registered", "isolate":"isolated", "intraday":"activated",
              "entry-policy":"activated", "astra-transport":"activated", "research-tools":"activated",
              "opus-56":"activated", "review-quotes":"activated"}.get(command, "verified")
    if command == "tick":
        result = "recorded" if "recorded" in status.values() else next(iter(status.values()), "blocked")
    if any(r.get("gap") or r.get("blocked") or r.get("error") for r in summary.values()):
        result = "partial"
    return dict(status=result, head=head, first_close=reg["first"], through=through,
                intraday=dict(intraday.POLICY, **intraday.QUOTE_POLICY) if note else None, astra_transport_amended=bool(transport),
                research_tools=bool(tools or link["protocol"] == protocol),
                opus_56_effective=opus["effective"] if opus else None,
                review_quotes_effective=quote_change["effective"] if quote_change else None,
                models=models_on(stamp(f.now()).astimezone(f.NY).date().isoformat()),
                next_open=f.next_session(through) if through else None, missed=projection["missed"],
                accounts={k:dict(equity=f.equity(v[k]), pending=len(v[k]["pending"]))
                          for k,v in states.items() if not summary[k].get("unavailable")},
                reviews={k:("blocked" if r.get("blocked") else "data_gap" if r.get("gap")
                            else r.get("review")) for k,r in summary.items()},
                portfolios=summary, actions=status, benchmarks=comparisons)


PORTFOLIO_UPDATES = ("intraday", "entry-policy", "astra-transport", "research-tools", "opus-56", "review-quotes")
UPDATES = ("assume-dec17", "separate", "isolate", *PORTFOLIO_UPDATES)


def run(command, expected_head=None, manager=None):
    manifest = ROOT / "manifest.json"
    session = review_session(f.now())
    if command == "preview":
        return dict(status="preview", registered=manifest.exists(),
                    models=models_on(stamp(f.now()).astimezone(f.NY).date().isoformat()),
                    intraday=dict(intraday.POLICY, **intraday.QUOTE_POLICY) if (ROOT/"intraday.json").exists() else None,
                    window=intraday.slot_at(f.now()) if (ROOT/"intraday.json").exists() else None,
                    eligible_close=None if (ROOT/"intraday.json").exists() else session,
                    rules=book.RULES, benchmarks=PASSIVE)
    link = ROOT/"portfolios.json"
    if command == "register":
        require(not link.exists() and not (ROOT/"portfolios").exists() and not manifest.exists() and not (ROOT/"days").exists()
                and not (ROOT/"attempts").exists(), "Existing registration or receipts")
        local = stamp(f.now()).astimezone(f.NY).date()
        first = session or f.next_session((local-timedelta(days=1)).isoformat())
        f.write_once(manifest, registration(first))
    reg = f.read(manifest)
    require(link.exists() or command not in PORTFOLIO_UPDATES, "Individual portfolios required")
    if link.exists():
        require(command in ("verify", "indexes", "tick", *PORTFOLIO_UPDATES), "Individual portfolios are already active")
    elif (ROOT/"portfolios").exists() or (command == "tick" and manager):
        raise ValueError("Missing individual portfolio protocol")
    if command in ("repair-opus", "repair-both", "assume-dec17"):
        replay(reg, command, expected_head)
    head, states, memory, days = replay(reg)
    if command in ("isolate", "register"):
        if command == "isolate":
            require(days and set(states) == set(MODELS) and
                    expected_head == head == f.read(ROOT/"dashboard.json")["head"], "Expected verified manager head")
        f.model.publish(link, dict(protocol=registration(reg["first"]), previous=head,
                                   after=days[-1] if days else None, at=f.now()))
    if link.exists():
        return run_portfolios(command, reg, head, states, memory, days, f.model.load(link), manager, expected_head)
    status = "verified"
    if command == "separate":
        require(days and set(states) == set(MODELS) | set(PASSIVE) and not (ROOT/"independent.json").exists(),
                "Expected an existing combined ledger")
        require(expected_head == head == f.read(ROOT/"dashboard.json")["head"], "Expected the last verified head")
        receipt = dict(protocol=registration(reg["first"]), previous=head, after=days[-1],
                       through=states["astra"]["last_session"], at=f.now())
        f.model.publish(ROOT/"independent.json", receipt)
        head, states, memory, days = replay(reg)
        status = "separated"
    if command == "tick":
        require(not (ROOT/"independent.json").exists() or
                f.model.load(ROOT/"independent.json")["protocol"] == registration(reg["first"]),
                "Activate the individual ledgers before continuing")
        require(set(states) == set(MODELS), "Separate the old combined ledger before the next review")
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
                    missed=[d for d in expected if f.next_session(d) not in days])
    # Publish managers first. No comparison file, URL or import is required to do so.
    f.snapshot(ROOT/"dashboard.json", snapshot)
    comparisons = {}
    if days and set(states) == set(MODELS):
        try:
            import arena_indexes
            comparisons = arena_indexes.update(ROOT, head, days, through, fetch=command in ("tick", "indexes"))
        except Exception as exc:
            comparisons = {"unavailable": str(exc)[:180]}
    reviews = {k: v["status"] for k,v in f.read(source/"result.json")["managers"].items()} if last else {}
    if last == average.DAY and (ROOT/average.FOLDER).is_dir():
        reviews["astra"] = "assumed"
    return dict(status=status, first_close=reg["first"], next_open=f.next_session(through) if through else None, head=head,
                missed=snapshot["missed"], through=through,
                accounts={k: dict(equity=f.equity(v), pending=len(v["pending"])) for k,v in states.items()},
                reviews=reviews, benchmarks=comparisons)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["preview", "register", "verify", "tick", "repair-opus", "repair-both",
                                            "indexes", *UPDATES])
    parser.add_argument("--manager", choices=tuple(MODELS), help="Only tick the specified manager")
    parser.add_argument("--expected-head", help="Required for a one-time protocol change")
    args = parser.parse_args()
    command = args.command
    if bool(args.expected_head) != (command in UPDATES):
        parser.error("--expected-head is required only for protocol changes")
    if args.manager and command != "tick":
        parser.error("--manager is for tick only")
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
        print(json.dumps(run(command, args.expected_head, args.manager)))


if __name__ == "__main__":
    main()
