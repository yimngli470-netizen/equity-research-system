"""Verified forward comparisons, isolated from the paper writers and research queue."""
import hashlib
import json
from statistics import median

from app.assessments.arena import ERRORS, check, measure, read, sealed
from app.assessments.technical_studies import ROOT, checked_snapshot, digest, matches_balance, open_market

CONTROLS = {"010": "ai", "rules": "core", "random": "random", "spy": "spy"}
PAIRS = (("011", "010"),
         ("014", "010"), ("015", "011"), ("015", "014"),
         *((k, control) for k in ("010", "011", "014", "015")
           for control in ("rules", "random", "spy")))
FILL = {"buy_fill", "sell_fill"}


def review_health(expected, actual, first, latest):
    # An accounted session is an observed exchange date, including those with no parent review.
    due = {day for day in [*expected, latest] if first <= day <= latest}
    return dict(scheduled=len(due), recorded=len(due & set(actual)), missed=sorted(due - set(actual)))


def compare(left, right, *, since=None):
    """No returns for an anchor alone. Never bridge a hole by intersecting away missing dates."""
    start = max(a["history"][0]["session"] for a in (left, right))
    # A companion can inherit flat cash observations from before its launch.
    # The previous close at the later launch is the earliest valid common anchor.
    start = max(start, since or start)
    days = [v["session"] for v in left["history"] if v["session"] >= start]
    check(days and days[0] == start and days == [v["session"] for v in right["history"] if v["session"] >= start])
    a, b = measure(left, days), measure(right, days)
    return dict(start=start, end=days[-1], intervals=len(days)-1,
                left_return=a["returns"], right_return=b["returns"],
                difference=a["returns"] - b["returns"] if len(days) > 1 else None,
                exposure_delta=a["exposure"] - b["exposure"] if len(days) > 1 else None,
                left_fills=a["fills"], right_fills=b["fills"])


def summarize(state, first, reviews, expected, latest, status):
    history = state["history"]
    i = next((i for i, r in enumerate(history) if r["session"] >= first), len(history))
    dates = [r["session"] for r in history[max(i - 1, 0):]]
    # A new portfolio may have only its opening balance (no elapsed returns).
    stats = measure(state, dates)
    fills = [e for e in state["events"] if e["kind"] in FILL and e["session"] > dates[0]]
    settled = [t for t in state["trades"] if t["exit_session"] > dates[0]]
    # The only inherited companion balances allowed at registration were uninvested.
    check(len(settled) == len(state["trades"]) and len(fills) == stats["fills"])
    outcomes = [t["net_pnl"] for t in settled]
    return dict(**review_health(expected, reviews, first, latest), first=first, status=status,
                start=dates[0], through=dates[-1], days=len(dates)-1, net=stats["net"],
                returns=stats["returns"], drawdown=stats["drawdown"], exposure=stats["exposure"],
                cost=round(state["fees"] + state["slippage"], 2), held=stats["holdings"],
                pending=state["pending"], fills=len(fills), closed=len(settled),
                wins=sum(n > 0 for n in outcomes), average=sum(outcomes)/len(outcomes) if outcomes else None,
                recent=list(reversed(fills[-10:])), curve=list(zip(dates, stats["curve"])))


def load_review(folder, day, source, parent=None):
    path = folder / "days" / day
    seal = read(path / "seal.json")
    record = sealed(path, seal)
    check(seal["previous"] == source)
    if parent:
        control = read(folder.parent / "forward-010" / "days" / day / "seal.json")
        check(parent(record) == digest(control))
    return record, digest(seal)


def read_chain(folder, days, parent=None):
    # Reconcile the displayed decision history with the result receipts. The writer separately
    # verifies raw captures, the full accounting replay, source and model pins.
    head, results = digest(read(folder / "manifest.json")), []
    check(days and days == sorted(d.name for d in (folder / "days").glob("????-??-??")))
    for day in days:
        result, head = load_review(folder, day, head, parent)
        results.append(result)
    return results, head


# The public app pins the registration digest, never personal account files.
EXPANSION = "db2ad5fefdd8ad22f200ef3c460c1e6e30ee60181f9452b55ba0c405f60f23f6"


