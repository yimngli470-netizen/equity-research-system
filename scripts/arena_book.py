"""Stock-only Arena accounting. Prospective orders and explicitly identified assumed fills."""
from copy import deepcopy
from math import floor, isclose

from arena_market import f, require, PASSIVE

RULES = dict(initial_cash=100_000, target_limit_pct=15, max_positions=12, slippage_bps=5,
             commission_per_share=.005, minimum_commission=1.)
eng = f.eng
money = eng.money


def empty():
    return dict(cash=RULES["initial_cash"], positions={}, pending=[], history=[], events=[],
                last_session=None, realized_pnl=0., fees=0., slippage=0., dividends=0.)


def propose(state, report, marks, at, passive=False):
    """Convert target weights to fixed whole-share instructions. No sale proceeds are assumed."""
    day = eng.next_session(state["last_session"])
    require(not state["pending"] and eng.stamp(at) < eng.stamp(f.cal.session_times(day)["market_open_utc"]),
            "Late or duplicate instructions")
    checks = []
    for row in report["decisions"]:
        s = row["symbol"]
        held = state["positions"].get(s, {})
        current = held.get("quantity", 0)
        if row["action"] == "hold":
            checks.append(dict(symbol=s, status="hold"))
            continue
        if s not in marks:
            checks.append(dict(symbol=s, status="not_ordered", reason="Listing or price unverified"))
            continue
        close = marks[s]
        qty = floor(eng.equity(state) * row["target_pct"] / 100 / close) - current
        if not qty:
            checks.append(dict(symbol=s, status="not_ordered", reason="No whole-share change"))
            continue
        if not passive:
            require(s not in PASSIVE.values() and 0 <= row["target_pct"] <= RULES["target_limit_pct"],
                    "Invalid portfolio target")
        order = dict(symbol=s, quantity=abs(qty), action="buy" if qty > 0 else "sell", reference=close,
                     target_pct=row["target_pct"], committed_at=at, activation_session=day,
                     thesis=row["thesis"], invalidation=row["invalidation"])
        state["pending"].append(order)
        checks.append(dict(symbol=s, status="pending"))
    return checks


def benchmark(state, symbol, close, at):
    if not state["positions"] and not state["events"]:
        row = dict(symbol=symbol, target_pct=100, action="target",
                   thesis="Passive buy and hold", invalidation="End of comparison")
        propose(state, {"decisions": [row]}, {symbol: close}, at, passive=True)


def corporate_actions(state, symbol, row):
    p = state["positions"].get(symbol)
    factor = row["split"]
    if factor != 1:
        for item in ([p] if p else []) + [o for o in state["pending"] if o["symbol"] == symbol]:
            units = item["quantity"] * factor
            require(abs(units - round(units)) < 1e-7, "Fractional split requires review")
            item["quantity"] = round(units)
        eng.event(state, "split", symbol=symbol, ratio=factor)
    if p and row["dividend"]:
        require(row["dividend"] <= .15 * p["last_close"]/factor, "Special distribution requires review")
        amount = money(p["quantity"] * row["dividend"])
        state["cash"] = money(state["cash"] + amount)
        state["dividends"] = money(state["dividends"] + amount)
        eng.event(state, "dividend", symbol=symbol, amount=amount)


def purchase(state, order, qty, cost):
    """Post a funded purchase, preserving the original thesis across additions."""
    require(qty > 0 and 0 < cost <= state["cash"], "Unfunded purchase")
    state["cash"] = money(state["cash"] - cost)
    p = state["positions"].setdefault(order["symbol"], dict(
        entry_session=state["last_session"], quantity=0, cost_basis=0.,
        thesis=order["thesis"], invalidation=order["invalidation"]))
    p["quantity"] += qty
    p["cost_basis"] = money(p["cost_basis"] + cost)


