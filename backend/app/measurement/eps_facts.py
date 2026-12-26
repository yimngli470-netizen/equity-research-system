"""Extract dated issuer-reported adjusted EPS pairs from flattened earnings exhibits.

Only explicit quarter comparisons and known column layouts supply evidence.
Keep printed growth separate from growth a reader could calculate from EPS.
"""
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from .eps_table import _consistent_growth


@dataclass(frozen=True)
class Fact:
    label: str
    period: str
    current: float
    prior: float
    growth_pct: float | None
    quote: str
    basis_note: str | None


_NONCOMPARABLE = re.compile(
    r"\b(?:prior|comparative|previous|historical)[^.]{0,110}?\b(?:not|never) "
    r"(?:been |directly )?(?:recast|restated|recalculated|comparable)\b[^.]{0,120}\.?", re.I)


def basis_change(text: str) -> str | None:
    """Require adjacent evidence tying a non-recast disclosure to adjusted results."""
    if not text:
        return None
    for m in _NONCOMPARABLE.finditer(text):
        start = text.rfind(". ", 0, m.start())
        if start >= 0:
            start = text.rfind(". ", 0, start)
        start = start + 2 if start >= 0 else 0
        excerpt = text[start:m.end()].strip()
        if len(excerpt) > 600 or re.search(r"\b(?:segments?|products?|members?)\b", m[0], re.I):
            continue
        if re.search(
            r"\b(?:adjusted|non[- ]GAAP|core) (?:diluted )?(?:EPS|earnings per share)|"
            r"\bnon[- ]GAAP adjustments?[^.]{0,110}\bdifferent methodolog", excerpt, re.I
        ):
            return excerpt
        if (re.search(r"exclusions? [^.]{0,100}effective beginning", excerpt, re.I)
                and re.search(r"adjusted EPS [^.]{0,800}\. $", text[max(0, start - 850):start], re.I)):
            return excerpt
    return None


_QUARTERS = ("first", "second", "third", "fourth")
_BASIS = r"(non[- ]GAAP|adjusted|core)\*?"
_USD = r"\$\s*(\d{1,4}\.\d{1,4})(?!\d)"
_RATE = r"\+?(\d{1,4}(?:\.\d+)?)\s*%"
_EPS = (r"(diluted (?:earnings per share|EPS)|earnings per diluted share|"
        r"(?:earnings|net income) per share(?: attributable to [^$]{1,85}?)? [-–—] diluted|EPS)")
_PROSE = re.compile(
    r"\b(first|second|third|fourth)[- ]quarter (?:of )?(\d{4}) " + _BASIS +
    r" net income(?: attributable to [^$]{1,85}?)? was \$[\d,.]+ (?:million|billion), or " +
    _USD + r" per diluted share, compared (?:with|to) \$[\d,.]+ (?:million|billion), or " +
    _USD + r" per diluted share, in the \1[- ]quarter (?:of )?(\d{4})\b\.?", re.I)
_DIRECT = re.compile(
    r"\bQ([1-4]) (\d{4}) " + _BASIS + " " + _EPS + r" (?:was |of )?" + _USD +
    r",? (?:compared (?:with|to)|vs\.?|versus) " + _USD +
    r" (?:in |for )?Q\1 (\d{4})\b\.?", re.I)

_OPERATING = re.compile(
    r"\bAdjusted \(non-GAAP\) Operating Earnings for the (first|second|third|fourth) quarter of (20\d\d) "
    r"(increased|decreased) to " + _USD + r" per share from " + _USD +
    r" per share in the \1 quarter of (20\d\d)\.", re.I)
_OPERATING_TABLE = re.compile(
    r"\bThree Months Ended ([A-Za-z]+ \d{1,2}, 20\d\d) (20\d\d) \(In millions, except per share data\) "
    r"Earnings Per Share \(a\) Earnings Per Share \(a\) "
    r"(?:(?!Months Ended|Years Ended|Adjusted \(non-GAAP\) Operating Earnings).){0,2200}?"
    r"Adjusted \(non-GAAP\) Operating Earnings \$ [\d,]+ " + _USD + r" \$ [\d,]+ " + _USD +
    r" _+ \(a\) Amounts may not sum due to rounding\. Earnings per share amount is based on "
    r"average diluted common shares outstanding\b", re.I)

_SEQ = re.compile(
    r"\b(Non[- ]GAAP \([^)]{1,90}\) )?Q([1-4]) (FY)?(20\d\d|\d\d) "
    r"Q([1-4]) (?(3)FY)(20\d\d|\d\d) Q([1-4]) (?(3)FY)(20\d\d|\d\d) Q/Q\*? Y/Y\*? "
    r"(?:(?!GAAP|Q/Q|Months Ended|constant[- ]currency|EPS\b|basic |diluted earnings per share).){0,700}?"
    r"\b(?:" + _BASIS + " )?" + _EPS + " " + " ".join([_USD]*3 + [_RATE]*2), re.I)
