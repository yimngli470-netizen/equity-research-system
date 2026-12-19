"""Market data admission only. Never run an analyst or submit an order here."""
from datetime import timedelta
import time
from urllib.error import URLError

from paper_technical_phase import f, require
from market_data_store import ValidationError
from robinhood_data_client import RobinhoodTransportError

MAX_ATTEMPTS = 3
SPACING = 300
# One 010 slot, one 011 slot, then the concurrent pair, plus two minutes.
# This is a cutoff for starting retries. The original per-call deadline still applies.
RESERVE = 3 * 630 + 120
MIN_PERCENT = 90
FIELDS = ("features", "raw_bars", "actions", "adjusted_histories")


def required(books):
    names = {"SPY"}
    for account in books:
        names.update(account["positions"])
        names.update(order["symbol"] for order in account["pending"])
    return names


def policy(cfg, gaps):
    """Project a single capture onto the qualified instruments. Preserve all risk buckets."""
    if not gaps:
        return cfg
    return dict(cfg, universe={s: group for s, group in cfg["universe"].items() if s not in gaps},
                context_symbols=[s for s in cfg["context_symbols"] if s not in gaps],
                excluded_unavailable_today=sorted(gaps))


def classify(cfg, gaps, needed):
    stocks, context = set(cfg["universe"]), set(cfg["context_symbols"])
    missing = set(gaps)
    require((missing | needed) <= stocks | context, "Unregistered symbol")
    blocked = sorted(missing & needed)
    too_many = [group for group, names in (("stocks", stocks), ("context", context))
                if len(names - missing) * 100 < MIN_PERCENT * len(names)]
    return dict(status="blocked" if blocked or too_many else "partial" if gaps else "complete",
                missing=sorted(gaps), required_missing=blocked, below_minimum=too_many,
                stocks=len(stocks - missing), context=len(context - missing))


def qualify(raw, session, cfg):
    """The provider collector keeps rejected bars in the source file. Never trade them."""
    require(raw["session"] == session, "Wrong market session")
    expected = set(cfg["universe"]) | set(cfg["context_symbols"])
    gaps = dict(raw["gaps"])
    require(set(gaps) <= expected and all(set(raw[k]) <= expected for k in FIELDS),
            "Unexpected market instrument")
    for symbol in sorted(expected):
        if symbol in gaps:
            # An unavailable feed is different from an explicit integrity failure.
            require(not any(reason in gaps[symbol] for reason in (
                "identity/currency mismatch", "Unhandled distribution", "Invalid split",
                "Invalid distribution")), "Corporate action requires review for " + symbol)
            continue
        if any(symbol not in raw[k] for k in FIELDS):
            gaps[symbol] = "Incomplete daily history, features or actions"
            continue
        bars = raw["raw_bars"][symbol]
        adjusted = raw["adjusted_histories"][symbol]
        if not bars or bars[-1]["session"] != session or len(adjusted) < 60 or adjusted[-1]["session"] != session:
            gaps[symbol] = "Missing daily observations"
            continue
        try:
            for bar in bars:
                f.eng.validate_bar(bar)
        except f.eng.PaperError as exc:
            gaps[symbol] = str(exc)
    # This view is complete for the effective policy. Retain all exclusions separately
    # in the control result, the shared policy, the day receipt and unfiltered captures.
    selected = {k: {s: v for s, v in raw[k].items() if s not in gaps} for k in FIELDS}
    return dict(raw, **selected, gaps={}, excluded=gaps)


def reconcile(prior, prices):
    """Compare overlap only for admitted symbols. Never drop a missing symbol's old pins."""
    previous = prior["booked_observations"]
    checks = {}
    for symbol, bars in prices["raw_bars"].items():
        first = bars[0]["session"]
        require(first <= prior["session"], "Nonoverlapping market history")
        checks[symbol] = {d: h for d, h in previous.get(symbol, {}).items() if d >= first}
        require(not previous.get(symbol) or checks[symbol], "Cannot reconcile returned history for " + symbol)
    f.base.verify_booked({"booked_observations": checks}, prices)


def booked(prior, prices):
    result = dict(prior["booked_observations"])
    first = prior["accounts"]["ai"]["history"][0]["session"]
    for symbol, bars in prices["raw_bars"].items():
        actions = prices["actions"][symbol]
        result[symbol] = {bar["session"]: f.digest({"bar": bar, "actions": [
            a for a in actions if a["session"] == bar["session"]]}) for bar in bars if bar["session"] >= first}
    return result


def now():
    return f.eng.stamp(f.now())


def collect(folder, session, cfg, prior, needed, deadline):
    """Up to three fresh snapshots. Only the last attempt can be used, with no splicing."""
    attempts = []
    cutoff = deadline - timedelta(seconds=RESERVE)
    for number in range(1, MAX_ATTEMPTS + 1):
        if attempts:
            earliest = f.eng.stamp(attempts[-1]["started"]) + timedelta(seconds=SPACING)
            if max(now(), earliest) >= cutoff:
                break
            time.sleep(max(0., (earliest - now()).total_seconds()))
            if now() >= cutoff:
                break
        # Runtime or ledger drift must never be retried as a data outage.
        binary = f.source.verified_runtime(f.read(f.source.AMENDMENT)["runtime"])
        if (attempts and now() >= cutoff) or now() >= deadline - timedelta(seconds=30):
            break
        attempt = folder / "captures" / str(number)
        stamp = f.now()
        f.write_once(attempt / "start.json", dict(at=stamp, session=session, number=number))
        try:
            raw = f.source.collect(attempt, session, cfg, binary)
        except (TimeoutError, ConnectionError, URLError, RobinhoodTransportError, ValidationError) as exc:
            # No usable snapshot in this attempt. Never fall back to earlier prices.
            prices = None
            result = dict(status="unavailable", error=type(exc).__name__)
        else:
            prices = qualify(raw, session, cfg)
            reconcile(prior, prices)
            result = classify(cfg, prices["excluded"], needed)
        receipt = dict(result, started=stamp, finished=f.now(), number=number)
        f.write_once(attempt / "outcome.json", receipt)
        attempts.append(receipt)
        if result["status"] == "complete":
            break
    if not attempts or now() >= deadline - timedelta(seconds=30):
        return None, attempts, "too_late"
    status = attempts[-1]["status"]
    return (prices if status in {"complete", "partial"} else None), attempts, status
