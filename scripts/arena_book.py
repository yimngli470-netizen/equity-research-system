"""Stock-only Arena accounting. Prospective orders and explicitly identified assumed fills."""
from copy import deepcopy
from math import floor, isclose

import arena_entries as entries
from arena_market import f, require, PASSIVE

RULES = dict(initial_cash=100_000, target_limit_pct=15, max_positions=12, slippage_bps=5,
             commission_per_share=.005, minimum_commission=1.)
money = f.money


def empty():
    return dict(cash=RULES["initial_cash"], positions={}, pending=[], history=[], events=[],
                last_session=None, realized_pnl=0., fees=0., slippage=0., dividends=0.)


def propose(state, report, marks, at, passive=False):
    """Convert target weights to fixed whole-share instructions. No sale proceeds are assumed."""
    day = f.next_session(state["last_session"])
    require(not state["pending"] and f.stamp(at) < f.stamp(f.session_times(day)["market_open_utc"]),
            "Late or duplicate instructions")
    return size_targets(state, report, marks, at, day, passive)


def size_targets(state, report, marks, at, day, passive=False, *, reviewed=None):
    """Shared sizing only. The caller enforces the applicable commitment window."""
    require(not state["pending"], "Duplicate instructions")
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
        qty = floor(f.equity(state) * row["target_pct"] / 100 / close) - current
        if not qty:
            checks.append(dict(symbol=s, status="not_ordered", reason="No whole-share change"))
            continue
        if not passive:
            require(s not in PASSIVE.values() and 0 <= row["target_pct"] <= RULES["target_limit_pct"],
                    "Invalid portfolio target")
        order = dict(symbol=s, quantity=abs(qty), action="buy" if qty > 0 else "sell", reference=close,
                     target_pct=row["target_pct"], committed_at=at, activation_session=day,
                     thesis=row["thesis"], invalidation=row["invalidation"])
        check = dict(symbol=s, status="pending")
        if reviewed is not None and current and row["action"] == "target":
            # Quotes can move during research. Never turn an add into a sale or a trim into a buy.
            before = reviewed["holdings"][s]["last_close"]
            intended = floor(reviewed["equity"] * row["target_pct"] / 100 / before) - current
            if intended * qty <= 0 or (qty < 0 and row.get("entry")):
                checks.append(dict(symbol=s, status="not_ordered", reason="No matching change at review price"))
                continue
        if reviewed is not None and qty > 0:
            entry = row.get("entry")
            if not entry:
                checks.append(dict(symbol=s, status="not_ordered", reason="Missing or invalid purchase case"))
                continue
            estimated, commission = trade_price(close, True), f.fee(qty, RULES)
            check["sizing_return_pct"] = entries.annual_return(
                entry["target_3y_usd"], f.fill_cash(qty, estimated, commission, True)/qty)
            if entries.exceeds_limit(entry, qty, estimated, commission):
                check.update(status="not_ordered", reason="Sizing cost exceeds entry limit or return hurdle")
                checks.append(check)
                continue
            order["entry"] = entry
        state["pending"].append(order)
        checks.append(check)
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
        f.event(state, "split", symbol=symbol, ratio=factor)
    if p and row["dividend"]:
        require(row["dividend"] <= .15 * p["last_close"]/factor, "Special distribution requires review")
        amount = money(p["quantity"] * row["dividend"])
        state["cash"] = money(state["cash"] + amount)
        state["dividends"] = money(state["dividends"] + amount)
        f.event(state, "dividend", symbol=symbol, amount=amount)


def purchase(state, order, qty, cost):
    """Post a funded purchase, preserving the original thesis across additions."""
    require(qty > 0 and 0 < cost <= state["cash"], "Unfunded purchase")
    state["cash"] = money(state["cash"] - cost)
    p = state["positions"].setdefault(order["symbol"], dict(
        entry_session=state["last_session"], quantity=0, cost_basis=0.,
        thesis=order["thesis"], invalidation=order["invalidation"]))
    if not p["quantity"] and "entry" in order:
        p["original_entry"] = order["entry"]
    p["quantity"] += qty
    p["cost_basis"] = money(p["cost_basis"] + cost)


def fill(state, order, ref):
    day = state["last_session"]
    require(order["activation_session"] == day and
            f.stamp(order["committed_at"]) < f.stamp(f.session_times(day)["market_open_utc"]),
            "Unmatched fill date")
    settle(state, order, ref)


def trade_price(ref, buying):
    return round(ref * (1 + (1 if buying else -1)*RULES["slippage_bps"]/10000), 8)


