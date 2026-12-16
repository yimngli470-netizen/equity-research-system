"""Period-bound issuer evidence. Every accepted fragment retains the original exhibit text.

Only parse known column orders. Never match a bag of numbers across a release.
"""
from datetime import datetime
from decimal import Decimal
import re
from itertools import islice

from .eps_table import _consistent_growth

_D = r"\$\s*(\d+(?:\.\d+)?)"
_R = r"\+?(\d+(?:\.\d+)?)\s*%"
_PAIR = _D + r"\s+(?:vs\.?|versus)\s+" + _D
_CHANGE = _PAIR + r"\s*\(" + _R + r"\)"
_DASH = r"[-–—]"
_YEAR = r"(\d{2}|\d{4})"
_SIDE = re.compile(
    r"\bGAAP Non-GAAP \([^)]{1,95}\) (Q[1-4]|FY) " + _YEAR + r" \1 " + _YEAR +
    r" Change \1 \2 \1 \3 Change (?:(?! Change |diluted|Months Ended).){0,600}?"
    r"Earnings per common share " + _DASH + r" diluted "
    r"\$\s*[\d.]+\s+\$\s*[\d.]+\s+[+-]?[\d.]+\s*%\s+" + _D + " " + _D + " " + _R, re.I)
_COMBINED = re.compile(
    r"\bThree Months Ended ([A-Za-z]+ \d+,) (?:% Change )?(Six|Nine|Twelve) Months Ended \1 "
    r"(?:% Change )?(?:\([^)]{1,100}\) )?(\d{4}) (\d{4}) \3 \4 "
    r"(?:(?!Months Ended|Years Ended|Adjusted earnings per share|Non-GAAP diluted earnings per share).){0,1300}?"
    r"(?:Adjusted earnings per share " + _DASH + r" diluted " + _D + " " + _D + " " + _R +
    r" " + _D + " " + _D + " " + _R + r"|Non-GAAP diluted earnings per share " +
    " ".join([_D] * 4) + r")", re.I)
_QUARTER = re.compile(
    r"Three[- ]Month Periods Ended ([A-Za-z]+ \d+, \d{4}) ([A-Za-z]+ \d+, \d{4}) "
    r"(?:(?!Periods Ended|Months Ended|Diluted earnings per share:).){0,1400}?"
    r"Diluted earnings per share: GAAP " + _D + " " + _D + " Non-GAAP " + _D + " " + _D, re.I)
_GUIDE = re.compile(
    r"(?:Updated )?Fiscal Year (\d{4}) Guidance (?:(?!Guidance|Adjusted EPS).){0,340}?"
    r"Adjusted EPS: " + _D + " to " + _D + r"\*?, growth of " + _R + r" at the midpoint", re.I)
_EXTRA = re.compile(
    r"Adjusted EPS increased " + _R + " to " + _D + " from " + _D + r" in fiscal (\d{4})\."
    r".{0,480}? " + _R + r" adjusted EPS growth, excluding the 53\s*rd week\."
    r".{0,95}?fiscal (\d{4}) results had one additional week", re.I)
_OUTLOOK = re.compile(r"expect double-digit growth in adjusted EPS in fiscal (\d{4}), excluding "
                      r"the impact of the 53\s*rd week", re.I)
_CHARGE = re.compile(r"excluded restructuring charges resulting from (?:its |the )?(\d{4}) "
                     r"Restructuring Plan from [^.]{0,85}?Non-GAAP net income", re.I)
_ADD_BACK = re.compile(r"Restructuring charges \(\d+\) [1-9][\d,]* [—–-] [1-9][\d,]* [—–-] "
                       r"Adjustment for income taxes [^;]{0,100}?Non-GAAP net income", re.I)
_TABLES = (_SIDE, _COMBINED, _QUARTER, _GUIDE, _EXTRA, _OUTLOOK, _CHARGE, _ADD_BACK)


def spans(text):
    for rule in _TABLES:
        for m in islice(rule.finditer(text), 4):
            yield m.span()


def _rows(pattern, facts):
    return [m for ex in facts.excerpts for m in pattern.finditer(ex)]


def _only(pattern, facts):
    rows = _rows(pattern, facts)
    return rows[0] if len(rows) == 1 else None


def _equal(a, b):
    return tuple(map(Decimal, a)) == tuple(map(Decimal, b))