# Side-by-side fiscal-quarter blocks often put the dollar signs on the revenue row.
_FISCAL = re.compile(
    r"\bQuarterly Financial Results \(in millions, except per share amounts\) "
    r"GAAP \(\d+\) Non-GAAP \(\d+\) "
    r"(FQ([1-4])-(\d\d) FQ([1-4])-(\d\d) FQ\2-(\d\d)) \1 Revenue \$ "
    r"(?:(?!GAAP|FQ[1-4]|Months Ended|Outlook|Diluted earnings per share).){0,850}?"
    r"Diluted earnings per share (?:\d{1,4}\.\d{1,4} ){3}(\d{1,4}\.\d{1,4}) \d{1,4}\.\d{1,4} (\d{1,4}\.\d{1,4})"
    r"(?![\d.]| \$?\d+\.\d+)", re.I)
_QUARTER_CHANGE = re.compile(
    r"\bThree Months Ended ([A-Za-z]+ \d{1,2},) \(In millions, except percentages and per share amounts\) "
    r"(20\d\d) (20\d\d) % Change (?:% Change \(Constant Currency \(\d+\) \) )?"
    r"(?:(?!Months Ended|Years Ended|Outlook|Non-GAAP EPS).){0,850}?"
    r"Non-GAAP EPS (?:\(\d+\) )?" + _USD + " " + _USD + " " + _RATE + r"(?! \+?[\d.]+ ?%)", re.I)
_DATE = r"[A-Za-z]{3,9} \d{1,2}, 20\d{2}"
_DATES = re.compile(
    r"\bThree Months Ended (Six|Nine|Twelve) Months Ended (?:\([^)]{1,100}\) )?"
    rf"((?:{_DATE} ){{4,5}})(?!{_DATE})", re.I)
_SHARED = re.compile(
    r"\bThree Months Ended ([A-Za-z]+ \d{1,2},) (% Change )?(Six|Nine|Twelve) Months Ended "
    r"\1 (?(2)% Change )(?:\([^)]{1,100}\) )?(20\d\d) (20\d\d) \4 \5 ", re.I)
_ROW = re.compile(
    r"\b" + _BASIS + " " + _EPS + r" (?:\(\d+\)\s*)*" +
    _USD + " " + _USD + r"(?: " + _RATE + r")? " + _USD + " " + _USD +
    r"(?: " + _USD + r")?(?(5) " + _RATE + r")(?!\s*\$)", re.I)
_BOUNDARY = re.compile(r"\b(?:Months Ended|Years Ended|Quarter Ended|Q/Q|Outlook|Guidance)\b", re.I)
_FOREIGN = re.compile(
    r"\b(?:CAD|EUR|AUD|HKD|NZD|TWD|RMB|JPY|CNY|(?:Canadian|Australian|Hong Kong|Taiwan) dollars)\b", re.I)


def _unsupported(text, heading, row):
    context = text[max(0, heading.start() - 90):row.end()]
    if _FOREIGN.search(context):
        return True
    before = text[max(0, row.start() - 60):row.start()]
    return re.search(r"\b(?:forecast|guidance|expected|projected|hypothetical|constant[- ]currency|"
                     r"segment|basic)\b[^.•]{0,24}$", before, re.I) is not None


def _label(basis, metric):
    basis = "non-GAAP" if basis.lower().startswith("non") else basis.lower()
    return basis + (" diluted EPS" if "diluted" in metric.lower() else " EPS")


def _timely(q, year, filed):
    if abs(year - filed.year) > 1:
        return False
    end = date(year + (q == 4), q * 3 % 12 + 1, 1) - timedelta(days=1)
    return 0 <= (filed - end).days <= 120


