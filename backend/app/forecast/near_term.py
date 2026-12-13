"""Dated, first-quarter-only assumptions. Never infer GAAP from an adjusted range."""
import re

from app.reconciliation.audit import iso, numeric
from app.reconciliation.guidance import ranges

VERSION = "quarter-bridge-1"
_OUTLOOK = re.compile(r"\b(?:guidance|outlook|expects?|anticipates?|projects?|forecasts?)\b", re.I)
_STOP = re.compile(r"\b(?:withdr\w*|suspend\w*|rescind\w*|no longer provid\w*|superseded)\b", re.I)
_PREVIOUS = re.compile(r"\b(?:prior guidance|previous(?:ly)? (?:guidance|expected|forecast)|prior outlook|previous outlook)\b", re.I)
_GAAP = re.compile(r"(?<!non-)(?<!non )\bGAAP\b", re.I)
_ADJ = re.compile(r"\b(?:non[- ]?GAAP|adjusted|pro forma|operational EPS)\b", re.I)
_EPS = re.compile(r"\b(?:diluted (?:earnings per share|EPS)|GAAP EPS)(?:\s+(?:of|between|is|expected|to|be))*\s*:?\s*\$", re.I)
_ANNUAL = re.compile(r"\b(?:full[- ]year|for the year|annual (?:outlook|guidance)|fiscal year ending)\b", re.I)


def bands(previous, documents, cutoff):
    """Use individual original passages. Never concatenate unrelated table fragments.

    A numeric match in general prose is sufficient for an audit hint, but forcing a
    model input requires stronger identification of the period, outlook and basis.
    """
    match = re.fullmatch(r"Q([1-4]) FY(\d{4})", previous or "")
    if not match:
        return {}
    q, y = map(int, match.groups())
    expected = (q % 4 + 1, (y + (q == 4)) % 100)
    history = {}
    withdrawn = ""
    for doc in documents:
        day = doc.get("date")
        if not iso(day) or iso(day) > cutoff or not doc.get("source"):
            continue
        for pid, raw in (doc.get("passages") or {}).items():
            text = " ".join(raw.split()).replace("‑", "-").replace("–GAAP", "-GAAP")
            if _STOP.search(text) and _OUTLOOK.search(text):
                withdrawn = max(withdrawn, day)
            if not _OUTLOOK.search(text) or _PREVIOUS.search(text) or _ANNUAL.search(text):
                continue
            if re.search(r"\b(?:CAD|AUD|HKD|NZD|SGD|C\$|A\$|HK\$|S\$)", text):
                continue
            for name, (low, high) in ranges(text, expected):
                if name == "eps":
                    # For dual-column tables require GAAP first and a diluted EPS row.
                    eps = _EPS.search(text)
                    if not eps:
                        continue
                    prefix = text[:eps.start()+4]
                    gaap, adjusted = _GAAP.search(prefix), _ADJ.search(prefix)
                    if not gaap or (adjusted and adjusted.start() < gaap.start()):
                        continue
                    # An unrelated GAAP metric does not qualify an adjusted EPS row.
                    if adjusted and not re.search(r"GAAP(?:\s+\(\d\))?(?:\s+Outlook)?\s+Non[- ]GAAP", prefix, re.I):
                        continue
                    if not _OUTLOOK.search(prefix):
                        continue
                source = dict(source_id=doc.get("source_id"), passage_id=pid, source=doc["source"],
                              date=day, low=low, high=high)
                history.setdefault(name, {}).setdefault(day, {})[(low, high)] = source
    result = {}
    for name, events in history.items():
        day = max(events)
        if day <= withdrawn or len(events[day]) != 1:
            continue
        result[name] = next(iter(events[day].values()))
    return result


def from_review(previous, review, cutoff):
    """Limited offline comparison using only passages preserved by earlier reports."""
    docs = [dict(date=r.get("date"), source=r.get("source"), source_id=r.get("source_id"),
                 passages=dict(zip(r.get("passage_ids") or [], r.get("quotes") or []))) for r in review]
    return bands(previous, docs, cutoff)


def _outside(value, band, tolerance):
    return (value < band["low"] - tolerance or
            band["high"] is not None and value > band["high"] + tolerance)


def quarter_bridge(name, path, raw, revenue_anchor, starting_shares, guidance):
    """Return a transparent first-quarter income bridge, leaving quarters 2–12 alone."""
    sales = revenue_anchor * (1 + path.revenue_yoy[0])
    operating = sales * path.operating_margin[0]
    shares = starting_shares * (1 + path.share_change_qoq)
    factor = raw.get("next_quarter_net_factor")
    reason = raw.get("next_quarter_basis")
    explicit = factor is not None
    if explicit and (not numeric(factor) or not 0 <= factor <= 1.5 or
                     not isinstance(reason, str) or not reason.strip()):
        raise ValueError("A separate next-quarter net factor needs a finite value in [0, 1.5] and a basis.")
    factor = factor if explicit else path.net_factor
    basis = "quarter_assumption" if explicit else "normalized_fallback"
    original = operating * factor / shares
    departures, unresolved = {}, []
    bands_used = guidance if name == "base" else {}
    for key, band in bands_used.items():
        value = {"eps": original, "revenue": sales, "operating_income": operating}[key]
        if not _outside(value, band, .005 if key == "eps" else 1):
            continue
        exceptions = raw.get("guidance_departures")
        exception = exceptions.get(key) if isinstance(exceptions, dict) else None
        if (isinstance(exception, dict) and band.get("source_id")
                and exception.get("source_id") == band["source_id"]
                and exception.get("passage_id") == band["passage_id"]
                and isinstance(exception.get("reason"), str) and exception["reason"].strip()):
            departures[key] = exception["reason"].strip()
            continue
        # A cited departure may stand subject to judge review. Never force a
        # loss, one-sided outlook or implausible conversion into a ratio.
        if key == "eps" and band["high"] is not None and band["low"] > 0 and operating > 0:
            implied = (band["low"] + band["high"]) / 2 * shares / operating
            if 0 < implied <= 1.5:
                factor, basis = implied, "issuer_gaap_midpoint"
                continue
        unresolved.append(key)
    return dict(basis=basis, normalized_factor=path.net_factor, factor=factor,
                original_eps=round(original, 3), eps=round(operating * factor / shares, 3),
                reason=reason if explicit else None, guidance=bands_used, departures=departures,
                unresolved=sorted(unresolved))
