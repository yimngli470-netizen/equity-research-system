"""Score verified closing balances for the optional Arena vs House display only."""
from datetime import date
from math import isfinite

from .calendar import between, session, shift


def performance(levels):
    if any(not isfinite(x) or x <= 0 for x in levels):
        raise ValueError("Invalid closing balance")
    peak, drawdown = levels[0], 0.0
    for level in levels:
        peak = max(peak, level)
        drawdown = max(drawdown, 1 - level / peak)
    curve = [level / levels[0] - 1 for level in levels]
    return dict(curve=curve, returns=curve[-1], drawdown=drawdown)


def comparison(arena, timing):
    """Never use pending orders, provisional marks or an unrelated study's dates."""
    if not timing.get("verified") or arena.get("phase") != "running":
        return dict(status="unavailable")

    dates = arena["dates"]
    # 016 was enrolled over the weekend. Its registered starting cash earns
    # no return before the first eligible opening, including on a missed day.
    anchor = shift(timing["first"], -1)
    house = [anchor] + [m["day"] for m in timing["curve"]]
    if (not dates or dates != sorted(set(dates)) or house[-1] != timing["through"]
            or house != sorted(set(house))):
        raise ValueError("Unordered benchmark history")
    start, end = max(dates[0], anchor), min(dates[-1], house[-1])
    info = dict(arena_head=arena["head"], house_head=timing["head"], first=timing["first"],
                house_through=house[-1], arena_through=dates[-1])
    if start >= end:
        return dict(status="waiting", **info)
    common = [d for d in dates if start <= d <= end]
    if (not session(date.fromisoformat(start)) or not session(date.fromisoformat(end))
            or common != [start, *between(start, end), end]
            or common != [d for d in house if start <= d <= end]):
        raise ValueError("Missing common close")

    books = {}
    offset = dates.index(start)
    for key in ("astra", "opus"):
        if key not in arena["books"] or arena.get("portfolios", {}).get(key, {}).get("blocked"):
            continue
        curve = arena["books"][key]["curve"]
        if len(curve) != len(dates):
            raise ValueError("Incomplete manager curve")
        books[key] = performance([1 + r for r in curve[offset:offset + len(common)]])
    if not books:
        return dict(status="unavailable")

    offset = house.index(start)
    for key, side in (("house", "A"), ("timed", "B")):
        levels = [timing["policy"]["cash"]] + [m[side] for m in timing["curve"]]
        row = performance(levels[offset:offset + len(common)])
        # A flat cash account is a valid control, not evidence of stock selection.
        row["cash_only"] = not any(e["event"] == "fill" and e["book"] == side and e["day"] <= end
                                   for e in timing["events"])
        books[key] = row
    return dict(status="ready", dates=common, books=books, **info)
