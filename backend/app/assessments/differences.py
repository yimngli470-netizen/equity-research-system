"""Post-publication comparisons. Never feed another analyst's answers into research."""
from datetime import date
from itertools import combinations
from math import isfinite

NAMES = {"house": "House", "opus": "Opus", "astra": "Astra"}


def disagreement(a, b, reference=None):
    """Decision-relevant threshold, not a claim of statistical significance."""
    if not all(type(x) in (float, int) and isfinite(x) and x >= 0 for x in (a, b)):
        return False
    lo, hi = sorted((a, b))
    return (hi > lo and 100 * hi >= 135 * lo or
            isinstance(reference, (int, float)) and reference > 0 and 10 * lo <= 9 * reference and 10 * hi >= 11 * reference)


def differences(reports, reference=None, *, splits=None):
    """Compare latest attempts in ONE run. Unpriced calls and mismatched horizons are not votes."""
    current = {}
    for r in sorted(reports, key=lambda r: r["attempt"]):
        current[r["author"]] = r
    groups = {12: [], 36: []}
    notes = []
    for author, label in NAMES.items():
        r = current.get(author)
        if not r or r["status"] != "published":
            continue
        b = r["body"]
        if any(f["level"] == "block" for f in (b.get("reconciliation") or {}).get("findings", [])):
            continue
        if author == "house":
            if b.get("method_disagreement"):
                notes.append(b["method_disagreement"]["message"])
            if (r.get("house_view") or {}).get("review") or b.get("status") != "ready":
                continue
        target = next(iter(b.get("targets") or []), {})
        groups[12 if author == "house" else 36].append((label, target, r["verdict"]))
        near = b.get("outlook_12m")
        if near and author != "house":
            groups[12].append((label, {"usd": near.get("target_usd"), "date": near.get("date")}, near.get("stance")))
    for months, values in groups.items():
        flagged = set()
        for (a, x, ax), (b, y, by) in combinations(values, 2):
            try:
                days = (date.fromisoformat(x["date"]) - date.fromisoformat(y["date"])).days
            except (KeyError, ValueError, TypeError):
                continue
            if abs(days) > 7:
                continue
            views = {str(v or "").upper().strip().replace("_", " ").rsplit(" ", 1)[-1] for v in (ax, by)}
            if disagreement(x.get("usd"), y.get("usd"), reference) or (
                    "BUY" in views and views.intersection({"REDUCE", "SELL"})):
                flagged.update((a, b))
        if flagged:
            if splits is not None:
                splits[months] = {a.lower(): {"body": current[a.lower()]["body"], "value": x.get("usd")}
                                  for a, x, _ in values if a in flagged}
            labels = [f"{a} {v}" + (f" ${x['usd']:,.2f}" if x.get("usd") is not None else "")
                      for a, x, v in values if a in flagged]
            notes.append(f"{months}-month disagreement · " + " vs ".join(labels))
    return notes