def _fiscal_pair(line, facts):
    m = re.fullmatch(r"(?:non-GAAP|adjusted) diluted EPS (?:of |was )?" + _CHANGE +
                     r" for (Q[1-4]) FY" + _YEAR + r" and " + _CHANGE + r" for FY\5[.]?", line, re.I)
    if not m:
        return
    proof = []
    for label, claim in [(m[4], m.group(1, 2, 3)), ("FY", m.group(6, 7, 8))]:
        matches = [r for r in _rows(_SIDE, facts) if r[1].upper() == label.upper()
                   and r[2][-2:] == m[5][-2:] and (int(r[2]) - int(r[3])) % 100 == 1]
        if len(matches) != 1 or not _consistent_growth(*claim) or not _equal(matches[0].group(4, 5, 6), claim):
            return
        proof.append(matches[0][0])
    return proof


def _combined(line, facts):
    # A highlights table and a reconciliation may both report the same row.
    # Require the dates, labels and every value (including YTD) to agree.
    rows = _rows(_COMBINED, facts)
    if len({m.groups() for m in rows}) != 1:
        return
    row = rows[-1]
    if int(row[3]) != int(row[4]) + 1:
        return
    if row[5]:
        quarter, ytd = row.group(5, 6, 7), row.group(8, 9, 10)
        claim = re.fullmatch(r"adjusted earnings per share " + _DASH + r" diluted (?:of |was )?" +
                             _CHANGE + r" for the quarter and " + _CHANGE + r" for " + row[2] +
                             r" months[.]?", line, re.I)
        if (claim and _consistent_growth(*quarter) and _consistent_growth(*ytd)
                and _equal(quarter + ytd, claim.groups())):
            return [row[0]]
        # A qualitative direction needs evidence too. The percentage after
        # a change of subject (e.g. the share-price decline) isn't EPS growth.
        direction = re.search(r"\bQ([1-4])\b(?: print itself)?(?: \(\d{4}-\d\d-\d\d\))?:? "
                              r"(?:(?:revenue|sales) [A-Za-z ]{1,45} and )?(?:the issuer's own )?"
                              r"(?:matching-period )?adjusted EPS comparison is positive(?:[. ]*$| — )", line, re.I)
        if (direction and len(re.findall(r"\bEPS\b", line, re.I)) == 1
                and not re.search(r"\b(?:forecast|guidance|negative|not|FY\d+|year.ago|YTD)\b", line[:direction.start()], re.I)
                and not re.search(r"\b(?:fell|down|grew|rose|growth|prior|vs|versus)\b", line[direction.end():], re.I)
                and all(y == row[3] for y in re.findall(r"\b(?:19|20)\d{2}\b", line))
                and _consistent_growth(*quarter) and row[1].split()[0].lower() ==
                ("march", "june", "september", "december")[int(direction[1]) - 1]):
            return [row[0]]
    else:
        caveat = re.fullmatch(r"non-GAAP diluted EPS (?:of |was )?" + _PAIR +
            r" (?:adds|includes) a (\d{4})-only restructuring exclusion, so adjusted EPS growth on a constant definition "
            r"is unknown(?: and I do not rely on it)?[.]?", line, re.I)
        charge, bridge = _only(_CHARGE, facts), _only(_ADD_BACK, facts)
        if (caveat and charge and bridge and row[3] == charge[1] == caveat[3]
                and _equal(row.group(11, 12), caveat.group(1, 2))):
            return [row[0], charge[0], bridge[0]]


def _guidance_pair(line, facts):
    match = re.fullmatch(r"(?:issuer adjusted EPS on its own current definition: )?['“]?(Diluted earnings per share: "
        r"GAAP \$\s*[\d.]+ \$\s*[\d.]+ Non-GAAP \$\s*[\d.]+ \$\s*[\d.]+)['”]? with FY(\d{4}) "
        r"guided at ['“]?(Adjusted EPS: \$[\d.]+ to \$[\d.]+\*?, growth of [\d.]+% at the midpoint)['”]?[.]?", line, re.I)
    if not match:
        return
    row, guide = _only(_QUARTER, facts), _only(_GUIDE, facts)
    if not (row and guide and guide[1] == match[2] and row[0].endswith(match[1])
            and guide[0].endswith(match[3])):
        return
    try:
        current, prior = (datetime.strptime(row[i], "%B %d, %Y").date() for i in (1, 2))
    except ValueError:
        return
    if (350 <= (current - prior).days <= 380 and Decimal(guide[2]) <= Decimal(guide[3])
            and current.year <= int(guide[1]) <= current.year + 1):
        return [row[0], guide[0]]


