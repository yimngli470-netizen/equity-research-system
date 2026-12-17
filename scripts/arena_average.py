"""One user-authorized correction of a saved Astra report, separate from normal orders."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from math import floor, fsum
from urllib.parse import urlencode

import arena_book as book
import arena_market as market
from arena_managers import decode, receipt
from arena_market import f, require

SESSION = "2026-12-16"
DAY = "2026-12-17"
FOLDER = "dec17-average"
PRIOR = {
    "arena_book.py": "bf3dfd52aed4f7b2c5830b85d3f47fd65624b7e784b6a8cc5ef63d1332feee23",
    "arena_managers.py": "61d74a00dfcacac772713e14660c3ef2cbef1cca09abb38edf95d518b2a419d2",
    "paper_arena.py": "8567b04f52f351d26b6681e8fc3bc308b5e1d38ebe528657a835d7c5cddfb994",
}
eng = f.eng


def prior_protocol(current):
    # Check every unchanged dependency against the original launch, and pin the new
    # versions in the amendment. An unrelated source change still fails closed.
    hashes = dict(current["source"])
    del hashes["arena_average.py"]
    return dict(current, source={**hashes, **PRIOR})


def session_seconds():
    times = f.cal.session_times(DAY)
    return tuple(int(eng.stamp(times[k]).timestamp()) for k in ("market_open_utc", "market_close_utc"))


def minute_url(symbol):
    start, end = session_seconds()
    return market.CHART + symbol.replace(".", "-") + "?" + urlencode(
        dict(period1=start, period2=end, interval="1m", includePrePost="false"))


def minute_mean(symbol, payload, bar):
    chart = payload["chart"]
    require(not chart["error"] and len(chart["result"]) == 1, "Missing intraday chart")
    data = chart["result"][0]
    meta = data["meta"]
    require(meta["symbol"] == symbol.replace(".", "-") and meta["currency"] == "USD"
            and meta["instrumentType"] == "EQUITY" and meta["dataGranularity"] == "1m"
            and meta["exchangeTimezoneName"] == "America/New_York", "Wrong intraday instrument")
    start, end = session_seconds()
    regular = list(range(start, end, 60))
    # The vendor sometimes appends a summary print at 16:00. It is not a 391st minute.
    times = data["timestamp"]
    require(len(regular) == 390 and times in (regular, regular + [end])
            and len(data["indicators"]["quote"]) == 1, "Incomplete regular session for " + symbol)
    closes = data["indicators"]["quote"][0]["close"]
    require(len(closes) == len(times), "Misaligned intraday prices")
    values = [eng.number(v, True) for v in closes[:len(regular)]]
    price = round(fsum(values) / len(values), 8)
    require(bar["low"] <= price <= bar["high"] and bar["split"] == 1,
            "Unexpected average or split for " + symbol)
    return price


def quotes(path, symbols, buys, record):
    daily = market.prices(path/"prices", symbols, [SESSION, DAY], record)
    observations = [f.read(path/"prices"/(s+".json"))["at"] for s in symbols]

    def minutes(s):
        target = path/"minutes"/(s+".json")
        url = minute_url(s)
        if record:
            response = json.loads(market.fetch(url))
            f.write_once(target, dict(url=url, at=f.now(), data=response))
        saved = f.read(target)
        require(saved["url"] == url, "Intraday request changed")
        return saved["at"], minute_mean(s, saved["data"], daily[s][DAY])

    if record:
        with ThreadPoolExecutor(max_workers=3) as pool:
            rows = list(pool.map(minutes, buys))
    else:
        rows = list(map(minutes, buys))
    observations.extend(at for at, _ in rows)
    return daily, {s: row[1] for s, row in zip(buys, rows)}, observations


def assume(previous, decisions, prices, means, recorded):
    """Post only reconstructed purchases. Never create a fictitious pre-open commitment."""
    require(not previous["positions"] and not previous["pending"] and not previous["events"]
            and previous["cash"] == book.RULES["initial_cash"], "Expected original Astra cash balance")
    state = deepcopy(previous)
    state["last_session"] = DAY
    checks = []
    for row in decisions:
        symbol = row["symbol"]
        anchor = prices[symbol][SESSION]["close"]
        quantity = floor(eng.equity(previous) * row["target_pct"] / 100 / anchor)
        price = means[symbol]
        fee = eng.fee(quantity, book.RULES)
        friction = eng.money(quantity * price * book.RULES["slippage_bps"] / 10000)
        cost = eng.fill_cash(quantity, price, eng.money(fee + friction), True)
        book.purchase(state, row, quantity, cost)
        state["fees"] = eng.money(state["fees"] + fee)
        state["slippage"] = eng.money(state["slippage"] + friction)
        eng.event(state, "buy_fill", method="session_average", recorded_at=recorded,
                  symbol=symbol, quantity=quantity, price=price, reference=price, sizing_price=anchor,
                  fee=fee, slippage_cost=friction, cash_change=-cost, net_pnl=None)
        checks.append(dict(symbol=symbol, status="assumed", quantity=quantity, price=price,
                           sizing_price=anchor, fee=fee, slippage_cost=friction))
    book.close_session(state, prices)
    return state, checks


def continuation(root, head, current, states, memory, original, job, listed, *, issue=False):
    """Replay the failed submission in place in the timeline. Never ask the model again."""
    source = root/"days"/DAY
    dest = root/FOLDER
    path = root/"attempts"/FOLDER if issue else dest
    if issue:
        require(not dest.exists() and sorted(p.name for p in (root/"days").iterdir()) == [SESSION, DAY],
                "Average correction already issued or later decisions exist")
    else:
        seal = f.read(path/"seal.json")
        require(seal == dict(previous=head, hashes=f.files(path)), "Changed average correction seal")
    failure = f.read(source/"astra-failure.json")
    require(original["day"] == DAY and original["session"] == SESSION
            and all(v["last_session"] == SESSION for v in states.values())
            and failure["error"] == "Malformed citation" and not (source/"astra-accepted.json").exists()
            and original["jobs"]["astra"] == f.model.digest(job), "Wrong failed Astra review")
    response = receipt(source/"astra", job, original["at"], failure["at"])
    require(eng.stamp(failure["at"]).timestamp() < session_seconds()[0], "No pre-open evidence")
    report = decode(response["answer"], job)
    decisions = report["decisions"]
    require(len(decisions) == 10 and all(d["action"] == "target" and d["symbol"] in listed for d in decisions)
            and sum(d["target_pct"] for d in decisions) == 96, "Not the original eligible portfolio")
    buys = [row["symbol"] for row in decisions]
    symbols = set(buys) | set(market.PASSIVE.values())
    for state in states.values():
        symbols.update(state["positions"])
        symbols.update(o["symbol"] for o in state["pending"])
    deadline = eng.stamp(f.cal.session_times(eng.next_session(DAY))["market_open_utc"])
    if issue:
        require(session_seconds()[1] <= eng.stamp(f.now()).timestamp() < deadline.timestamp(),
                "Issue only after the close and before the next open")
        path.mkdir(parents=True, exist_ok=False)
    prices, means, observed = quotes(path, symbols, buys, issue)
    recorded = f.now() if issue else f.read(path/"result.json")["average_execution"]["recorded_at"]
    require(eng.stamp(recorded) < deadline and all(
        session_seconds()[1] <= eng.stamp(t).timestamp() <= eng.stamp(recorded).timestamp()
        for t in observed), "Invalid evidence window")
    note = dict(session=DAY, recorded_at=recorded, original_error=failure["error"],
                received_at=response["received_at"], method="session_average", minutes=390)
    accounts = {k:book.advance(s, prices, [SESSION, DAY]) for k,s in states.items() if k != "astra"}
    accounts["astra"], checks = assume(states["astra"], decisions, prices, means, recorded)
    recovered = dict(status="assumed", at=response["received_at"], report=report,
                     searches=len(response["web_calls"]), orders=[], checks=checks)
    memory["astra"] = dict(session=SESSION, **report, checks=checks)
    result = dict(average_execution=note, accounts=accounts, astra=recovered,
                  job_id=response["job_id"], protocol=current)
    if issue:
        f.write_once(path/"result.json", result)
        seal = dict(previous=head, hashes=f.files(path))
        f.write_once(path/"seal.json", seal)
        path.rename(dest)
    else:
        require(result == f.read(path/"result.json"), "Changed average correction or pinned protocol")
    return f.digest(seal), accounts
