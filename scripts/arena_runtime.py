"""Arena-only calendar, accounting primitives and append-only storage. Standard library only."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_EVEN
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
from zoneinfo import ZoneInfo

import arena_receipts as model

APP = Path(__file__).resolve().parents[1]
ROOT = APP / "backend/config/research/paper"
NY = ZoneInfo("America/New_York")

# Same calendar as the original 013 registration. https://www.nyse.com/trade/hours-calendars
HOLIDAYS = frozenset("""
2025-01-01 2025-01-09 2025-01-20 2025-02-17 2025-04-18 2025-05-26 2025-06-19
2025-07-04 2025-09-01 2025-11-27 2025-12-25
2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25 2026-06-19
2026-07-03 2026-09-07 2026-11-26 2026-12-25
2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 2027-07-05
2027-09-06 2027-11-25 2027-12-24 2028-01-17 2028-02-21 2028-04-14 2028-05-29
2028-06-19 2028-07-04 2028-09-04 2028-11-23 2028-12-25
""".split())
EARLY_CLOSES = frozenset("""
2025-07-03 2025-11-28 2025-12-24 2026-11-27 2026-12-24 2027-11-26 2028-07-03 2028-11-24
""".split())


def sessions(start, end):
    day, limit = map(date.fromisoformat, (start, end))
    if not date(2025, 1, 1) <= day < limit <= date(2029, 1, 1):
        raise ValueError("Extend the reviewed Arena calendar before continuing")
    out = []
    while day < limit:
        if day.weekday() < 5 and day.isoformat() not in HOLIDAYS:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def next_session(session):
    day = date.fromisoformat(session) + timedelta(days=1)
    for _ in range(10):
        if sessions(day.isoformat(), (day + timedelta(days=1)).isoformat()):
            return day.isoformat()
        day += timedelta(days=1)
    raise ValueError("No next session")


def utc(t):
    return t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def session_times(session):
    day = date.fromisoformat(session)
    if sessions(session, (day + timedelta(days=1)).isoformat()) != [session]:
        raise ValueError("Not a reviewed trading session")
    opened = datetime.combine(day, time(9, 30), NY)
    closed = datetime.combine(day, time(13 if session in EARLY_CLOSES else 16), NY)
    return dict(market_open_utc=utc(opened), market_close_utc=utc(closed),
                decision_time_utc=utc(closed + timedelta(hours=1)))


def stamp(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("Timestamp needs timezone")
    return t.astimezone(timezone.utc)


def now():
    return utc(datetime.now(timezone.utc))


def read(path):
    return json.loads(path.read_bytes())


def write_once(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def snapshot(path, value):
    """Only derived views may be replaced."""
    data = json.dumps(value, allow_nan=False)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as stream:
        stream.write(data)
    os.replace(stream.name, path)


def digest(obj):
    body = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(body.encode()).hexdigest()


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(folder):
    return {str(p.relative_to(folder)): checksum(p) for p in sorted(folder.rglob("*"))
            if p.is_file() and p.name not in {"seal.json", ".DS_Store"}}


def number(value, positive=False):
    if type(value) not in (int, float) or not math.isfinite(value) or (positive and value <= 0):
        raise ValueError("Invalid numeric value")
    return float(value)


def validate_bar(bar, *, close_only=False):
    for k in ("open", "high", "low", "close"):
        number(bar[k], positive=True)
    if not bar["low"] <= bar["close"] <= bar["high"] or (
            not close_only and not bar["low"] <= bar["open"] <= bar["high"]):
        raise ValueError("Invalid OHLC geometry")
    if type(bar["volume"]) is not int or bar["volume"] <= 0 or bar.get("interpolated"):
        raise ValueError("Invalid/synthetic share volume")


def money(value):
    return round(value + 0., 2)


def fee(qty, cfg):
    amount = max(Decimal(str(cfg["minimum_commission"])), Decimal(qty) * Decimal(str(cfg["commission_per_share"])))
    return float(amount.quantize(Decimal(".01"), rounding=ROUND_HALF_EVEN))


def fill_cash(qty, price, commission, buy):
    amount = Decimal(qty) * Decimal(str(price)) + (1 if buy else -1) * Decimal(str(commission))
    return float(amount.quantize(Decimal(".01"), rounding=ROUND_HALF_EVEN))


def equity(state):
    return money(state["cash"] + sum(p["quantity"] * p["last_close"] for p in state["positions"].values()))


def event(state, kind, **data):
    state["events"].append(dict(id=len(state["events"]) + 1, session=state["last_session"], kind=kind, **data))