def _pairs(text, filed):
    # This release prints both dollars in millions and per-share amounts.
    # Require the same two quarterly values in the narrative and the
    # diluted reconciliation. The separate annual outlook cannot qualify.
    for m in _OPERATING.finditer(text):
        word, year, change, a, b, prior = m.groups()
        q = _QUARTERS.index(word.lower()) + 1
        if (int(year) != int(prior) + 1 or not _timely(q, int(year), filed) or _unsupported(text, m, m)
                or not (float(a) > float(b) if change.lower() == "increased" else float(a) < float(b))):
            continue
        end = date(int(year) + (q == 4), q * 3 % 12 + 1, 1) - timedelta(days=1)
        tables = [t for t in _OPERATING_TABLE.finditer(text)
                  if t[1] == f"{end:%B} {end.day}, {year}" and t[2] == prior and not _unsupported(text, t, t)]
        if len(tables) == 1 and tables[0].group(3, 4) == (a, b):
            yield Fact("adjusted operating diluted EPS", f"Q{q} {year}", float(a), float(b), None, m[0], None)

    for rule in (_PROSE, _DIRECT):
        for m in rule.finditer(text):
            if _unsupported(text, m, m):
                continue
            if rule is _PROSE:
                word, year, basis, a, b, previous = m.groups()
                q, metric = _QUARTERS.index(word.lower()) + 1, "diluted"
            else:
                number, year, basis, metric, a, b, previous = m.groups()
                q = int(number)
            if int(year) == int(previous) + 1 and _timely(q, int(year), filed):
                yield Fact(_label(basis, metric), f"Q{q} {year}", float(a), float(b), None, m[0], None)

    for m in _FISCAL.finditer(text):
        _, q, year, seq, sy, py, a, b = m.groups()
        year = 2000 + int(year)
        if (year - 1 == 2000 + int(py) and int(seq) == (int(q) - 2) % 4 + 1
                and 2000 + int(sy) == year - (q == "1") and abs(year - filed.year) <= 1
                and not _unsupported(text, m, m)):
            yield Fact("non-GAAP diluted EPS", f"Q{q} {year}", float(a), float(b), None, m[0], None)

    for m in _QUARTER_CHANGE.finditer(text):
        day, previous, year, b, a, rate = m.groups()
        try:
            end = datetime.strptime(f"{day} {year}", "%B %d, %Y").date()
        except ValueError:
            continue
        if (int(year) == int(previous) + 1 and end.month % 3 == 0 and (end + timedelta(days=1)).day == 1
                and 0 <= (filed - end).days <= 120 and _consistent_growth(a, b, rate)
                and not _unsupported(text, m, m)):
            yield Fact("non-GAAP EPS", f"Q{end.month // 3} {year}", float(a), float(b), float(rate), m[0], None)

    for m in _SEQ.finditer(text):
        block, q, fiscal, year, seq, sy, prev, py, basis, metric, a, sequential, b, qq, rate = m.groups()
        year, sy, py = (int(n) + (2000 if len(n) == 2 else 0) for n in (year, sy, py))
        if not (block or basis) or q != prev or py != year - 1:
            continue
        if int(seq) != (int(q) - 2) % 4 + 1 or sy != year - (q == "1"):
            continue
        if fiscal:
            if abs(year - filed.year) > 1:
                continue
        elif not _timely(int(q), year, filed):
            continue
        if (_consistent_growth(a, b, rate) and _consistent_growth(a, sequential, qq)
                and not _unsupported(text, m, m)):
            yield Fact(_label(basis or "non-GAAP", metric), f"Q{q} {year}",
                       float(a), float(b), float(rate), m[0], None)

    for header, span, stamps, rates in _headings(text):
        try:
            dates = [datetime.strptime(s, "%B %d, %Y").date() for s in stamps]
        except ValueError:
            continue
        if dates[-2:] != [dates[0], dates[-3]]:
            continue
        ascending = len(dates) == 4 and dates[0] < dates[1]
        now, prior = dates[-2:]
        if ascending:
            now, prior = prior, now
        if not 350 <= (now - prior).days <= 380:
            continue
        if len(dates) == 5 and not 80 <= (now - dates[1]).days <= 100:
            continue
        if not 0 <= (filed - now).days <= 120:
            continue
        q = {"six": 2, "nine": 3, "twelve": 4}[span.lower()]
        if abs(q * 3 - now.month) > 2:  # Avoid guessing the fiscal year for an off-cycle issuer.
            continue
        stop = min(len(text), header.end() + 5000)
        boundary = _BOUNDARY.search(text, header.end(), stop)
        for row in _ROW.finditer(text, header.end(), boundary.start() if boundary else stop):
            basis, metric, a, second, rate, third, _, fifth, _ = row.groups()
            if bool(rate) != rates or bool(fifth) != (len(dates) == 5):
                continue
            b = third if fifth else second
            if ascending:
                a, b = b, a
            if _unsupported(text, header, row) or (rate and not _consistent_growth(a, b, rate)):
                continue
            yield Fact(_label(basis, metric), f"Q{q} {now.year}", float(a), float(b),
                       float(rate) if rate else None, text[header.start():row.end()], None)


def _headings(text):
    for m in _DATES.finditer(text):
        yield m, m[1], re.findall(_DATE, m[2]), False
    for m in _SHARED.finditer(text):
        yield m, m[3], [f"{m[1]} {year}" for year in (m[4], m[5])] * 2, bool(m[2])


def extract_facts(text: str, filed: str) -> tuple[Fact, ...]:
    """Prefer the shortest direct evidence, suppress conflicting pairs for a given metric."""
    if not text:
        return ()
    try:
        filing = date.fromisoformat(filed)
    except (TypeError, ValueError):
        return ()
    note = basis_change(text)
    facts = {}
    conflicts = set()
    for fact in _pairs(text, filing):
        key = fact.label, fact.period
        old = facts.get(key)
        if old and ((old.current, old.prior) != (fact.current, fact.prior) or
                    (old.growth_pct is not None and fact.growth_pct is not None
                     and old.growth_pct != fact.growth_pct)):
            conflicts.add(key)
        if not old or (fact.growth_pct is None, len(fact.quote)) < (old.growth_pct is None, len(old.quote)):
            facts[key] = fact
    return tuple(replace(f, basis_note=note) for key, f in facts.items() if key not in conflicts)
