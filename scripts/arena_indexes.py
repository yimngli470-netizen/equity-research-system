"""Optional SPY / QQQ comparisons. No decisions, manager writes or dependencies on other studies."""
import json
from pathlib import Path

import arena_average as average
import arena_book as book
import arena_market as market
from arena_market import PASSIVE, f, require


def starting_account(root, key, days):
    """Continue the original buy-and-hold book at the cutover without duplicating any fill."""
    link = root / "independent.json"
    if not link.exists():
        return book.empty()
    boundary = f.model.load(link)["after"]
    if boundary == average.DAY and (root / average.FOLDER).exists():
        path = root / average.FOLDER
    elif boundary == days[0] and (root / "launch-receipt").exists():
        path = root / "launch-receipt"
    else:
        path = root / "days" / boundary
    return f.read(path / "result.json")["accounts"][key]


def advance(symbol, state, start, observation, revisions):
    through = observation["through"]
    first = state["last_session"] or start["session"]
    dates = f.sessions(first, f.next_session(through))
    require(dates[-1] == through and state["last_session"] != through, "Repeated index mark")
    bars = market.parse(symbol, observation["data"], dates)
    prices = {symbol: bars}
    if not state["last_session"]:
        # This fixed comparison is defined at inception, even if the first quote arrived late.
        state = book.advance(state, prices, [first])
        book.benchmark(state, symbol, bars[first]["close"], start["at"])
    if through != first:
        state = book.advance(state, prices, dates, index_revisions=revisions)
    return state


def project(root, folder, key, days, through, fetch):
    symbol = PASSIVE[key]
    path = root/"days"/days[0]/"start.json"
    if not path.exists():
        path = next((root/"portfolios").glob("*/days/" + days[0] + "/start.json"))
    start = f.model.load(path)
    state = starting_account(root, key, days)
    previous = f.digest(dict(symbol=symbol, initial=state, first=start["session"],
                             source=f.checksum(Path(__file__))))
    revisions = []
    records = folder / "quotes"
    for file in sorted(records.glob("*.json")):
        obs = f.model.load(file)
        require(obs["previous"] == previous and obs["symbol"] == symbol
                and file.stem == obs["through"] <= through, "Mismatched index receipt")
        state = advance(symbol, state, start, obs, revisions)
        previous = f.digest(obs)
    if state["last_session"] != through and fetch:
        url = market.chart_url(symbol, state["last_session"] or start["session"], through)
        data = json.loads(market.fetch(url))
        obs = dict(symbol=symbol, previous=previous, through=through, at=f.now(), data=data)
        try:
            state = advance(symbol, state, start, obs, revisions)
        except Exception:
            gap = folder/"gaps"/(through + "-" + f.digest(data)[:12] + ".json")
            if not gap.exists():
                f.write_once(gap, obs)
            raise
        records.mkdir(exist_ok=True)
        f.model.publish(records/(through + ".json"), obs)
        previous = f.digest(obs)
    require(state["last_session"] == through, "Waiting for index prices")
    return dict(symbol=symbol, head=previous, account=state, revisions=revisions)


def update(root, manager_head, days, through, *, fetch):
    results = {}
    for key in PASSIVE:
        folder = root / "indexes" / key
        try:
            folder.mkdir(parents=True, exist_ok=True)
            view = project(root, folder, key, days, through, fetch)
            view["manager_head"] = manager_head
            f.snapshot(folder/"dashboard.json", dict(record=view, digest=f.digest(view)))
            results[key] = dict(through=through, equity=f.equity(view["account"]),
                                revisions=view["revisions"])
        except Exception as exc:
            # Even a permissions failure on one comparison must not prevent publishing its peer.
            results[key] = dict(unavailable=str(exc)[:180] or type(exc).__name__)
            try:
                f.snapshot(folder/"dashboard.json", results[key])
            except OSError:
                pass
    return results
