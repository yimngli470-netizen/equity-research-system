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
        if study == "entries-012" and (raw["reviews"][-1]["day"] != last or
                                       raw["reviews"][-1]["cohort"] != result["cohort"]):
            raise ValueError("House classifications differ from the sealed review")
        accounts = {"methods":result["account"]} if study == "technical-011" else result["accounts"]
        if result["session"] != raw["through"] or any(
                not matches_balance(book, accounts[key]) for key,book in books.items()):
            raise ValueError("Summary does not reflect sealed balances")
    elif raw["reviews"] or any(book != plain for book in books.values()):
        raise ValueError("Expected the original opening balance")
    if study == "technical-011" and raw["delta"] != round(books["methods"]["equity"]-plain["equity"],2):
        raise ValueError("Unmatched difference")
    return raw


def archived_entries():
    """012 stopped flat. Its final parent is fixed even after 010 advances."""
    from app.assessments.strategy_board import read_chain
    folder = ROOT/"entries-012"
    if not folder.exists():
        return None
    dates = sorted(p.name for p in (folder/"days").glob("????-??-??"))
    records, head = read_chain(folder, dates, lambda r:r["parent"])
    if head != "1dedb23e2edd2ef408e3c987a2f906c23bc53fea33867172679c014914636829":
        raise ValueError("012 archive head changed")
    final = records[-1]
    for name in ("house", "both"):
        book = final["accounts"][name]
        if (book["cash"] != 100000 or book["positions"] or book["trades"] or book["pending"]
                or book["fees"] or book["slippage"]):
            raise ValueError("Unexpected 012 closing balance")
    return dict(verified=True, first=dates[0], last=dates[-1], through=final["session"],
                reviews=len(dates), ending_cash=100000, fills=0, head=head)


def companion(name, paper):
    try:
        if name == "entries":
            return {"archived": True, "final": archived_entries()}
        if name != "methods":
            raise ValueError("Unknown study")
        return checked_snapshot(ROOT/"methods-011", paper, "technical-011")
    except (ValueError, KeyError, TypeError, OSError, IndexError, ArithmeticError, AttributeError):
        return {"verified": None, "unavailable": True}


def open_market(paper):
    """Project only aligned books. The read-only website cannot start or repair a study."""
    folder = ROOT/"open-014-015"
    try:
        data = json.loads((folder/"dashboard.json").read_text())
        manifest = json.loads((folder/"manifest.json").read_text())
        review = paper["reviews"][-1]["review"]
        control = json.loads((ROOT/"forward-010"/"days"/review/"seal.json").read_text())
        if (not paper["verified"] or not data["verified"] or data["behind"] or
                data["study"] != folder.name or manifest["study"] != folder.name or
                data["first"] != manifest["first"] or data["through"] != paper["through"] or
                data["control_review"] != review or (data["last"] or manifest["anchor"]) != review or
                data["control_seal"] != digest(control) or set(data["books"]) != {"014", "015"} or
                any((folder/"attempts").glob("*"))):
            raise ValueError("Unaligned comparison")
        if not data["last"]:
            if (data["head"] != digest(manifest) or data["reviews"] or data["control_seal"] != manifest["anchor_seal"]
                    or any((folder/"days").glob("*")) or any(
                        b["equity"] != manifest["initial_cash"] or b["pending"] or b["holdings"] or b["trades"]
                        or b["curve"] or b["fees"] or b["modeled_slippage"] for b in data["books"].values())):
                raise ValueError("Invalid opening balances")
        else:
            path = folder/"days"/review
            seal = json.loads((path/"seal.json").read_text())
            raw = (path/"result.json").read_bytes()
            if data["head"] != digest(seal) or hashlib.sha256(raw).hexdigest() != seal["hashes"]["result.json"]:
                raise ValueError("Unverified day")
            result = json.loads(raw)
            last = data["reviews"][-1]
            if (result["match"]["parent"] != data["control_seal"] or result["match"]["day"] != review or
                    result["match"]["session"] != data["through"] or
                    any(last[k] != v for k,v in result["match"].items())):
                raise ValueError("Changed market review")
            for arm, book in data["books"].items():
                state = result["accounts"][arm]
                if (not matches_balance(book, state) or state["last_session"] != data["through"] or
                        any(last["arms"][arm][k] != v for k,v in result["answers"][arm].items())):
                    raise ValueError("Unverified account or decision")
        return data
    except (ValueError, KeyError, TypeError, OSError, IndexError, ArithmeticError, AttributeError):
        return {"verified": None, "unavailable": True}
