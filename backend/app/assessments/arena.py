"""Read the verified Arena ledger and rebase comparable books to its first closing mark."""
import hashlib
import json
from math import isfinite
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "config/research/paper"

MANAGERS = ("astra", "opus")
BOOKS = (*MANAGERS, "spy", "qqq")
ERRORS = (OSError, ValueError, TypeError, KeyError, IndexError, ArithmeticError, AttributeError)


def check(test):
    if not test:
        raise ValueError("Inconsistent paper snapshot")


def read(path: Path):
    return json.loads(path.read_bytes())


def digest(value, *, ascii_only=False):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=ascii_only, allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def sealed(path: Path, seal):
    data = (path / "result.json").read_bytes()
    check(hashlib.sha256(data).hexdigest() == seal["hashes"]["result.json"])
    return json.loads(data)


def load_days(folder, reg):
    """Validate the verified head and link each published review to the registered policy."""
    verification = read(folder / "dashboard.json")
    check(verification["verified"])
    days = sorted(p.name for p in (folder/"days").glob("*"))
    check(days == verification["days"])
    head, records = digest(reg), []
    separate = reg.get("scope") == "managers"
    transition = None
    if (folder/"independent.json").exists():
        envelope = read(folder/"independent.json")
        transition = envelope["record"]
        check(not separate and digest(transition, ascii_only=True) == envelope["digest"]
              and transition["protocol"]["scope"] == "managers" and transition["after"] in days
              and all(transition["protocol"][k] == reg[k] for k in ("first", "study", "models", "rules")))
    for day in days:
        path = folder / "days" / day
        seal = read(path / "seal.json")
        check(seal["previous"] == head)
        result = sealed(path, seal)
        check(reg["first"] <= result["session"] < day and result["day"] == day
              and set(result["managers"]) == set(MANAGERS)
              and set(result["accounts"]) == set(MANAGERS if separate else BOOKS))
        head = digest(seal)
        amendment = folder / "launch-receipt"
        if not records and amendment.exists():
            seal = read(amendment / "seal.json")
            check(seal["previous"] == head and all(result["managers"][k]["status"] == "failed" for k in MANAGERS))
            revised = sealed(amendment, seal)
            note = revised["launch_correction"]
            check(set(note) == {"at", "astra_recovery"} and type(note["astra_recovery"]) is bool
                  and revised["managers"]["opus"]["status"] == "accepted"
                  and all(revised[k] == result[k] for k in ("day", "session", "eligible"))
                  and all(revised["accounts"][k] == result["accounts"][k] for k in ("spy","qqq"))
                  and set(revised["managers"]) == set(MANAGERS) and set(revised["accounts"]) == set(BOOKS))
            head, result = digest(seal), revised
        correction = folder / "dec17-average"
        if day == "2026-12-17" and correction.exists():
            seal = read(correction/"seal.json")
            check(seal["previous"] == head and result["session"] == "2026-12-16"
                  and result["managers"]["astra"]["status"] == "failed")
            amended = sealed(correction, seal)
            note, accounts, analyst = (amended[k] for k in ("average_execution", "accounts", "astra"))
            check(note["method"] == "session_average" and note["minutes"] == 390 and note["session"] == day
                  and note["original_error"] == "Malformed citation" and analyst["status"] == "assumed"
                  and set(accounts) == set(BOOKS) and len(analyst["checks"]) == 10)
            for k in BOOKS:
                check(accounts[k]["history"][:-1] == result["accounts"][k]["history"]
                      and accounts[k]["last_session"] == accounts[k]["history"][-1]["session"] == day
                      and not accounts[k]["pending"])
            fills = [e for e in accounts["astra"]["events"] if e.get("method") == "session_average"]
            check(len(fills) == 10 and all(e["session"] == day and e["kind"] == "buy_fill" for e in fills)
                  and [(e["symbol"],e["quantity"],e["price"]) for e in fills] ==
                      [(c["symbol"],c["quantity"],c["price"]) for c in analyst["checks"]])
            # A new close, but no extra model review. Keep the original decision date.
            result = dict(result, accounts=accounts, marked_through=day,
                          managers=dict(result["managers"], astra=analyst),
                          average_execution={k:note[k] for k in ("session", "recorded_at", "minutes", "original_error")})
            head = digest(seal)
        if transition and day == transition["after"]:
            check(head == transition["previous"]
                  and transition["through"] == result.get("marked_through", result["session"]))
            head, separate = digest(transition), True
            result = dict(result, accounts={k:result["accounts"][k] for k in MANAGERS})
        records.append(result)
    check(head == (verification["parent"] if "portfolios" in verification else verification["head"]))
    return verification, records