def fill(state, order, ref):
    s, quantity = order["symbol"], order["quantity"]
    day = state["last_session"]
    require(order["activation_session"] == day and
            eng.stamp(order["committed_at"]) < eng.stamp(f.cal.session_times(day)["market_open_utc"]),
            "Unmatched fill date")
    buying = order["action"] == "buy"
    price = round(ref * (1 + (1 if buying else -1)*RULES["slippage_bps"]/10000), 8)
    p = state["positions"].get(s)
    if buying:
        qty = min(quantity, floor(state["cash"]/price))
        while qty and eng.fill_cash(qty, price, eng.fee(qty, RULES), True) > state["cash"]:
            qty -= 1
        if qty < quantity:
            eng.event(state, "unfilled", symbol=s, quantity=quantity - qty, reason="Available cash at open")
        if not qty:
            return
        fee = eng.fee(qty, RULES)
        cost = eng.fill_cash(qty, price, fee, True)
        purchase(state, order, qty, cost)
        change, pnl = -cost, None
    else:
        qty = quantity
        require(p and 0 < qty <= p["quantity"], "Oversell")
        fee = eng.fee(qty, RULES)
        change = eng.fill_cash(qty, price, fee, False)
        basis = money(p["cost_basis"]*qty/p["quantity"])
        pnl = money(change - basis)
        state["realized_pnl"] = money(state["realized_pnl"] + pnl)
        state["cash"] = money(state["cash"] + change)
        p["cost_basis"] = money(p["cost_basis"] - basis)
        p["quantity"] -= qty
        if not p["quantity"]:
            del state["positions"][s]
    state["fees"] = money(state["fees"] + fee)
    state["slippage"] = money(state["slippage"] + qty*abs(ref-price))
    eng.event(state, order["action"] + "_fill", symbol=s, quantity=qty, price=price, reference=ref,
              fee=fee, cash_change=change, net_pnl=pnl, committed_at=order["committed_at"])


def audit(state):
    cash, shares, fees = RULES["initial_cash"], {}, 0.
    for event in state["events"]:
        s, kind = event["symbol"], event["kind"]
        if kind in ("buy_fill", "sell_fill"):
            qty = event["quantity"]
            charges = eng.fee(qty, RULES)
            if event.get("method") == "session_average":
                # The assumed price is exactly the mean. Charge friction separately, once.
                friction = money(qty * event["price"] * RULES["slippage_bps"] / 10000)
                require(kind == "buy_fill" and event["slippage_cost"] == friction, "Average cost mismatch")
                charges = money(charges + friction)
            change = eng.fill_cash(qty, event["price"], charges, kind == "buy_fill")
            cash = money(cash + (change if kind == "sell_fill" else -change))
            fees = money(fees + eng.fee(qty, RULES))
            shares[s] = shares.get(s, 0) + (qty if kind == "buy_fill" else -qty)
        elif kind == "split":
            shares[s] = round(shares.get(s, 0)*event["ratio"])
        elif kind == "dividend":
            cash = money(cash + event["amount"])
        else:
            require(kind == "unfilled", "Unknown event")
        require(cash >= 0 and shares.get(s, 0) >= 0, "Negative cash or short position")
    positions = state["positions"]
    require(cash == state["cash"] and fees == state["fees"]
            and {k: v for k, v in shares.items() if v} == {k: p["quantity"] for k, p in positions.items()},
            "Cash, commission or share discrepancy")
    gain = sum(p["quantity"]*p["last_close"] - p["cost_basis"] for p in positions.values())
    require(abs(eng.equity(state) - RULES["initial_cash"] - state["realized_pnl"]
                - state["dividends"] - gain) < .011, "P&L discrepancy")


def close_session(state, prices):
    day = state["last_session"]
    for s, p in state["positions"].items():
        p["last_close"] = prices[s][day]["close"]
    audit(state)
    eq = eng.equity(state)
    state["history"].append(dict(session=day, equity=eq, cash=state["cash"],
                                 gross_fraction=1-state["cash"]/eq))


def advance(previous, prices, days):
    state = deepcopy(previous)
    start = state["last_session"]
    if start:
        require(days[0] == start, "Missing prior anchor")
        for s in set(state["positions"]) | {o["symbol"] for o in state["pending"]}:
            records = prices[s]
            anchor = records[start]["close"]
            p = state["positions"].get(s)
            ref = p["last_close"] if p else next(o["reference"] for o in state["pending"] if o["symbol"] == s)
            require(isclose(ref, anchor, abs_tol=.011, rel_tol=.00001), "Revised booked price for " + s)
    for day in days[1:] if start else days:
        require(not state["last_session"] or eng.next_session(state["last_session"]) == day, "Session gap")
        state["last_session"] = day
        for s in sorted(set(state["positions"]) | {o["symbol"] for o in state["pending"]}):
            corporate_actions(state, s, prices[s][day])
        for o in sorted(state["pending"], key=lambda order: order["action"] == "buy"):
            fill(state, o, prices[o["symbol"]][day]["open"])
        state["pending"] = []
        close_session(state, prices)
    return state