def phase_results(states, boundary):
    """Use common closes. A pending legacy order can fill before the first expanded decision."""
    start = max(account["history"][0]["session"] for account in states.values())
    dates = [point["session"] for point in states["010"]["history"] if point["session"] >= start]
    check(dates and dates[0] == start and (not boundary or boundary in dates))
    results = []
    for label, period in (("original", [d for d in dates if not boundary or d <= boundary]),
                          ("expanded", [d for d in dates if boundary and d >= boundary])):
        if not period:
            continue
        returns = {key: measure(state, period, historical=True)["returns"] for key, state in states.items()}
        results.append(dict(phase=label, start=period[0], end=period[-1], returns=returns))
    return results


DATA_POLICY = "69fe4b5439a9369a17c60a2578ab958815587881f5b85b2488638b2ff83fa079"


def market_status(path, latest):
    """Distinguish a data-only failure from an actual decision to stay in cash."""
    policy = path / "data-policy.json"
    if not policy.exists():
        return None
    spec = read(policy)
    check(digest(spec) == DATA_POLICY and spec["parent"] == EXPANSION)
    info = dict(limit=spec["attempts"], spacing=spec["spacing_seconds"] // 60,
                minimum=spec["minimum_percent_each"], latest=None)
    failed = max((p.stem for p in (path / "unavailable").glob("*.json")), default="")
    day = max(latest, failed)
    if day < spec["first"]:
        return info
    recorded = day == latest
    folder = ROOT / "forward-010" / ("days" if recorded else "attempts") / day
    hashes = read(folder / "seal.json")["hashes"] if recorded else read(path / "unavailable" / (day + ".json"))
    raw = (folder / "market.json").read_bytes()
    check(hashlib.sha256(raw).hexdigest() == hashes["market.json"])
    receipt = json.loads(raw)
    attempts = receipt["attempts"]
    check(receipt["amendment"] == DATA_POLICY and receipt["review"] == day
          and len(attempts) <= info["limit"]
          and recorded == (receipt["status"] in {"partial", "complete"}))
    final = attempts[-1] if attempts else {}
    info["latest"] = dict(review=day, status=receipt["status"], attempts=len(attempts),
                          missing=final.get("missing", []), required_missing=final.get("required_missing", []),
                          below_minimum=final.get("below_minimum", []), stocks=final.get("stocks"),
                          context=final.get("context"))
    return info


def technical_coverage(manifest, records, states):
    path = ROOT / "technical-034"
    rules = manifest["rules"]
    if not path.exists():
        check(records[-1]["review"] <= "2026-12-18")
        return None
    phase = read(path / "manifest.json")
    check(digest(phase) == EXPANSION and phase["parents"]["forward-010"] == digest(manifest))
    names = rules["universe"] | phase["additions"]
    check(phase["rules"] == dict(rules, universe=names))
    first = phase["first"]
    expanded = [r for r in records if r["review"] >= first]
    for folder, head in phase["heads"].items():
        if folder == "methods-011" and "011" not in states:
            continue
        if folder == "open-014-015" and "014" not in states:
            continue
        days = ROOT / folder / "days"
        check(digest(read(days / phase["anchor"] / "seal.json")) == head)
        if expanded:
            latest = expanded[-1]["review"]
            check(read(path / folder / (latest + ".json")) ==
                  dict(phase=EXPANSION, review=latest, head=digest(read(days / latest / "seal.json"))))
    start = expanded[0] if expanded else {}
    return dict(first=first, registered=sorted(names), original=sorted(rules["universe"]),
                data_policy=market_status(path, records[-1]["review"]),
                added=sorted(phase["additions"]), shortlist=rules["shortlist_size"],
                context=len(rules["context_symbols"]), last_original=phase["anchor"],
                first_recorded=start.get("review"), expanded_reviews=len(expanded),
                periods=phase_results(states, start.get("session")))


