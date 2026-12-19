"""016. Deterministic matched paper books. Only a pending B order can request timing."""
import copy
import math

from .calendar import between, shift

POLICY = dict(version=1, cash=100000, lot=5000, fee=1, bps=5, trim=0.5, max_wait=10,
              history=60, model="gpt-6.3-astra", effort="high", validity_days=35)


def initial(through):
    return dict(through=through, last=None, seen={}, waiting={}, closes={}, spy=POLICY["cash"],
                books={side: dict(cash=POLICY["cash"], positions={}, orders=[], costs=0,
                                  peak=POLICY["cash"], drawdown=0, fills=0) for side in "AB"})


def equity(book):
    return round(book["cash"] + sum(book["positions"].values()), 6)


def carry(state):
    symbols = set(state["waiting"])
    for book in state["books"].values():
        symbols.update(book["positions"])
        symbols.update(o["symbol"] for o in book["orders"])
    return sorted(symbols)


def bar(snap, symbol, day):
    values = snap["bars"].get(symbol, {}).get(day)
    if not values or len(values) != 6 or not all(math.isfinite(v) and v > 0 for v in values):
        raise ValueError(f"Missing completed daily bar for {symbol} {day}")
    op, hi, lo, close, _, _ = values
    if not lo <= min(op, close) <= max(op, close) <= hi:
        raise ValueError(f"Inconsistent OHLC for {symbol} {day}")
    return values


def cost(amount):
    return round(POLICY["fee"] + amount * POLICY["bps"] / 10000, 6)


def settle(name, book, snap, prev, day, events):
    # Synthetic fractional total-return positions. Rebase with consecutive
    # adjusted closes from ONE vintage, then remove today's intraday move.
    positions = book["positions"]
    for symbol in sorted(positions):
        prior = bar(snap, symbol, prev)
        op, _, _, close, _, adjusted = bar(snap, symbol, day)
        positions[symbol] *= adjusted / prior[5] * op / close
    for order in book["orders"]:
        if order["day"] != day:
            raise ValueError("Opening order out of sequence")
        symbol, action = order["symbol"], order["action"]
        price = bar(snap, symbol, day)[0]
        if action == "buy":
            if symbol in positions:
                raise ValueError("Duplicate holding")
            if price >= order["target"]:
                events.append(dict(order, book=name, event="unfilled", price=price))
                continue
            signed = POLICY["lot"]
        else:
            signed = -positions[symbol] * (POLICY["trim"] if action == "reduce" else 1)
        fee = cost(abs(signed))
        book["cash"] = round(book["cash"] - signed - fee, 6)
        if book["cash"] < 0:
            raise ValueError("Paper overdraft")
        book["costs"] = round(book["costs"] + fee, 6)
        book["fills"] += 1
        if action == "sell":
            del positions[symbol]
        else:
            positions[symbol] = positions.get(symbol, 0) + signed
        events.append(dict(order, book=name, event="fill", price=price,
                           dollars=round(abs(signed), 6), fee=fee))
    book["orders"] = []
    for symbol in sorted(positions):
        values = bar(snap, symbol, day)
        positions[symbol] = round(positions[symbol] * values[3] / values[0], 6)
    value = equity(book)
    book["peak"] = max(value, book["peak"])
    book["drawdown"] = min(book["drawdown"], value / book["peak"] - 1)


def account(state, snap, day, events):
    prev = state["through"]
    for symbol, old in state["closes"].items():
        if not math.isclose(old, bar(snap, symbol, prev)[3], rel_tol=1e-5):
            raise ValueError(f"Review revised closing basis for {symbol} {prev}")
    for d in between(prev, day):
        for name, book in state["books"].items():
            settle(name, book, snap, prev, d, events)
        # A missing benchmark must not veto an urgent sale. Suppress a broken series.
        spy = snap["bars"].get("SPY", {})
        if state["spy"] is not None and prev in spy and d in spy:
            state["spy"] *= bar(snap, "SPY", d)[5] / bar(snap, "SPY", prev)[5]
        else:
            state["spy"] = None
        state["through"] = prev = d
        events.append(dict(event="mark", day=d, spy=round(state["spy"], 6) if state["spy"] else None,
                           **{k:equity(b) for k,b in state["books"].items()}))
    tracked = {s for b in state["books"].values() for s in b["positions"]}
    state["closes"] = {s:bar(snap, s, prev)[3] for s in sorted(tracked)}


def queue(state, name, order, events, why):
    book = state["books"][name]
    if order["action"] == "buy":
        reserved = sum(POLICY["lot"] + cost(POLICY["lot"])
                       for o in book["orders"] if o["action"] == "buy")
        if book["cash"] - reserved < POLICY["lot"] + cost(POLICY["lot"]):
            events.append(dict(order, book=name, event="no_cash"))
            return
    book["orders"].append(order)
    events.append(dict(order, book=name, event="order", reason=why))


