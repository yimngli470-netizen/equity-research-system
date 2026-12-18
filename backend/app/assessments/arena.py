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
    check(head == verification["head"])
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
    for study, location in (("technical-011", "methods-011"), ("entries-012", "entries-012")):
        try:
            folder = root / location
            snapshot = checked_snapshot(folder, paper, study)
            check(snapshot["last"] == latest)
            path = folder / "days" / latest
            result = sealed(path, read(path / "seal.json"))
            accounts = ({"methods": result["account"]} if location == "methods-011"
                        else {k: result["accounts"][k] for k in ("house", "both")})
            books.update({k: measure(v, dates) for k, v in accounts.items()})
        except ERRORS:
            continue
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


def snapshot(root):
    folder = root / "arena-013"
    if not (folder / "manifest.json").is_file():
        check(not (folder/"days").exists() and not (folder/"attempts").exists())
        return {"phase": "inactive"}
    reg = read(folder / "manifest.json")
    check(reg["study"] == "arena-013" and set(reg["models"]) == set(MANAGERS))
    verified, records = load_days(folder, reg)
    info = dict(first=reg["first"], models=reg["models"], verified=verified["verified"],
                missed=verified["missed"], rules=reg["rules"], head=verified["head"],
                in_progress=any((folder/"attempts").glob("*")))
    if not records:
        return dict(phase="waiting", **info)
    end = records[-1]
    states = end["accounts"]
    dates = [r["session"] for r in states["astra"]["history"]]
    check(dates == sorted(set(dates)) and dates[0] == records[0]["session"] and dates[-1] == end.get("marked_through", end["session"]))
    books = {k: measure(states[k], dates) for k in MANAGERS}
    initial = reg["rules"]["initial_cash"]
    check(all(b["start"] == initial for b in books.values()))
    # Every comparison is read-only and optional. A stale quote must not masquerade as today's mark.
    available = {k: states[k] for k in MANAGERS}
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
    # Only the comparison table reads 010–012. Never use their coverage or signals in manager views.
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
    reviews = [dict(day=r["day"], session=r["session"], launch_correction=r.get("launch_correction"),
                    average_execution=r.get("average_execution"), managers={
        k: {field: v[field] for field in ("status", "at", "report", "searches", "orders", "checks")}
        for k, v in r["managers"].items()}) for r in records]
    return dict(phase="running", eligible=end["eligible"], dates=dates, books=books, reviews=reviews,
                comparison=comparison, common=common, reference=[], through=through,
                managers={k: manager_view(states[k]) for k in MANAGERS}, **info)


def view():
    try:
        return snapshot(ROOT)
    except ERRORS:
        return {"phase": "unavailable"}