def measure(account, dates, historical=False):
    """Recompute every statistic over the same window. The anchor earns no return."""
    rows = [r for r in account["history"] if dates[0] <= r["session"] <= dates[-1]]
    check([r["session"] for r in rows] == dates and (historical or account["last_session"] == dates[-1]))
    start = peak = rows[0]["equity"]
    drawdown = 0.
    for row in rows:
        check(isfinite(row["equity"]) and row["equity"] > 0)
        peak = max(peak, row["equity"])
        drawdown = max(drawdown, 1 - row["equity"] / peak)
    equity = rows[-1]["equity"]
    positions = account["positions"]
    check(historical or abs(account["cash"] + sum(p["quantity"] * p["last_close"] for p in positions.values())
              - equity) < .011)
    fills = [e for e in account["events"] if dates[0] < e["session"] <= dates[-1]
             and e["kind"] in ("buy_fill", "sell_fill")]
    n = len(rows) - 1
    return dict(start=start, equity=equity, net=round(equity - start, 2), cash=rows[-1]["cash"],
                returns=equity/start - 1 if n else None, drawdown=drawdown if n else None,
                exposure=sum(r["gross_fraction"] for r in rows[1:])/n if n else None,
                turnover=(sum(e["quantity"] * e["price"] for e in fills)
                          / (sum(r["equity"] for r in rows[1:])/n)) if n else None,
                fills=len(fills), holdings=[] if historical else sorted(positions),
                curve=[r["equity"]/start - 1 for r in rows])


def controls(root, paper, latest, dates):
    """One unavailable companion must never replace, or suppress, a sound peer."""
    from app.assessments.technical_studies import checked_snapshot, matches_balance

    books = {}
    if (not paper or not paper.get("verified") or paper.get("through") != dates[-1]
            or not paper.get("reviews") or paper["reviews"][-1]["review"] != latest):
        return books
    path = root / "forward-010" / "days" / latest
    plain = sealed(path, read(path / "seal.json"))["accounts"]
    for name, key in (("technical", "ai"), ("capped", "spy")):
        check(matches_balance(paper["forward"][key], plain[key]))
        books[name] = measure(plain[key], dates)
    try:
        folder = root / "methods-011"
        snapshot = checked_snapshot(folder, paper, "technical-011")
        check(snapshot["last"] == latest)
        path = folder / "days" / latest
        result = sealed(path, read(path / "seal.json"))
        books["methods"] = measure(result["account"], dates)
    except ERRORS:
        pass
    return books


def manager_view(state):
    positions = [dict(symbol=s, quantity=p["quantity"], price=p["cost_basis"]/p["quantity"],
                      close=p["last_close"], since=p["entry_session"], thesis=p["thesis"],
                      invalidation=p["invalidation"],
                      net=round(p["quantity"]*p["last_close"] - p["cost_basis"], 2))
                 for s, p in sorted(state["positions"].items())]
    return dict(positions=positions, pending=state["pending"], events=state["events"],
                realized=state["realized_pnl"], dividends=state["dividends"],
                costs=round(state["fees"] + state["slippage"], 2))