def settle(state, order, ref, *, print_at=None):
    """Post the same costs for both execution policies, after the time checks."""
    s, quantity = order["symbol"], order["quantity"]
    buying = order["action"] == "buy"
    price = trade_price(ref, buying)
    p = state["positions"].get(s)
    if buying:
        qty = min(quantity, floor(state["cash"]/price))
        while qty and f.fill_cash(qty, price, f.fee(qty, RULES), True) > state["cash"]:
            qty -= 1
        if print_at and qty:
            # Cash clipping can increase the per-share cost of the minimum fee.
            require(order.get("entry"), "Missing committed entry case")
            if entries.exceeds_limit(order["entry"], qty, price, f.fee(qty, RULES)):
                f.event(state, "unfilled", symbol=s, quantity=quantity, reference=ref, print_at=print_at,
                        reason="Fill cost exceeds entry limit or return hurdle")
                return
        if qty < quantity:
            f.event(state, "unfilled", symbol=s, quantity=quantity - qty,
                    reason="Available cash" if print_at else "Available cash at open")
        if not qty:
            return
        fee = f.fee(qty, RULES)
        cost = f.fill_cash(qty, price, fee, True)
        purchase(state, order, qty, cost)
        change, pnl = -cost, None
    else:
        qty = quantity
        require(p and 0 < qty <= p["quantity"], "Oversell")
        fee = f.fee(qty, RULES)
        change = f.fill_cash(qty, price, fee, False)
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
    f.event(state, order["action"] + "_fill", symbol=s, quantity=qty, price=price, reference=ref,
              fee=fee, cash_change=change, net_pnl=pnl, committed_at=order["committed_at"])
    if print_at:
        state["events"][-1].update(method="intraday", print_at=print_at, source="Yahoo regularMarketPrice")


def audit(state):
    cash, shares, fees = RULES["initial_cash"], {}, 0.
    for event in state["events"]:
        s, kind = event["symbol"], event["kind"]
        if kind in ("buy_fill", "sell_fill"):
            qty = event["quantity"]
            charges = f.fee(qty, RULES)
            if event.get("method") == "session_average":
                # The assumed price is exactly the mean. Charge friction separately, once.
                friction = money(qty * event["price"] * RULES["slippage_bps"] / 10000)
                require(kind == "buy_fill" and event["slippage_cost"] == friction, "Average cost mismatch")
                charges = money(charges + friction)
            change = f.fill_cash(qty, event["price"], charges, kind == "buy_fill")
            cash = money(cash + (change if kind == "sell_fill" else -change))
            fees = money(fees + f.fee(qty, RULES))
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
    require(abs(f.equity(state) - RULES["initial_cash"] - state["realized_pnl"]
                - state["dividends"] - gain) < .011, "P&L discrepancy")


def close_session(state, prices):
    day = state["last_session"]
    for s, p in state["positions"].items():
        p["last_close"] = prices[s][day]["close"]
    audit(state)
    eq = f.equity(state)
    state["history"].append(dict(session=day, equity=eq, cash=state["cash"],
                                 gross_fraction=1-state["cash"]/eq))


def advance(previous, prices, days, *, index_revisions=None):
    state = deepcopy(previous)
    start = state["last_session"]
    if start:
        require(days[0] == start, "Missing prior anchor")
        for s in set(state["positions"]) | {o["symbol"] for o in state["pending"]}:
            records = prices[s]
            anchor = records[start]["close"]
            p = state["positions"].get(s)
            ref = p["last_close"] if p else next(o["reference"] for o in state["pending"] if o["symbol"] == s)
            if not isclose(ref, anchor, abs_tol=.011, rel_tol=.00001):
                # A small index correction is diagnostic only. Never reprice a sealed close,
                # change a pending instruction or allow this exception for a stock.
                require(index_revisions is not None and s in PASSIVE.values() and p
                        and abs(ref - anchor) <= ref * .001, "Revised booked price for " + s)
                index_revisions.append(dict(session=start, booked=ref, provider=anchor))
    for day in days[1:] if start else days:
        require(not state["last_session"] or f.next_session(state["last_session"]) == day, "Session gap")
        state["last_session"] = day
        for s in sorted(set(state["positions"]) | {o["symbol"] for o in state["pending"]}):
            corporate_actions(state, s, prices[s][day])
        for o in sorted(state["pending"], key=lambda order: order["action"] == "buy"):
            fill(state, o, prices[o["symbol"]][day]["open"])
        state["pending"] = []
        close_session(state, prices)
    return state
