"""Conservative numeric checks against the issuer passages saved with a forecast.

Only compare the immediately following fiscal quarter. Do not extrapolate an
annual outlook or silently substitute adjusted, organic or segment measures.
"""
import re

from .audit import numeric

_QUARTER = re.compile(r"\b(?:(first|second|third|fourth) quarter(?: of)?(?: fiscal(?: year)?)? |F?Q([1-4])\s*[- ]?\s*(?:FY\s*)?)(20\d\d|\d\d)\b", re.I)
_AMOUNT = r"\$\s*([\d,]+(?:\.\d+)?)\s*(billion|million|bn|[bm]\b)?"
_RANGE = re.compile(
    r"\b(total revenue|revenue|net sales|operating income|(?:diluted )?earnings per share|(?:diluted )?EPS)"
    r"(?:\s+(?:is|are|expected|to|be|of|between|at|least|approximately))*\s*:?\s*" +
    _AMOUNT + r"\s*,?\s*(?:(plus or minus|±|\+/-|to|and|[-–])\s*(?:" + _AMOUNT + r"|([\d.]+)%))?", re.I)
_SCALE = {"million": 1e6, "m": 1e6, "billion": 1e9, "b": 1e9, "bn": 1e9}


def ranges(text, expected):
    text = " ".join(text.split())
    for quarter in _QUARTER.finditer(text):
        word, digit, year = quarter.groups()
        number = int(digit) if digit else "first second third fourth".split().index(word.lower()) + 1
        if (number, int(year[-2:])) != expected:
            continue
        section = text[quarter.end():quarter.end()+700]
        section = re.split(r"(?i)\b(?:full year|updated fiscal year|previous guidance|business segment results|reconciliation of|for the year)\b", section)[0]
        other = _QUARTER.search(section)
        if other:
            section = section[:other.start()]
        for match in _RANGE.finditer(section):
            prefix = section[:match.start()]
            # A compact GAAP-first table can put the second column heading
            # immediately before the shared row label. Require two numeric bands.
            paired = (re.search(r"(?i)(?<!non-)(?<!non )\bGAAP\s+Non[- ]GAAP\s*$", prefix)
                      and re.match(r"\s*\$[\d,.]+\s*(?:to|–|-|±)\s*\$[\d,.]+", section[match.end():], re.I))
            if not paired and re.search(r"(?i)\b(?:non[- ]?gaap|adjusted|subscription|organic|segment|net|remaining|services|product|constant.currency|prior|year.ago|unit)\s*$", prefix):
                continue
            name, v, u, op, w, unit, percent = match.groups()
            key = {"operating income": "operating_income", "revenue": "revenue",
                   "total revenue": "revenue", "net sales": "revenue"}.get(name.lower(), "eps")
            if key == "eps":
                if u or unit or re.search(r"(?i)\bnon[- ]?gaap\b", prefix) and not re.search(
                        r"(?i)(?<!non-)(?<!non )\bGAAP\b.{0,30}\bnon[- ]?GAAP\b", prefix):
                    continue
                scale = 1
            else:
                scale = _SCALE.get((u or unit or "").lower())
                if not scale and re.search(r"(?i)\bin millions\b", section):
                    scale = 1e6
                if not scale or u and unit and u.lower() != unit.lower():
                    continue
            lo = float(v.replace(",", "")) * scale
            hi = float(w.replace(",", "")) * scale if w else None
            if op in ("±", "+/-") or (op or "").lower() == "plus or minus":
                delta = lo * float(percent) / 100 if percent else hi
                if delta is None:
                    continue
                lo, hi = lo - delta, lo + delta
            elif hi is None and "at least" not in match.group().lower():
                continue
            if hi is None or hi >= lo:
                yield key, (lo, hi)


def compare_guidance(audit, previous, guidance, base):
    m = re.fullmatch(r"Q([1-4]) FY(\d{4})", previous or "")
    if not m:
        return
    q, y = map(int, m.groups())
    period = (q % 4 + 1, (y + (q == 4)) % 100)
    by_date = {}
    for source in guidance:
        for key, band in ranges(" ".join(source.get("quotes") or []), period):
            by_date.setdefault(key, {}).setdefault(source.get("date", ""), {})[band] = source.get("source")
    for key, history in by_date.items():
        day = max(history)
        if len(history[day]) != 1:
            audit.add("gap", "ambiguous_guidance", f"Multiple {key} ranges for the same quarter on {day}.")
            continue
        (lo, hi), url = next(iter(history[day].items()))
        value = base.get(key)
        if not numeric(value):
            continue
        audit.measures.setdefault("guidance", {})[key] = dict(low=lo, high=hi, forecast=value,
                                                               date=day, source=url)
        tolerance = .005 if key == "eps" else 1
        if value < lo - tolerance or hi is not None and value > hi + tolerance:
            band = f"${lo:,.2f}–${hi:,.2f}" if hi is not None else f"at least ${lo:,.2f}"
            metric = "EPS" if key == "eps" else key.replace("_", " ")
            audit.add("review", "guidance_range", f"Q{period[0]} FY{period[1]:02d} base {metric} ${value:,.3f} lies outside the {day} issuer range of {band}. Explain the difference.")
