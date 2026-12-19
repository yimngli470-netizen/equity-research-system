"""Timestamped US regular-session prints for paper fills. No brokerage or paid feed."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import time
from urllib.request import Request, urlopen

import arena_market as market
from arena_market import f, require

AGE = timedelta(seconds=60)
EXPIRY = timedelta(seconds=90)
DELAYS = (0, 4, 8, 12, 16)
BAD_DATA = (ValueError, KeyError, IndexError, TypeError, ArithmeticError, OSError, AttributeError)


def bounds(day):
    hours = f.session_times(day)
    return tuple(f.stamp(hours[key]) for key in ("market_open_utc", "market_close_utc"))


def read_print(symbol, day, payload, received, *, after=None):
    """Use the timestamped regular price, never the close of a partial daily/minute bar."""
    data = payload["chart"]
    require(data["error"] is None and len(data["result"]) == 1, "Missing chart")
    result = data["result"][0]
    meta = result["meta"]
    require(symbol not in market.PASSIVE.values() and meta["symbol"] == symbol.replace(".", "-")
            and meta["instrumentType"] == "EQUITY" and meta["currency"] == "USD"
            and meta["exchangeTimezoneName"] == "America/New_York" and meta["dataGranularity"] == "1d"
            and meta.get("exchangeDataDelayedBy", 0) == 0, "Wrong or delayed instrument")
    opened, close = bounds(day)
    session = meta["currentTradingPeriod"]["regular"]
    require(session["start"] == opened.timestamp() and session["end"] == close.timestamp(),
            "Wrong regular session")
    ts = meta["regularMarketTime"]
    require(type(ts) is int and opened.timestamp() <= ts < close.timestamp(), "Outside regular session")
    at = datetime.fromtimestamp(ts, timezone.utc)
    require(at <= received < close and received - at <= AGE and (after is None or at > after),
            "Old, future or pre-order price")
    price = f.number(meta["regularMarketPrice"], True)
    require(f.number(meta["regularMarketDayLow"], True) <= price <= f.number(meta["regularMarketDayHigh"], True)
            and type(meta["regularMarketVolume"]) is int and meta["regularMarketVolume"] > 0,
            "Invalid print or volume")
    return dict(price=price, at=f.utc(at))


def opening(day, data, pending):
    """Extract today's actions. Only the grandfathered orders need an opening bar."""
    times = data["timestamp"]
    require(datetime.fromtimestamp(times[-1], f.NY).date().isoformat() == day, "Wrong trading day")
    row = dict(split=1., dividend=0.)
    actions = data.get("events", {})
    require(not set(actions) - {"splits", "dividends"}, "Unexpected action")
    for kind, entries in actions.items():
        for event in entries.values():
            event_day = datetime.fromtimestamp(event["date"], f.NY).date().isoformat()
            require(event_day <= day, "Future action")
            if event_day == day:
                if kind == "splits":
                    row["split"] *= f.number(event["numerator"], True) / f.number(event["denominator"], True)
                else:
                    row["dividend"] += f.number(event["amount"], True)
    row["dividend"] = round(row["dividend"], 6)
    if pending:
        quote = data["indicators"]["quote"][0]
        bar = {k: quote[k][-1] for k in ("open", "low", "high", "volume")}
        bar["close"] = data["meta"]["regularMarketPrice"]
        f.validate_bar(bar)
        row["open"] = round(bar["open"], 6)
    return row


def request(symbol, day, at):
    # End the query at request time. Avoid accidentally reusing a cached pre-order response.
    url = market.chart_url(symbol, day, day)
    before, parameters = url.split("&period2=")
    url = before + f"&period2={int(at.timestamp())+1}&" + parameters.split("&", 1)[1]
    with urlopen(Request(url, headers={"User-Agent":"Mozilla/5.0", "Cache-Control":"no-cache"}),
                 timeout=5) as response:
        return json.loads(response.read(1_000_000))


def capture(folder, symbols, day, since, deadline, *, after=None):
    """Archive attempts including failures. The first admissible observation wins."""
    def collect(symbol):
        rows = []
        for delay in DELAYS:
            if f.stamp(f.now()) + timedelta(seconds=delay) >= deadline:
                break
            if delay:
                time.sleep(delay)
            sent = f.stamp(f.now())
            if sent >= deadline:
                break
            require(sent >= since, "Clock moved backwards")
            try:
                data = request(symbol, day, sent)
            except Exception as exc:
                data = {"unavailable": type(exc).__name__}
            received = f.stamp(f.now())
            rows.append(dict(requested=f.utc(sent), received=f.utc(received), data=data))
            if received >= deadline:
                break
            try:
                read_print(symbol, day, data, received, after=after)
                break
            except BAD_DATA:
                continue
        f.write_once(folder/(symbol + ".json"), rows)
    if symbols:
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(collect, sorted(symbols)))


def batch(folder, symbols, day, since, deadline, until, *, after=None, actions_for=None):
    """Recompute prices from retained evidence. Missing or expired prints cannot execute."""
    prices, actions = {}, {}
    for symbol in sorted(symbols):
        rows = f.read(folder/(symbol + ".json"))
        require(len(rows) <= len(DELAYS), "Too many quote attempts")
        prior = since
        for i, row in enumerate(rows):
            sent, received = f.stamp(row["requested"]), f.stamp(row["received"])
            require(prior <= sent < deadline and sent <= received <= until, "Quote clock mismatch")
            prior = received
            if received >= deadline:
                continue
            try:
                quote = read_print(symbol, day, row["data"], received, after=after)
            except BAD_DATA:
                continue
            require(i == len(rows)-1, "Skipped a valid price")
            if after is None and until - f.stamp(quote["at"]) > AGE:
                continue
            prices[symbol] = quote
            if actions_for is not None:
                data = row["data"]["chart"]["result"][0]
                actions[symbol] = opening(day, data, symbol in actions_for)
    return prices, actions