_EX_WEEK = r"(?:ex[- ]|excluding (?:the )?)53\s*rd week"


def _calendar(line, facts):
    row = _only(_EXTRA, facts)
    if not row or int(row[6]) != int(row[4]) + 1 or not _consistent_growth(row[2], row[3], row[1]):
        return
    if re.search(r"\bQ[1-4]\b|quarter(?:ly)?|YTD|trailing|year.to.date|last year|\bnever\b",
                 re.split(r"\badjusted EPS\b", line, maxsplit=1, flags=re.I)[0], re.I):
        return
    # Both the full-year rate and the calendar-normalized rate may appear.
    rates = re.search(r"adjusted EPS (?:of |was )?" + _PAIR + r" \(" + _R + r", ~?" + _R +
                      r" " + _EX_WEEK + r"\)(?:[.]?$| with ~?[\d.]+% (?:total )?segment operating income)", line, re.I)
    if (rates and _equal(rates.groups(), row.group(2, 3, 1, 5)) and len(re.findall("EPS", line, re.I)) == 1
            and not re.search(r"\b(?:forecast|guidance|decline|minus|negative)\b", line[:rates.start()], re.I)
            and all(y == row[6] for y in re.findall(r"(?:FY|fiscal )(\d{4})", line, re.I))):
        return [row[0]]
    ex = re.search(r"(?<![\d.−-])" + _R + r" adjusted EPS growth,? " + _EX_WEEK, line, re.I)
    if not ex or Decimal(ex[1]) != Decimal(row[5]):
        return
    before, after = line[:ex.start()], line[ex.end():]
    if re.search(r"\bQ[1-4]\b|forecast|quarterly|guidance|decline|minus|negative|\bEPS\b", before, re.I):
        return
    if any(y != row[6] for y in re.findall(r"(?:FY|fiscal )(\d{4})", before, re.I)):
        return
    future = re.fullmatch(r"['”]?,? with FY(\d{4}) guided to double-digit adjusted EPS growth " + _EX_WEEK + r"[.]?", after, re.I)
    if future:
        outlook = _only(_OUTLOOK, facts)
        if outlook and future[1] == outlook[1] and int(future[1]) == int(row[6]) + 1:
            return [row[0], outlook[0]]
    elif (re.match(r"(?:[.]?$|, ~?[\d.]+% (?:total )?segment (?:OI|operating income) growth)", after, re.I)
          and not re.search(r"(?:adjusted|non-GAAP) (?:diluted )?EPS", after, re.I)):
        return [row[0]]


def rounding_note(passages, facts):
    """Retain issuer prose when a table rounds the same comparison differently."""
    quarter = _SIDE.fullmatch(passages[0])
    if not quarter or quarter[1].upper() == "FY":
        return
    for item in _rows(re.compile(r"\bnon-GAAP (?:diluted )?EPS grew " + _R +
                                 r" year-over-year to " + _D + r"(?!\d)", re.I), facts):
        if Decimal(item[2]) == Decimal(quarter[4]) and Decimal(item[1]) != Decimal(quarter[6]):
            return (f"Issuer table shows {quarter[6]}% growth and issuer prose says {item[1]}% "
                    f"at the same EPS of ${item[2]}. Check unrounded figures before relying on the difference.")


def matched_passages(line, facts):
    """Return whole source passages for each metric. Reject unrecognized scopes."""
    if not facts.url or not facts.filed or re.search(
            r"\b(?:EUR|GBP|CAD|HKD|JPY)\b|[€£¥]|constant.currency|Q/Q|QoQ", line, re.I):
        return
    if re.search(r"sequential", re.sub(r"(?:revenue|sales) \w+ sequentially and ", "", line, flags=re.I), re.I):
        return
    for rule in (_guidance_pair, _calendar):
        result = rule(line, facts)
        if result:
            return result
    start = re.search(r"\b(?:non-GAAP diluted EPS|adjusted diluted EPS|adjusted earnings per share|"
                      r"adjusted EPS comparison is positive)\b", line, re.I)
    if start:
        prefix = line[:start.start()]
        if re.search(r"\b(?:Q[1-4]|FY\d+|last year|YTD|annual|quarterly|forecast|guidance|basic|growth|down|fell|decline|not|never)\b|%", prefix, re.I):
            return _combined(line, facts) if "comparison is positive" in line.lower() else None
        rest = line[start.start():]
        return _fiscal_pair(rest, facts) or _combined(rest, facts)