def study_board():
    paper = read(ROOT / "dashboard.json")
    check(paper["verified"] and paper["reviews"])
    days = [r["review"] for r in paper["reviews"]]
    latest = days[-1]
    directory = ROOT / "forward-010"
    manifest = read(directory / "manifest.json")
    check(paper["first"] == manifest["rules"]["first_review_session"])
    records, _ = read_chain(directory, days)
    for r, data in zip(paper["reviews"], records):
        check(all(data[k] == v for k, v in r.items()))
    last = records[-1]
    check(last["session"] == paper["through"])
    parents = last["accounts"]
    expected = [r["session"] for r in parents["ai"]["history"]]
    states, rows, unavailable = {}, {}, []
    for key, source in CONTROLS.items():
        state = parents[source]
        check(matches_balance(paper["forward"][source], state))
        states[key] = state
        rows[key] = summarize(state, paper["first"], days, expected, latest,
                              last["status"] if key == "010" else "control")
    random = [measure(a, expected)["returns"] for k, a in parents.items() if k == "random" or k.startswith("seed")]
    check(len(random) == paper["controls"]["n"])
    baseline = rows["010"]["returns"]
    controls = (dict(n=len(random), median=median(random), tied=sum(v == baseline for v in random),
                     ahead=sum(v > baseline for v in random)) if baseline is not None else None)
    match, market = {}, None
    for name, folder, keys in [("technical-011", "methods-011", ["011"]),
                               ("open-014-015", "open-014-015", ["014", "015"])]:
        try:
            root = ROOT / folder
            is_open = name == "open-014-015"
            snap = open_market(paper) if is_open else checked_snapshot(root, paper, name)
            check(snap.get("verified") and snap["last"] == latest and not any((root / "attempts").glob("*/result.json")))
            start = read(root / "manifest.json")["first"]
            check(start == snap["first"])
            dates = [r["day"] for r in snap["reviews"]]
            check(set(dates) <= set(days))
            link = (lambda r: r["match"]["parent"]) if is_open else None
            receipts, head = read_chain(root, dates, link)
            check(head == snap["head"])
            last_record = receipts[-1]
            if name == "technical-011":
                accounts = {"011": last_record["account"]}
                statuses = {"011": last_record["status"]}
                for r, item in zip(snap["reviews"], receipts):
                    check(r["day"] == item["review"] and r["status"] == item["status"]
                          and r["decisions"] == (item["decisions"] or []))
            else:
                accounts = last_record["accounts"]
                statuses = {key: last_record["answers"][key]["status"] for key in keys}
                for r, item in zip(snap["reviews"], receipts):
                    check(all(r[k] == v for k, v in item["match"].items()))
                    for k, answer in item["answers"].items():
                        check(all(r["arms"][k][field] == value for field, value in answer.items()))
            pending = {key: summarize(accounts[key], start, dates, expected, latest, statuses[key]) for key in keys}
            paired = [r for r in snap["reviews"] if r.get("paired") and r.get("identical")]
            left, right = ("014", "015") if is_open else ("plain", "methods")
            shared = [p for r in paired for p in r["pairs"]]
            match[keys[-1]] = dict(reviews=len(paired), shared=len(shared),
                                  different=sum(p[left] != p[right] for p in shared))
            if is_open:
                r = snap["reviews"][-1]
                market = {k:r[k] for k in ("spy", "sma200", "spy_veto", "picks", "identical", "paired")}
                market["differences"] = [dict(symbol=p["symbol"], **{
                    k: next(d for d in r["arms"][k]["decisions"] if d["symbol"] == p["symbol"]) for k in keys
                }) for p in r["pairs"] if p["014"] != p["015"]] if r["paired"] else []
            states.update(accounts)
            rows.update(pending)
        except (*ERRORS, StopIteration):
            match.pop(keys[-1], None)
            if name == "open-014-015":
                market = None
            unavailable.extend(keys)
    pairs = []
    for left, right in PAIRS:
        if left in states and right in states:
            try:
                anchor = max(rows[left]["start"], rows[right]["start"])
                aligned = compare(states[left], states[right], since=anchor)
                pairs.append(dict(left=left, right=right, **aligned))
            except ERRORS:
                unavailable.append(f"{left} / {right}")
    return dict(verified=paper["verified"], latest=latest, through=paper["through"], rows=rows, market=market,
                controls=controls, pairs=pairs, match=match, unavailable=unavailable,
                coverage=technical_coverage(manifest, records, states))