def opus_request_model(directory, seal):
    """Read only the model ID from the Opus request covered by this session's seal."""
    path = "opus/request.json"
    if path not in seal["hashes"]:
        return None
    raw = (directory / path).read_bytes()
    check(hashlib.sha256(raw).hexdigest() == seal["hashes"][path])
    packet = json.loads(raw)
    job = packet["record"]
    check(packet["digest"] == digest(job, ascii_only=True) and job["author"] == "opus"
          and isinstance(job["model"], str) and job["model"].startswith("claude-opus-"))
    return job["model"]


def portfolios(folder, reg, verified, records):
    """Merge only for display. Each manager's receipts extend the same immutable parent."""
    states = dict(records[-1]["accounts"]) if records else {}
    if "portfolios" not in verified:
        return states, {}
    receipt = read(folder/"portfolios.json")
    link = receipt["record"]
    check(receipt["digest"] == digest(link, ascii_only=True) and link["previous"] == verified["parent"]
          and link["after"] == (records[-1]["day"] if records else None)
          and all(link["protocol"][k] == reg[k] for k in ("first","study","models","rules")))
    origin = digest(link)
    rows = verified["portfolios"]
    check(set(rows) == set(MANAGERS) and verified["head"] ==
          digest(dict(previous=origin, heads={k:v["head"] for k,v in rows.items()})))
    live = change = None
    if any("slots" in row for row in rows.values()):
        receipt = read(folder/"intraday.json")
        live = receipt["record"]
        check(receipt["digest"] == digest(live, ascii_only=True)
              and live["previous"] == digest(dict(previous=origin, heads=live["heads"]))
              and set(live["heads"]) == set(MANAGERS)
              and all(live["protocol"][k] == reg[k] for k in ("first","study","models","rules"))
              and live["policy"]["reviews_et"] == ["1030", "1430"])
        verified["intraday"] = dict(live["policy"], first=live["first"])
    if (folder/"purchase-policy.json").exists():
        receipt = read(folder/"purchase-policy.json")
        change = receipt["record"]
        check(live and "entry_policy" not in live["policy"]
              and receipt["digest"] == digest(change, ascii_only=True)
              and change["first"] == live["first"]
              and change["policy"] == dict(live["policy"], entry_policy="purchase-case-v1")
              and {k:v for k,v in change["protocol"].items() if k != "source"} ==
                  {k:v for k,v in live["protocol"].items() if k != "source"}
              and change["heads"] == {k:digest(dict(previous=v, intraday=digest(live), manager=k))
                                      for k,v in live["heads"].items()}
              and change["previous"] == digest(dict(previous=origin, heads=change["heads"])))
        verified["intraday"] = dict(change["policy"], first=change["first"])
    pricing = None
    if (folder/"review-quotes.json").exists():
        receipt = read(folder/"review-quotes.json")
        pricing = receipt["record"]
        policy = pricing["policy"]
        check(live and receipt["digest"] == digest(pricing, ascii_only=True)
              and set(pricing["heads"]) == set(MANAGERS)
              and pricing["previous"] == digest(dict(previous=origin, heads=pricing["heads"]))
              and pricing["after"] == pricing["through"]+"-close" and pricing["effective"] > pricing["through"]
              and policy["research_max_age_seconds"] == 900
              and policy["max_age_seconds"] == verified["intraday"]["max_age_seconds"]
              and policy["expires_seconds"] == verified["intraday"]["expires_seconds"])
        verified["intraday"].update(research_max_age_seconds=policy["research_max_age_seconds"],
                                    review_quotes_effective=pricing["effective"])
    updates, status = {}, {}
    for name in MANAGERS:
        row = rows[name]
        path = folder/"portfolios"/name
        active = any((path/"attempts").glob("*"))
        try:
            check(not row.get("unavailable"))
            head = digest(dict(previous=origin, manager=name))
            last = records[-1]["session"] if records else None
            account = states.get(name)
            extra = []
            for day in row["days"]:
                directory = path/"days"/day
                seal = read(directory/"seal.json")
                check(seal["previous"] == head)
                entry = sealed(directory, seal)
                check(entry["day"] == day and (not last or last < entry["session"]) and entry["session"] < day
                      and set(entry["accounts"]) == set(entry["managers"]) == {name})
                last, head = entry["session"], digest(seal)
                previous, account = account, entry["accounts"][name]
                check(account["last_session"] == last and (not previous or
                      account["history"][:len(previous["history"])] == previous["history"]))
                extra.append(entry)
            last_slot = None
            if live:
                check(head == live["heads"][name] and account and row["slots"] == sorted(set(row["slots"])))
                head = digest(dict(previous=head, intraday=digest(live), manager=name))
                if change:
                    head = digest(dict(previous=head, purchase_policy=digest(change), manager=name))
                if pricing:
                    check(pricing["after"] in row["slots"])
                for key in row["slots"]:
                    directory = path/"sessions"/key
                    seal = read(directory/"seal.json")
                    check(seal["previous"] == head)
                    entry = sealed(directory, seal)
                    head = digest(seal)
                    if pricing and key == pricing["after"]:
                        check(head == pricing["heads"][name])
                    slot, session = entry["slot"], entry["session"]
                    check(key == session+"-"+slot and session >= live["first"]
                          and slot in ("1030","1430","close") and set(entry["accounts"]) == {name})
                    previous, account = account, entry["accounts"][name]
                    check(account["last_session"] == session and not account["pending"]
                          and account["events"][:len(previous["events"])] == previous["events"])
                    if slot == "close":
                        check(not entry["managers"] and account["history"][:-1] == previous["history"]
                              and account["history"][-1]["session"] == session)
                    else:
                        check(set(entry["managers"]) == {name} and account["history"] == previous["history"]
                              and account["history"][-1]["session"] < session)
                        # The original manifest stays frozen across prospective model changes.
                        if name == "opus":
                            entry["managers"][name]["model"] = opus_request_model(directory, seal)
                        last, last_slot = session, slot
                        extra.append(dict(entry, day=session))
                check(last_slot == row.get("last_slot"))
            check(head == row["head"] and last == row["last_review"]
                  and row["through"] == (account["history"][-1]["session"] if account else None))
            if account:
                states[name] = account
            for entry in extra:
                day = entry["day"]
                key = day + "-" + entry.get("slot", "")
                review = updates.setdefault(key, dict(day=day, session=entry["session"], slot=entry.get("slot"),
                                                      eligible=entry["eligible"], managers={}))
                check(review["session"] == entry["session"])
                review["managers"].update(entry["managers"])
            status[name] = dict(head=head, through=row["through"], last_review=last, missed=row["missed"],
                                gap=row.get("gap"), blocked=bool(row.get("blocked")), in_progress=active,
                                missed_slots=row.get("missed_slots", []), last_slot=last_slot)
        except ERRORS:
            states.pop(name, None)
            status[name] = dict(unavailable=True, blocked=True, in_progress=active, missed=[])
    for day, review in sorted(updates.items()):
        for k in MANAGERS:
            if k not in review["managers"]:
                pending = status[k]["in_progress"] and day == max(updates)
                review["managers"][k] = dict(status="in_progress" if pending else "no_review",
                                             at=None, report=None, searches=0, orders=[], checks=[])
        records.append(review)
    return states, status


