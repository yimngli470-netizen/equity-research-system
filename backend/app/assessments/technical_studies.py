"""Read projections from the verified paper writers. Suppress asynchronous or stale comparisons."""
import hashlib
import json
from pathlib import Path
from math import isclose

ROOT = Path(__file__).resolve().parents[2]/"config/research/paper"


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def matches_balance(book, account):
    history = account["history"]
    peak = 100_000.
    drawdown = 0.
    for point in history:
        peak = max(peak, point["equity"])
        drawdown = max(drawdown, 1 - point["equity"]/peak)
    return (book["equity"] == history[-1]["equity"]
            and book["curve"] == [[x["session"],x["equity"]] for x in history]
            and book["fees"] == account["fees"] and book["modeled_slippage"] == account["slippage"]
            and book["pending"] == account["pending"] and book["trades"] == account["trades"]
            and book["closed_trades"] == len(account["trades"])
            and sorted(book["holdings"]) == sorted(account["positions"])
            and isclose(book["max_drawdown"], drawdown, abs_tol=1.e-10)
            and isclose(book["mean_close_exposure"],
                        sum(x["gross_fraction"] for x in history)/len(history), abs_tol=1.e-10))


def checked_snapshot(path, paper, study):
    raw = json.loads((path/"dashboard.json").read_text())
    last = raw["last"]
    head = path/"days"/last/"seal.json" if last else path/"manifest.json"
    if (raw["study"] != study or not raw["verified"] or not paper.get("verified")
            or raw["head"] != digest(json.loads(head.read_text()))
            or raw["behind"] or raw["through"] != paper["through"]
            or raw["control_review"] != paper["reviews"][-1]["review"]
            or (last or "2026-12-14") != raw["control_review"]):
        raise ValueError("Awaiting aligned verification")
    plain = raw["plain"] if study == "technical-011" else raw["books"]["plain"]
    if plain != paper["forward"]["ai"]:
        raise ValueError("Mismatched control")
    books = {"methods":raw["methods"]} if study == "technical-011" else {
        k:raw["books"][k] for k in ("house", "both")}
    if last:
        data = (head.parent/"result.json").read_bytes()
        if hashlib.sha256(data).hexdigest() != json.loads(head.read_text())["hashes"]["result.json"]:
            raise ValueError("Unsealed paper result")
        result = json.loads(data)
        accounts = {"methods":result["account"]} if study == "technical-011" else result["accounts"]
        if result["session"] != raw["through"] or any(
                not matches_balance(book, accounts[key]) for key,book in books.items()):
            raise ValueError("Summary does not reflect sealed balances")
    elif raw["reviews"] or any(book != plain for book in books.values()):
        raise ValueError("Expected the original opening balance")
    if study == "technical-011" and raw["delta"] != round(books["methods"]["equity"]-plain["equity"],2):
        raise ValueError("Unmatched difference")
    return raw


def companion(name, paper):
    try:
        folder, study = {"methods":("methods-011","technical-011"),"entries":("entries-012","entries-012")}[name]
        return checked_snapshot(ROOT/folder, paper, study)
    except (ValueError, KeyError, TypeError, OSError, IndexError, ArithmeticError, AttributeError):
        return {"verified": None, "unavailable": True}
