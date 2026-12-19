"""Public US listings, regular daily bars and corporate actions. Never signs in to a broker."""
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timedelta
import json
import math
import re
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import arena_runtime as f

DIRECTORY = "https://www.nasdaqtrader.com/dynamic/symdir/nasdaqtraded.txt"
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
PASSIVE = {"spy": "SPY", "qqq": "QQQ"}
NON_STOCK = re.compile(
    r"\b(warrants?|rights?|preferred|preference|units?|debentures?|notes?|bonds?|"
    r"test issue|closed.end fund|ETF|ETN|fund|acquisition rights)\b", re.I)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def fetch(url):
    for i in range(3):
        try:
            with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=18) as response:
                return response.read(8_000_000).decode("utf-8-sig")
        except (OSError, TimeoutError):
            if i == 2:
                raise
            time.sleep(i + 1)


def listings(text, session, now):
    lines = text.strip().splitlines()
    stamp = datetime.strptime(lines[-1].split("|")[0], "File Creation Time: %m%d%Y%H:%M").replace(tzinfo=f.NY)
    require(date.fromisoformat(session) - timedelta(days=4) <= stamp.date()
            and stamp <= f.stamp(now) + timedelta(minutes=10), "Stale or future US listing file")
    rows = csv.DictReader(lines[:-1], delimiter="|")
    eligible = {}
    for item in rows:
        s, name = item["Symbol"], item["Security Name"].strip()
        if (item["Listing Exchange"].strip() and item["ETF"] == item["Test Issue"] == "N"
                and item["NextShares"] != "Y" and not NON_STOCK.search(name)
                and re.fullmatch(r"[A-Z][A-Z0-9]{0,6}(?:\.[A-Z0-9]{1,3})?", s)):
            eligible[s] = name
    require(len(eligible) > 2000 and not set(PASSIVE.values()).intersection(eligible), "Incomplete symbol file")
    return eligible


def chart_url(symbol, first, session):
    require(re.fullmatch(r"[A-Z][A-Z0-9]{0,6}(?:\.[A-Z0-9]{1,3})?", symbol), "Unsafe ticker")
    start = int(f.stamp(first + "T00:00:00Z").timestamp())
    end = int(f.stamp(session + "T00:00:00Z").timestamp()) + 86400
    return CHART + symbol.replace(".", "-") + "?" + urlencode(dict(
        period1=start - 5*86400, period2=end, interval="1d", events="div,splits,capitalGains"))


def parse(symbol, payload, days, *, anchor=None, mark_only=False):
    """Restore earlier prices to their then-current share basis before applying split events."""
    result = payload["chart"]
    require(not result["error"] and len(result["result"]) == 1, "No chart for " + symbol)
    data = result["result"][0]
    meta = data["meta"]
    expected = "ETF" if symbol in PASSIVE.values() else "EQUITY"
    require(meta["symbol"] == symbol.replace(".", "-") and meta["instrumentType"] == expected
            and meta["currency"] == "USD" and meta["exchangeTimezoneName"] == "America/New_York"
            and meta["dataGranularity"] == "1d", "Wrong instrument " + symbol)
    actions = data.get("events", {})
    require(not set(actions) - {"splits", "dividends"} and len(data["indicators"]["quote"]) == 1,
            "Unrecognized corporate action or quote")
    quotes = data["indicators"]["quote"][0]
    records = {}
    for i, ts in enumerate(data["timestamp"]):
        day = datetime.fromtimestamp(ts, f.NY).date().isoformat()
        if day not in days:
            continue
        require(day not in records, "Duplicate daily bar")
        bar = {k: quotes[k][i] for k in ("open", "high", "low", "close", "volume")}
        # A verified holding may only need the closing print. Never pass a disputed
        # opening price to fill(), even if an order were to slip past the caller.
        disputed = ((mark_only or day == anchor)
                    and not bar["low"] <= bar["open"] <= bar["high"])
        if bar["close"] is None or (disputed and day != anchor):
            # Regular-market closing prints may be published shortly after the scheduled bell.
            close = f.stamp(f.session_times(day)["market_close_utc"])
            require(day == days[-1] and 0 <= meta["regularMarketTime"] - close.timestamp() <= 600
                    and meta["regularMarketVolume"] == bar["volume"]
                    and math.isclose(meta["regularMarketDayHigh"], bar["high"], abs_tol=.01)
                    and math.isclose(meta["regularMarketDayLow"], bar["low"], abs_tol=.01),
                    "Unconfirmed regular close for " + symbol)
            if bar["close"] is None:
                # A corroborated regular-session print can value an existing position.
                # When the opening price is disputed it is never available for execution.
                bar.update(close=f.number(meta["regularMarketPrice"], True), source="regularMarketPrice")
            else:
                require(math.isclose(meta["regularMarketPrice"], bar["close"], abs_tol=.01),
                        "Conflicting regular close for " + symbol)
        f.validate_bar(bar, close_only=disputed)
        if disputed:
            del bar["open"]
            bar["source"] = bar.get("source", "verified_close_only")
        records[day] = {**bar, "split": 1., "dividend": 0.}
    require(sorted(records) == days, "Missing completed daily price for " + symbol)
    for kind, rows in actions.items():
        for action in rows.values():
            day = datetime.fromtimestamp(action["date"], f.NY).date().isoformat()
            if day < days[0]:
                continue
            require(day in records, "Unexpected corporate action date")
            if kind == "splits":
                records[day]["split"] *= f.number(action["numerator"] / action["denominator"], True)
            else:
                records[day]["dividend"] += f.number(action["amount"], True)
    factor = 1.
    for day in reversed(days):
        bar = records[day]
        for k in ("open", "high", "low", "close", "dividend"):
            if k in bar:
                bar[k] = round(bar[k] * factor, 6)
        factor *= bar["split"]
        require(math.isfinite(factor), "Invalid split")
    return records


def prices(path, symbols, days, record, optional=False, *, anchor=None, marks_only=()):
    def lookup(s):
        file = path / (s + ".json")
        if record:
            try:
                data = json.loads(fetch(chart_url(s, days[0], days[-1])))
            except (OSError, ValueError) as exc:
                if not optional:
                    raise
                data = {"unavailable": type(exc).__name__}
            f.write_once(file, {"at": f.now(), "data": data})
        saved = f.read(file)
        try:
            return parse(s, saved["data"], days, anchor=anchor, mark_only=s in marks_only)
        except (ValueError, KeyError, TypeError, IndexError, ArithmeticError) as exc:
            if not optional:
                raise ValueError(f"{s} price verification failed: {exc}") from exc
            return None
    if not symbols:
        return {}
    ordered = sorted(symbols)
    if record:
        with ThreadPoolExecutor(max_workers=4) as pool:
            return dict(zip(ordered, pool.map(lookup, ordered)))
    return {s: lookup(s) for s in ordered}