def plan(previous, snap, day):
    """Commit A, urgent exits, and deterministic deadlines before consulting Astra."""
    if previous["last"] and previous["last"] >= day:
        raise ValueError("Replayed review")
    state, events = copy.deepcopy(previous), []
    account(state, snap, day, events)
    if state["through"] != shift(day, -1):
        raise ValueError("Prior session required")
    state["last"] = day
    opinions = snap["opinions"]
    active = set(snap["universe"])
    if set(opinions) != active | set(carry(previous)):
        raise ValueError("Incomplete coverage snapshot")
    candidates = {}
    for symbol in sorted(opinions):
        op = opinions[symbol]
        action = op["status"]
        wait = state["waiting"].get(symbol)
        if wait and (wait["action"] != action or (action == "buy" and symbol not in active)):
            events.append(dict(wait, day=day, event="cancel", book="B",
                               reason=action if symbol in active else "outside coverage"))
            del state["waiting"][symbol]
            wait = None
        if action not in ("buy", "reduce", "sell"):
            continue
        if action == "buy" and symbol not in active:
            continue
        fresh = state["seen"].get(symbol) != op["id"]
        if not fresh and not wait:
            continue
        order = dict(symbol=symbol, day=day, action=action, report=op["id"], run=op.get("run"),
                     first=wait["first"] if wait else day)
        if action == "buy":
            quote_day = op["quote_day"]
            history = snap["bars"].get(symbol, {})
            if (quote_day not in history or state["through"] not in history or
                    not math.isclose(bar(snap, symbol, quote_day)[3], op["quote"], rel_tol=.001)):
                events.append(dict(order, event="price_review", reason="Missing or changed price basis"))
                continue
            order["target"] = op["target"]
            if bar(snap, symbol, state["through"])[3] >= op["target"]:
                state["waiting"].pop(symbol, None)
                state["seen"][symbol] = op["id"]
                events.append(dict(order, event="cancel", reason="Target reached"))
                continue
        state["seen"][symbol] = op["id"]
        for name, book in state["books"].items():
            if (symbol in book["positions"]) == (action == "buy"):
                continue
            if name == "A" or action == "sell":
                if fresh:
                    queue(state, name, dict(order, first=day), events,
                          "Urgent House exit" if action == "sell" else "House at next open")
            elif day >= shift(order["first"], POLICY["max_wait"]):
                # Only a still valid, current House instruction can reach this line.
                state["waiting"].pop(symbol, None)
                queue(state, name, order, events, "Timing limit reached")
            elif action == "buy" and book["cash"] < POLICY["lot"] + cost(POLICY["lot"]):
                state["waiting"].pop(symbol, None)
                events.append(dict(order, event="no_cash", book="B"))
            else:
                state["waiting"][symbol] = order
                dates = [shift(day, -n) for n in range(POLICY["history"], 0, -1)]
                history = snap["bars"].get(symbol, {})
                if not all(d in history for d in dates):
                    events.append(dict(order, book="B", event="incomplete_chart"))
                    continue
                candidates[symbol] = dict(action=action, bars=[[d, *bar(snap, symbol, d)[:5]] for d in dates])
    for book in state["books"].values():
        for order in book["orders"]:
            symbol = order["symbol"]
            state["closes"][symbol] = bar(snap, symbol, state["through"])[3]
    return dict(state=state, events=events, candidates=candidates)


def job_for(pre):
    if not pre["candidates"]:
        return None
    fields = {"symbol": {"type":"string", "enum":sorted(pre["candidates"])},
              "timing":{"type":"string", "enum":["execute", "wait"]},
              "reason":{"type":"string"}, "trigger":{"type":"string"}}
    item = {"type":"object", "additionalProperties":False, "required":list(fields), "properties":fields}
    schema = {"type":"object", "additionalProperties":False, "required":["decisions"],
              "properties":{"decisions":{"type":"array", "items":item}}}
    prompt = dict(
        task="Time an already authorized paper action at the upcoming regular open. "
             "Use only these completed daily charts. No tools or outside information. "
             "For each buy consider whether a decline through support is still in progress "
             "or selling has stabilized or reversed. For a reduce consider whether upside "
             "momentum is intact or a topping pattern is emerging. Execute if there is no "
             "clear technical reason to delay. Never change the side, size or long-term thesis. "
             "Return each symbol exactly once. Give a short chart-based reason and a concrete "
             "price or volume condition to recheck, each under 300 characters.",
        upcoming_open=pre["state"]["last"], columns=["date","open","high","low","close","volume"],
        charts=pre["candidates"])
    return dict(kind="technical-paper-v1", model=POLICY["model"], effort=POLICY["effort"],
                prompt=prompt, schema=schema)


def finish(pre, answer):
    """Missing/failed calls remain explicitly unresolved. They are never analyst votes."""
    state, events = copy.deepcopy((pre["state"], pre["events"]))
    if answer is None:
        return state, events
    rows = answer.get("decisions") if isinstance(answer, dict) else None
    if (not isinstance(rows, list) or len(rows) != len(pre["candidates"])
            or set(answer) != {"decisions"}):
        raise ValueError("Incomplete timing answer")
    seen = set()
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"symbol","timing","reason","trigger"}
                or not all(isinstance(v, str) and v.strip() and len(v) <= 300 for v in row.values())
                or row["timing"] not in ("execute","wait") or row["symbol"] in seen
                or row["symbol"] not in pre["candidates"]):
            raise ValueError("Invalid timing decision")
        seen.add(row["symbol"])
    for row in sorted(rows, key=lambda r:r["symbol"]):
        symbol = row["symbol"]
        order = state["waiting"][symbol]
        events.append(dict(order, book="B", event="chart", **{k:v for k,v in row.items() if k != "symbol"}))
        if row["timing"] == "execute":
            del state["waiting"][symbol]
            queue(state, "B", order, events, "Astra timing")
            if order["action"] == "buy":
                state["closes"][symbol] = pre["candidates"][symbol]["bars"][-1][4]
    return state, events