def snapshot(root):
    folder = root / "arena-013"
    if not (folder / "manifest.json").is_file():
        check(not (folder/"days").exists() and not (folder/"attempts").exists())
        return {"phase": "inactive"}
    reg = read(folder / "manifest.json")
    check(reg["study"] == "arena-013" and set(reg["models"]) == set(MANAGERS))
    verified, records = load_days(folder, reg)
    states, progress = portfolios(folder, reg, verified, records)
    models = dict(reg["models"])
    for review in records:
        for name, outcome in review["managers"].items():
            if outcome.get("model"):
                models[name] = outcome["model"]
    info = dict(first=reg["first"], models=models, verified=verified["verified"],
                missed=verified["missed"], rules=reg["rules"], head=verified["head"], portfolios=progress,
                in_progress=any((folder/"attempts").glob("*")) or any(p["in_progress"] for p in progress.values()))
    if "intraday" in verified:
        info["intraday"] = verified["intraday"]
    if not records:
        return dict(phase="waiting", **info)
    end = records[-1]
    initial = reg["rules"]["initial_cash"]
    # Cards use each manager's latest verified close. Rankings use a common window only.
    managers, available = {}, {}
    for k in MANAGERS:
        if k not in states:
            continue
        account = states[k]
        try:
            timeline = [r["session"] for r in account["history"]]
            check(timeline == sorted(set(timeline)) and timeline[0] >= reg["first"])
            provisional = account["last_session"] > timeline[-1]
            metrics = measure(account, timeline, historical=provisional)
            check(metrics["start"] == initial)
            manager = dict(manager_view(account), latest=metrics)
            if provisional:
                check(progress[k]["last_slot"] and progress[k]["last_review"] == account["last_session"])
                value = round(account["cash"] + sum(p["quantity"] * p["last_close"]
                                                    for p in account["positions"].values()), 2)
                check(isfinite(value) and value > 0)
                fills = sum(e["kind"] in ("buy_fill", "sell_fill") for e in account["events"])
                manager["current"] = dict(equity=value, cash=account["cash"], fills=fills,
                                          holdings=sorted(account["positions"]), returns=value/initial-1)
            managers[k] = manager
            available[k] = account
        except ERRORS:
            if not progress:
                raise
            progress[k].update(unavailable=True)
    check(available)
    first = max(v["history"][0]["session"] for v in available.values())
    last = min(v["history"][-1]["session"] for v in available.values())
    dates = [r["session"] for r in next(iter(available.values()))["history"] if first <= r["session"] <= last]
    check(dates)
    if not progress:
        check(dates[0] == records[0]["session"] and dates[-1] == end.get("marked_through",end["session"]))
    books = {k:measure(v, dates, historical=v["last_session"] != last) for k,v in available.items()}
    for key in ("spy", "qqq"):
        try:
            if key in states:  # Historical combined ledger
                account = states[key]
            else:
                envelope = read(folder/"indexes"/key/"dashboard.json")
                view = envelope["record"]
                check(digest(view) == envelope["digest"] and view["manager_head"] == verified["head"]
                      and view["symbol"] == key.upper())
                account = view["account"]
            row = measure(account, dates)
            check(row["start"] == initial)
            books[key] = row
            available[key] = account
        except ERRORS:
            continue
    # Only the comparison table reads 010 and 011. Never use their coverage or signals in manager views.
    comparison, common, through = {}, [], None
    try:
        paper = read(root/"dashboard.json")
        latest = paper["reviews"][-1]["review"]
        if paper.get("verified") and paper["through"] in dates:
            through = paper["through"]
            common = [d for d in dates if d <= through]
            peers = controls(root, paper, latest, common)
            if peers:
                comparison = {k: measure(v, common, historical=True) for k,v in available.items()}
                comparison.update(peers)
    except (ImportError, *ERRORS):
        comparison = {}
    reviews = [dict(day=r["day"], session=r["session"], slot=r.get("slot"), launch_correction=r.get("launch_correction"),
                    average_execution=r.get("average_execution"), managers={
        k: dict(model=v.get("model", reg["models"][k]),
                **{field: v[field] for field in ("status", "at", "report", "searches", "orders", "checks")})
        for k, v in r["managers"].items()}) for r in records]
    return dict(phase="running", eligible=end["eligible"], dates=dates, books=books, reviews=reviews,
                comparison=comparison, common=common, reference=[], through=through,
                managers=managers, **info)


def view():
    try:
        return snapshot(ROOT)
    except ERRORS:
        return {"phase": "unavailable"}
