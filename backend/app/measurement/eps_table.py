"""Bind a historical adjusted EPS comparison to columns in a flattened filing.

Only fully labelled quarterly layouts are recognized. A random combination
of amounts in an exhibit is never evidence. Return the matched excerpt so the
review remains inspectable even if the judge did not quote the table verbatim.
"""
from decimal import Decimal
import re

_MONEY = r"\$\s*(\d+(?:\.\d+)?)"
_RATE = r"(\d+(?:\.\d+)?)\s*%"
_ROW = r"Diluted earnings per share\s+"
_SEQ = re.compile(
    r"\bNon-GAAP\s+\([^)]{1,85}\)\s+Q([1-4]) FY(\d{2,4}) Q([1-4]) FY(\d{2,4}) "
    r"Q([1-4]) FY(\d{2,4}) Q/Q\*? Y/Y\*?\s+(?:(?!GAAP|diluted earnings per share).){0,460}?"
    + _ROW + r"\s+".join([_MONEY]*3 + [_RATE]*2), re.I)
_BRIDGE = re.compile(
    r"Three Months Ended [A-Za-z]+ \d+, (\d{4}) (\d{4}) Percentage Change Y/Y Percentage Change Y/Y"
    r".{0,90}?As Reported \(GAAP\) Impact from [^$]{1,65}?As Adjusted \(non-GAAP\) "
    r"As Reported \(GAAP\) Impact from [^$]{1,65}?As Adjusted \(non-GAAP\) "
    r"GAAP Constant Currency Net Impact from [^$]{1,65}?Non-GAAP Non-GAAP Constant Currency "
    r"(?:(?!diluted earnings per share).){0,200}?" + _ROW +
    r"\s+".join([_MONEY, r"\$\(?[\d.]+\)?", _MONEY]*2 + [_RATE]*2 +
                [r"\$\(?[\d.]+\)?", _RATE, _RATE]), re.I)
_GAAP = re.compile(_ROW + r"\s+".join([_MONEY]*3 + [_RATE]*2), re.I)


# In a four-column reconciliation the first two amounts are the quarter.
# Require the repeated end dates, in order, and keep the full heading and
# footnotes with the row. Never search the whole exhibit for the amounts.
_Q_AND_YTD = re.compile(
    r"\bThree Months Ended (?:Six|Nine|Twelve) Months Ended "
    r"([A-Za-z]+ \d{1,2}, )(\d{4}) \1(\d{4}) \1\2 \1\3 "
    r"(?:(?!Months Ended|Years Ended|Non-GAAP net income per share - diluted).){0,5000}?"
    r"Non-GAAP net income per share - diluted\s*(?:\(\d+\)\s*)*" +
    r"\s+".join([_MONEY]*4), re.I)


def quarterly_tables(text):
    for m in _Q_AND_YTD.finditer(text):
        if int(m[2]) - int(m[3]) == 1:
            yield m


def _quarterly_claim(claim, facts):
    """Verify a single isolated adjusted EPS comparison, including a stated rate if present."""
    if not facts.url or not facts.filed:
        return None
    labels = list(re.finditer(r"\b(?:non[- ]GAAP|adjusted) diluted EPS\b", claim, re.I))
    if len(labels) != 1:
        return None
    label = labels[0]
    before = re.split(r"[,;—]|(?:\s(?:and|while)\s)", claim[:label.start()], flags=re.I)[-1]
    if re.search(r"quarter.over.quarter|qoq|sequential|months?|annual|year.ended|forecast|FY\d|"
                 r"guidance|(?:19|20)\d{2}|\bQ[1-4]\b|constant currency|declin|fell|down|loss", before, re.I):
        return None
    match = re.fullmatch(
        r"\s+(?:was\s+|of\s+)?" + _MONEY + r"\s+(?:vs\.?|versus)\s+" + _MONEY +
        r"(?:\s+\(\+?" + _RATE + r"\))?[.,]?",
        re.split(r"\s+(?:against|while)\s+(?:~?\d+(?:\.\d+)?%\s+)?(?:subscription )?revenue\b",
                 claim[label.end():].rstrip(), maxsplit=1, flags=re.I)[0],
        re.I)
    if not match:
        return None
    a, b, growth = match.groups()
    if Decimal(b) <= 0 or Decimal(a) <= Decimal(b):
        return None
    if growth:
        stated = Decimal(growth)
        if ((Decimal(a) / Decimal(b) - 1) * 100).quantize(stated) != stated:
            return None
    for ex in facts.excerpts:
        for m in quarterly_tables(ex):
            if (Decimal(m[4]), Decimal(m[5])) == (Decimal(a), Decimal(b)):
                return m[0]
    return None


def comparisons(facts):
    if not facts.url or not facts.filed:
        return
    for ex in facts.excerpts:
        for m in _SEQ.finditer(ex):
            q, y, pq, py, oq, oy, current, _, prior, _, growth = m.groups()
            if (q != oq or int(y) != int(oy)+1 or int(pq) != (int(q)-2) % 4 + 1
                    or int(py) != int(y) - int(q == "1")):
                continue
            earlier = ex[:m.start()]
            rows = list(_GAAP.finditer(earlier))
            gaap = None
            if len(rows) == 1 and re.search(r"(?<!non-)\bGAAP\b", earlier, re.I):
                gaap = rows[0][1]
            yield current, prior, growth, gaap, m[0]
        for m in _BRIDGE.finditer(ex):
            year, prior_year, gaap, current, _, prior, _, _, growth, _ = m.groups()
            if int(year) - int(prior_year) == 1:
                yield current, prior, growth, gaap, m[0]


def verified_comparison(claim, facts):
    """Narrow fallback for explicit year-over-year diluted EPS growth in USD."""
    quarterly = _quarterly_claim(claim, facts)
    if quarterly:
        return quarterly
    if re.search(r"quarter.over.quarter|sequential|q/q|qoq|constant currency|(?<!capex )guidance|forecast|"
                 r"year.ended|annual|full.year|FY\s*\d|\bQ[1-4]\b|\b20\d\d\b|"
                 r"declin|decreas|fell|down|negative|loss|from\s+\$|[-−]\s*(?:\$|\d)|[€£¥]", claim, re.I):
        return None
    match = re.search(r"\b(?:non[- ]GAAP|adjusted) diluted EPS\s+(?:was\s+|of\s+)?" +
                      _MONEY + r"\s+(?:vs\.?|versus)\s+" + _MONEY +
                      r"(?:\s+for the prior-year quarter)?,\s*(?:up\s+|\+)?" + _RATE, claim, re.I)
    if not match:
        return None
    values = list(map(Decimal, match.groups()))
    if set(map(Decimal, re.findall(_RATE, claim))) != {values[2]}:
        return None
    for current, prior, growth, gaap, excerpt in comparisons(facts):
        if values != list(map(Decimal, [current, prior, growth])) or values[0] <= values[1]:
            continue
        extra = claim[:match.start()] + claim[match.end():]
        if "stock-based" in claim.lower() and not any(
                re.search(r"historical non-GAAP .{0,50}updated to include stock-based compensation", e, re.I)
                for e in facts.excerpts):
            continue
        if re.search(r"\bexclud(?:es?|ing)\b", claim, re.I):
            continue
        if "$" in extra:
            other = re.search(r"(?<!non-)\bGAAP diluted EPS of " + _MONEY + r" exceeded the non-GAAP figure", extra, re.I)
            if (not other or not gaap or extra.count("$") != 1 or
                    Decimal(other[1]) != Decimal(gaap) or Decimal(gaap) <= values[0]):
                continue
        return excerpt
    return None
