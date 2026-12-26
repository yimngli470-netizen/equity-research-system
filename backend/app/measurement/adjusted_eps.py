"""Issuer evidence for comparing adjusted earnings per share across periods."""
import hashlib
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from functools import lru_cache

from sqlalchemy import func, select

from app.measurement.eps_facts import Fact, basis_change, extract_facts
from app.models.document import Document
from app.models.financial import Financial


POLICY = (
    "Use GAAP diluted EPS for the GAAP series. For adjusted EPS, use the issuer's own "
    "growth on the current definition or its explicitly comparable current and prior figures "
    "for matching fiscal periods. A recurring adjustment can change (including stock compensation, "
    "amortization, taxes or divestitures). Check restatements and continuing operations. "
    "Keep annual, quarterly and rolling periods distinct. An analyst estimate with unspecified "
    "basis, an old report, or two numbers both labeled adjusted cannot establish comparability. "
    "If the issuer comparison is unavailable, mark adjusted EPS growth unknown. Do not treat a "
    "change of definition as earnings deterioration or improvement. Never infer an exact prior "
    "EPS by inverting a rounded growth rate. A forward hypothesis must identify its basis."
)
_ADJUSTED = r"(?:non[-\s\u2010-\u2014]?GAAP|adjusted|non[- ]IFRS|underlying|normalized|core)"
_PER_SHARE = r"(?:EPS|(?:earnings|profit) per (?:diluted )?share|(?:net )?income per (?:diluted )?share)"
EPS = re.compile(rf"\b(?:{_ADJUSTED}(?:\s+\w+){{0,3}}\s+{_PER_SHARE}\b|{_PER_SHARE}\s*\(\s*{_ADJUSTED}\s*\))", re.I)
_BASIS = re.compile(rf"(?:{_ADJUSTED}.{{0,130}}?(?:no longer|now includ|recast|restate|redefin|updated to|changed|revis(?:e|ion))|(?:recast|restated|revised definition|comparab\w* basis).{{0,100}}?{_ADJUSTED})", re.I)
_TABLE = re.compile(rf"(?:diluted\s+)?{_PER_SHARE}\s*[:(\[$€£¥\d]", re.I)
_CURRENCY = r"(?:[$€£¥]|\b(?:USD|EUR|GBP|JPY|CNY|CAD|AUD|CHF|INR|HKD|TWD)\b)"
_NUMBER = re.compile(rf"\(\s*{_CURRENCY}\s*\d+(?:\.\d+)?\s*\)|(?:(?<!\d)-\s*)?{_CURRENCY}\s*-?\d+(?:\.\d+)?", re.I)
_PERCENT = re.compile(r"([+-]?\d+(?:\.\d+)?)\s*\)?\s*(?:%|percent)", re.I)
_GUIDED_RANGE = re.compile(rf"{_CURRENCY}\s*[\d.,]+\s+to\s+{_CURRENCY}\s*[\d.,]+\s+\(?[+-]?[\d.]+\)?%\s+to\s+\(?[+-]?[\d.]+\)?%", re.I)
_UP = re.compile(r"\b(?:growth|growing|grows?|grew|gain(?:ed)?|rose|rising|increas\w*|up)\b", re.I)
_DOWN = re.compile(r"\b(?:fell|fall(?:ing)?|down|declin\w*|decreas\w*|contract(?:ed|ion|ing)?)\b", re.I)
_COMPARISON = re.compile(r"year.over.year|\byoy\b|prior.year|last year|versus|\bvs\b|compar(?:ed|able|ison is (?:positive|negative))|\bfrom\b|accelerat|decelerat", re.I)
_CLAUSE_BREAK = re.compile(r"(?<!\bvs\.)(?<=[.!?])\s+|[;•\n]+", re.I)
_UNKNOWN_EPS_GROWTH = re.compile(rf"(?:{EPS.pattern})\s+growth\s+(?:is|was|remains)\s+"
                                 r"(?:unknown|unavailable|undisclosed|unverified)\b", re.I)
# A single disclosed ex-charge figure or a labeled tax rate can explain why a comparison is
# unavailable. Leave any other number for the normal evidence check, including a change that
# follows the disclaimer ("but it fell 12%").
_CONTEXT_FIGURE = re.compile(
    rf"\bex[- ]charge\s+{_CURRENCY}\s*\d+(?:\.\d+)?\s+EPS\b|"
    r"\b\d+(?:\.\d+)?\s*%\s+(?:(?:prior[- ]year|current[- ]year)\s+)?(?:effective\s+)?tax rate\b",
    re.I,
)
# A sentence can compare reported results and explicitly decline to compare
# adjusted EPS. Only isolate that denial if it is the sole adjusted reference
# and the tail contains no additional figures (apart from period labels).
_NO_ISSUER_COMPARISON = re.compile(
    rf"\bno\s+(?:(?:company|issuer)[- ]defined\s+)?(?:{EPS.pattern})\s+"
    r"(?:is|was)\s+(?:supplied|provided|reported|disclosed)\b\s*[,–—]?\s*"
    r"(?:(?:so|and|therefore)\s+)?adjusted growth (?:is|was|remains) "
    r"(?:formally\s+)?(?:unknown|unavailable|unverified)\b", re.I)
# A denial can precede an expressly labeled GAAP pair. Consume the *whole*
# clause so a second comparison, qualifier or change in basis cannot slip by.
_GAAP_PAIR_AFTER_DENIAL = re.compile(
    rf"no\s+(?:(?:company|issuer)(?:[- ]defined)?\s+)?(?:adjusted|non[- ]?GAAP)\s+(?:diluted\s+)?EPS\s+"
    rf"(?:exists|(?:is|was)\s+(?:supplied|provided|reported|disclosed))\s*[,–—]\s*"
    rf"(?:(?:so|therefore)\s+)?GAAP\s+(?:diluted\s+)?EPS\s+(?:(?:of|was|is)\s+)?"
    rf"(?:{_NUMBER.pattern})\s+(?:versus|vs\.?|compared (?:with|to))\s+(?:{_NUMBER.pattern})"
    rf"(?:\s*\(\s*[+−-]?\d+(?:\.\d+)?%\s*\))?"
    r"(?:\s+is the only (?:common[- ]definition |like[- ]for[- ]like |comparable )?comparison)?[.]?", re.I)
_YEAR_LABEL = re.compile(r"\bFY\s*(?:19|20)\d{2}\b", re.I)
_COLUMNS = re.compile(r"(?<!non-)\bGAAP\s+Non[- ]GAAP\b", re.I)
_RANGE = r"\s*(?:to|[-–—])\s*"
_PERCENT_RANGE = re.compile(r"(\d+(?:\.\d+)?)" + _RANGE + r"(\d+(?:\.\d+)?)\s*(?:%|percent)", re.I)
_MONEY_RANGE = re.compile(rf"({_CURRENCY})\s*-?\d+(?:\.\d+)?" + _RANGE + rf"(?:({_CURRENCY})\s*)?(-?\d+(?:\.\d+)?)", re.I)
_PLAIN_DECIMAL = re.compile(r"(?<![\w.])\d+\.\d+(?!\w|\.\d)")
_GUIDANCE_PERIOD = re.compile(r"\b(Full Year|First Quarter|Second Quarter|Third Quarter|Fourth Quarter)\s+Fiscal\s+(\d{4})\s+Guidance\b", re.I)


def _period_matches_table(claim, heading):
    if not heading:
        return True
    label, year = heading.groups()
    quarter = {"first quarter": 1, "second quarter": 2, "third quarter": 3, "fourth quarter": 4}.get(label.lower())
    claim_quarters = re.findall(r"\bQ([1-4])\b", claim, re.I)
    if claim_quarters and any(int(q) != quarter for q in claim_quarters):
        return False
    if quarter and re.search(r"\b(full[- ]year|annual)\b", claim, re.I):
        return False
    years = re.findall(r"\b(?:FY|fiscal(?: year)?)\s*['’]?(\d{2}|\d{4})\b", claim, re.I)
    return not years or year[-2:] in {y[-2:] for y in years}


def _monetary_values(text):
    # Bare $ and ¥ are ambiguous for an international issuer. Preserve the printed unit.
    currencies = {"EUR": "€", "GBP": "£"}
    values = set()
    for token in _NUMBER.findall(text):
        currency = re.search(_CURRENCY, token, re.I).group().upper()
        value = Decimal(re.search(r"\d+(?:\.\d+)?", token).group())
        values.add((currencies.get(currency, currency), -value if "-" in token or token.startswith("(") else value))
    for first, second, high in _MONEY_RANGE.findall(text):
        currency = (second or first).upper()
        values.add((currencies.get(currency, currency), Decimal(high)))
    return values


def _percentage_values(text):
    values = _PERCENT.findall(text)
    for low, high in _PERCENT_RANGE.findall(text):
        values.extend((low, high))
    return {abs(Decimal(v)) for v in values}


def _compares(text):
    return _COMPARISON.search(text) or _UP.search(text) or _DOWN.search(text)


@dataclass(frozen=True)
class IssuerEps:
    url: str = ""
    filed: str = ""
    excerpts: tuple[str, ...] = ()
    facts: tuple[Fact, ...] = ()
    basis_note: str | None = None

    def context(self):
        header = POLICY
        if not self.excerpts:
            return header + "\nNo dated issuer adjusted-EPS comparison was identified in the available release."
        return header + f"\nIssuer exhibit filed {self.filed} {self.url}\n" + "\n…\n".join(self.excerpts)

    def marker(self):
        return hashlib.sha256(self.context().encode()).hexdigest()[:16]

    def supports(self, quote):
        """Require an exact issuer passage with EPS, its unit, and a numeric comparison."""
        if not self.url or not self.filed or not isinstance(quote, str):
            return False
        q = " ".join(quote.split())
        growth = _PERCENT.search(q)
        paired = len(set(_NUMBER.findall(q))) >= 2 and _compares(q)
        if not (growth or paired):
            return False
        # A bare reconciliation number or a bare 'EPS' cell has no accounting basis.
        return bool(q and any(q in ex for ex in self.excerpts) and _adjusted_passages(q, self))


# Several House steps read the same release. Include the entire document in
# the cache key so corrected text at an unchanged URL always invalidates it.
@lru_cache(maxsize=16)
def extract_issuer_eps(content, url, filed):
    text = " ".join(content.split())
    from app.measurement.eps_table import quarterly_tables
    from . import eps_periods
    spans = [m.span() for m in quarterly_tables(text)] + list(eps_periods.spans(text))
    for pattern, before, after, limit in [(_BASIS, 120, 450, 5), (EPS, 110, 200, 10), (_TABLE, 650, 125, 7)]:
        for i, m in enumerate(pattern.finditer(text)):
            if i >= limit:
                break
            spans.append((max(0, m.start()-before), min(len(text), m.end()+after)))
    # Merge overlaps to preserve table column headings and their rows as one passage.
    merged = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    # Keep the shared excerpt marker stable. The judge separately fingerprints
    # the period-bound rows, including text outside these shortened excerpts.
    facts = extract_facts(text, str(filed)) if url and filed else ()
    excerpts = [text[a:b] for a, b in merged]
    for row in facts:
        if row.label == "adjusted operating diluted EPS" and not any(row.quote in s for s in excerpts):
            excerpts.append(row.quote)
    return IssuerEps(url, str(filed) if filed else None, tuple(excerpts), facts,
                     basis_change(text) if url and filed else None)


async def _linked_release(db, ticker, today):
    """A joint filing can carry its earnings release as a linked current exhibit.

    Require a dated 2.02 report and its 99.1 earnings release in the same
    accession as each other under the issuer of the latest financial row.
    An unrelated current report, presentation or press release cannot qualify.
    """
    from app.ingestion.earnings_disclosures import release_period
    row = await db.scalar(select(Financial).where(
        Financial.ticker == ticker, Financial.period_end_date <= today
    ).order_by(Financial.period_end_date.desc()).limit(1))
    if (not row or row.source != "edgar" or not row.filed_date
            or not row.period_end_date <= row.filed_date <= today or (today-row.period_end_date).days > 150):
        return None
    cik = (re.fullmatch(r"https://www\.sec\.gov/Archives/edgar/data/(\d+)/\d{18}/[\w.-]+\.html?", row.source_url or "")
           or re.fullmatch(r"https://data\.sec\.gov/api/xbrl/companyfacts/CIK(\d{10})\.json", row.source_url or ""))
    if not cik:
        return None
    base = f"https://www.sec.gov/Archives/edgar/data/{int(cik[1])}/"
    docs = await db.scalars(select(Document).where(
        Document.ticker == ticker, Document.doc_type.in_(("current_report", "current_exhibit")),
        Document.source_url.startswith(base), Document.date.between(row.period_end_date, today)))
    reports, exhibits = set(), []
    for doc in docs:
        if (not re.fullmatch(re.escape(base) + r"\d{18}/[\w.-]+\.html?", doc.source_url or "")
                or (doc.date - row.period_end_date).days > 120):
            continue
        key = doc.date, doc.source_url.rsplit("/", 1)[0]
        text = " ".join(doc.content.split())
        if doc.doc_type == "current_report":
            if (re.search(r"\bItem 2\.02\b", text, re.I) and re.search(
                    r"\b99\.0?1 (?:Press|Earnings|News) release\b", text, re.I)
                    and release_period(text) == row.period_end_date):
                reports.add(key)
        elif (re.match(r"EX-99\.0?1\b", text, re.I) and re.search(
                r"\b(?:reports|announces)\b.{0,75}\bquarter\b.{0,45}\bresults\b", text[:900], re.I)
              and release_period(text) == row.period_end_date):
            exhibits.append((key, doc))
    matches = [doc for key, doc in exhibits if key in reports]
    return matches[0] if len(matches) == 1 else None


async def latest_issuer_eps(db, ticker):
    # An older release may use a superseded definition when newer financials are available.
    period = select(func.max(Financial.period_end_date)).where(Financial.ticker == ticker,
        Financial.period_end_date <= date.today()).scalar_subquery()
    doc = await db.scalar(select(Document).where(Document.ticker == ticker,
        Document.doc_type == "earnings_release", Document.date <= date.today(),
        Document.date >= func.coalesce(period, Document.date)).order_by(Document.date.desc(), Document.id.desc()).limit(1))
    if doc is None:
        doc = await _linked_release(db, ticker, date.today())
    return extract_issuer_eps(doc.content, doc.source_url, doc.date) if doc and doc.source_url else IssuerEps()


def historical_eps_rule(text):
    return bool(EPS.search(text) and _compares(text))


# A price scenario can name a level of EPS and a change in a *different*
# quantity in the same sentence. Remove only a change with an explicit
# non-EPS subject, never a comparator, historical anchor or second EPS claim.
_HYPOTHESIS = re.compile(r"\b(?:assum(?:e[ds]?|ing|ptions?)|hypothesis|scenario|(?:bear|base|bull) case)\b", re.I)
_EPS_LEVEL = re.compile(
    rf"(?:{_CURRENCY}\s*\d+(?:\.\d+)?(?:{_RANGE}{_CURRENCY}?\s*\d+(?:\.\d+)?)?\s+(?:of\s+)?{EPS.pattern}"
    rf"|{EPS.pattern}\s+(?:of\s+)?{_CURRENCY}\s*\d+)", re.I)
_OTHER_TREND = re.compile(
    r"\b(?:debt|conversion|revenues?|sales|margins?|capex|operating income|cash flow)\s+"
    rf"(?:{_UP.pattern}|{_DOWN.pattern})(?:\s+(?:by\s+)?{_PERCENT.pattern})?", re.I)


def _scenario_level_only(clause):
    # EPS used as the denominator of a hypothetical valuation is not a
    # historical comparison. Never exempt an attached growth or period claim.
    level = re.search(r"\b\d+(?:\.\d+)?(?:[-–]\d+(?:\.\d+)?)?[x×] (?:roughly |about |estimated )?"
                      r"\$[\d.]+ of adjusted EPS(?: \(about \$[\d.]+[-–]\$?[\d.]+\))?,", clause, re.I)
    if (level and len(EPS.findall(clause)) == 1 and not _compares(_OTHER_TREND.sub("", clause[:level.end()]))
            and re.match(r"\s*(?:today's |the )?(?:package|business|company|equity) is worth", clause[level.end():], re.I)
            and not re.search(r"\b(?:last|prior|reported|YoY|grew|growth|declined|down|up|vs|versus)\b|%", clause, re.I)):
        return True
    if not _HYPOTHESIS.search(clause) or len(EPS.findall(clause)) != 1:
        return False
    if not _EPS_LEVEL.search(clause) or re.search(
            r"\b(?:historical|reported|prior|previous|last|sequential(?:ly)?|qoq|[qy]/[qy])\b", clause, re.I):
        return False
    rest, removed = _OTHER_TREND.subn("", clause)
    return bool(removed and not _compares(rest) and not _PERCENT.search(rest))


def _adjusted_passages(quote, facts):
    """Restrict number matching to the adjusted EPS sentence or the labeled table cell."""
    ranges = _GUIDED_RANGE.findall(quote)
    if ranges:
        row = _TABLE.search(quote)
        if len(ranges) == 2 and row and len(_GUIDED_RANGE.findall(quote[row.start():])) == 2:
            for ex in facts.excerpts:
                if quote not in ex:
                    continue
                header = ex[:ex.index(quote) + row.start()]
                if _COLUMNS.search(header):
                    headings = list(_GUIDANCE_PERIOD.finditer(header))
                    # The sheet prints unsigned positive changes and parenthesized declines.
                    return [(ranges[1], True, headings[-1] if headings else None)]
        return []
    return [(clause[match.start():], False, None) for clause in _CLAUSE_BREAK.split(quote)
            if (match := EPS.search(clause)) and _compares(clause[match.start():])]


def _matches_claim(text, passage, table):
    if not (_monetary_values(text) <= _monetary_values(passage)
            and _percentage_values(text) <= _percentage_values(passage)):
        return False
    # Reports sometimes omit the currency sign when stating a per-share figure.
    if not {Decimal(v) for v in _PLAIN_DECIMAL.findall(text)} <= {
            Decimal(v) for v in re.findall(r"\d+(?:\.\d+)?", passage)}:
        return False
    # A percentage shared between two statements cannot establish the direction.
    negative_rate = re.search(r"(?<![%\d])-\d+(?:\.\d+)?\s*%", text)
    if not (_UP.search(text) or _DOWN.search(text) or negative_rate):
        return True
    if table:
        changes = re.findall(r"(\(?[+-]?\d+(?:\.\d+)?\)?)%", passage)
        positive = all(not x.startswith(("(", "-")) for x in changes)
        negative = all(x.startswith(("(", "-")) for x in changes)
    else:
        positive = bool(_UP.search(passage)) and not _DOWN.search(passage)
        negative = bool(_DOWN.search(passage)) and not _UP.search(passage)
    claim_down = bool(_DOWN.search(text) or negative_rate)
    return negative if claim_down else positive


def _quote_supports_claim(text, quote, facts):
    if not facts.supports(quote):
        return False
    quote = " ".join(quote.split())
    if re.search(r"\bprofit per share\b", quote, re.I):
        # A quote can contain both correct amounts in the opposite order.
        # A release with parallel GAAP/adjusted pairs needs dated row checks.
        from .eps_periods import profit_comparison
        proof = profit_comparison(text, facts)
        return bool(proof and proof[0] in quote)
    # Any specific asserted historical dollar anchor has to appear in the source.
    # Prospective thresholds should be written as prospective, without an invented historical anchor.
    return any(_matches_claim(text, passage, table) and _period_matches_table(text, heading)
               for passage, table, heading in _adjusted_passages(quote, facts))


def supported_rule(rule, facts):
    text = " ".join(str(rule.get(k) or "") for k in ("signal", "prediction", "watch_metric", "rationale"))
    return not historical_eps_rule(text) or _quote_supports_claim(text, rule.get("eps_basis_quote"), facts)


# A distant "from" or "growth" can refer to the stock price or to cash flows.
# Keep these mentions for audit, but don't assert that an EPS comparison exists.
def _valuation_context(clause):
    labels = list(EPS.finditer(clause))
    if len(labels) != 1:
        return False
    label = labels[0]
    before, after = clause[:label.start()], clause[label.end():]
    # A forward denominator with no stated amount or rate. A comparison or
    # amount before the label, even if in parentheses, remains subject to review.
    local = re.split(r"[,;:—]|\b(?:and|whereas|while|but)\b", before, flags=re.I)[-1]
    # A valuation in the same phrase may put the share price and P/E first.
    basis = re.split(r"\b(?:based on|rests? on|uses?|using|assumes?|at)\s+", local, flags=re.I)[-1]
    if (re.search(r"\b(?:FY\s*\d{2,4}|forward|estimate[ds]?|projected|forecast)\b",
                  basis+" "+label[0], re.I)
            and not (_compares(basis+after) or _PERCENT.search(basis+after)
                     or _NUMBER.search(basis+after) or _PLAIN_DECIMAL.search(basis+after))
            and not re.search(r"\b(?:past|yesterday|last|prior|previous|reported|historical|yoy)\b", local+after, re.I)
            and not re.search(r"\b(?:EPS|per share)\b", before, re.I)
            and not re.search(r"[+-]\s*\d+\s*%?\b|\b\d+\s*(?:percent|points)\b", basis+after, re.I)
            and re.search(r"\b(?:multiple|valuation|P/E|price target)\b", before, re.I)):
        return True

    # A single normalized earnings level followed immediately by the price
    # multiple. Strip only an explicitly labelled observation date. Keep
    # comparators and rates on either side, including trailing qualifications.
    if not re.match(r"\s*,?\s*(?:(?:the )?(?:stock|shares?|company|equity) )?"
                    r"(?:is |trades? (?:for |at )?)?(?:roughly |about |around |~)?"
                    r"\d+(?:\.\d+)?[x×](?!\w)", after, re.I):
        return False
    if len(_NUMBER.findall(before)) != 1 or _NUMBER.search(after):
        return False
    rest = re.sub(r"\bfrom \d{4}-\d\d-\d\d\b", "", clause, flags=re.I)
    rest = re.sub(r"\b(?:buying|selling|trading) (?:the |a )?\d+(?:\.\d+)?% (?:drawdown|rally|selloff)\b",
                  "", rest, flags=re.I)
    return not (_compares(rest) or _PERCENT.search(rest) or re.search(
        r"\b(?:prior|reported|previous|last|qoq|sequential|[qy]/[qy])\b", rest, re.I))


def unsupported_claims(lines, quotes, facts, *, table_matches=None, context_only=None):
    from app.measurement.eps_table import verified_comparison
    lines = tuple(lines)
    unverified = []
    for line in lines:
        if not isinstance(line, str):
            continue
        for clause in _CLAUSE_BREAK.split(line):
            if not historical_eps_rule(clause) or not re.search(r"\d", clause):
                continue
            if _valuation_context(clause):
                if context_only is not None:
                    context_only.append(clause.strip())
                continue
            if _scenario_level_only(clause):
                continue
            # A separate, explicitly GAAP-only pair does not assert adjusted growth.
            # Retain the whole clause as context. Do not mark the GAAP pair verified here.
            if _GAAP_PAIR_AFTER_DENIAL.fullmatch(clause.strip()):
                if context_only is not None:
                    context_only.append(clause.strip())
                continue
            boundary = re.search(r"\band (?:all )?EPS comparisons (?:here )?are GAAP diluted\b", clause, re.I)
            if boundary and re.fullmatch(
                    r"(?:[A-Za-z.' -]+ )?(?:publishes|reports|provides) no adjusted EPS,\s*"
                    r"(?:so )?adjusted growth is (?:formally )?unknown", clause[:boundary.start()].strip(), re.I):
                tail = clause[boundary.end():]
                if not re.search(rf"\b{_ADJUSTED}\b|(?:yet|but|however|despite|except)\b", tail, re.I):
                    if context_only is not None:
                        context_only.append(clause.strip())
                    continue
            denial = _NO_ISSUER_COMPARISON.search(clause)
            if denial:
                before, tail = clause[:denial.start()], clause[denial.end():]
                if (not EPS.search(before) and not EPS.search(tail)
                        and not re.search(r"\d", _YEAR_LABEL.sub("", tail))
                        and not re.search(r"\b(?:but|yet|nevertheless|despite|however)\b", tail, re.I)):
                    continue
            remainder, disclaimers = _UNKNOWN_EPS_GROWTH.subn("", clause)
            if disclaimers and not EPS.search(remainder) and not re.search(r"\d", _CONTEXT_FIGURE.sub("", remainder)):
                continue
            # Reporting an abandoned historical basis does not assert a change in EPS.
            caveat = re.search(r"\b(?:is|was|are|were) not comparable (?:to|with)\b|\bcannot be compared (?:to|with)\b", clause, re.I)
            if (caveat and not (_UP.search(clause) or _DOWN.search(clause) or _PERCENT.search(clause)
                                or re.search(r"\b(?:below|above|lower|higher|weaker|stronger|sell|buy|reduce)\b", clause, re.I))
                    and len(_NUMBER.findall(clause)) <= 1 and any(_BASIS.search(ex) for ex in facts.excerpts)):
                continue
            claim = clause.strip()
            # In a GAAP and non-GAAP sentence, the GAAP metrics have their own columns.
            # Keep period labels so a quarterly quotation cannot verify an annual claim.
            adjusted = EPS.search(claim)
            preceding = claim[:adjusted.start()]
            if re.search(r"(?<!non-)\bGAAP\b", preceding, re.I):
                joins = list(re.finditer(r"\b(?:and|whereas|while|but)\b", preceding, re.I))
                if joins:
                    before, after = claim[:joins[-1].end()], claim[joins[-1].end():]
                    periods = re.findall(r"\b(?:Q[1-4]|FY\s*\d{2,4}|(?:full[- ]year|annual))\b", before, re.I)
                    claim = " ".join([*periods, after.strip()])
            if not any(_quote_supports_claim(claim, q, facts) for q in quotes):
                from .eps_periods import matched_passages, rounding_note
                matched = verified_comparison(clause.strip(), facts, related=lines)
                passages = [matched] if matched else matched_passages(clause.strip(), facts)
                if passages and table_matches is not None:
                    note = rounding_note(passages, facts)
                    table_matches.append({"claim": clause.strip(), "issuer_quote": passages[0],
                                          **({"note": note} if note else {}),
                                          **({"additional_quotes": passages[1:]} if len(passages) > 1 else {}),
                                          "source": facts.url, "filed": facts.filed})
                if not passages:
                    unverified.append(clause.strip())
    return unverified


def recheck_saved_judge(report, fingerprint, facts):
    """Recheck only the blocked claims on the exact issuer evidence seen by this judge."""
    if "adjusted_eps_review" in report:
        # The old excerpt matcher cannot override a structured conflict or basis decision.
        return report
    claims = report.get("unsupported_adjusted_eps_claims")
    if (not report.get("adjusted_eps_review_required") or not isinstance(claims, list) or not claims
            or not all(isinstance(c, str) and historical_eps_rule(c) and re.search(r"\d", c) for c in claims)
            or not isinstance(fingerprint, dict) or fingerprint.get("adjusted_eps") != facts.marker()):
        return report
    quotes = [c.get("issuer_quote") for c in (report.get("adjusted_eps_comparisons") or [])
              if isinstance(c, dict)]
    matches, context = [], []
    if unsupported_claims(claims, quotes, facts, table_matches=matches, context_only=context):
        return report
    # Attach proof to the new decision without editing the saved assessment.
    return {**report, "adjusted_eps_review_required": False, "unsupported_adjusted_eps_claims": [],
            "adjusted_eps_context": [*(report.get("adjusted_eps_context") or []), *context],
            "adjusted_eps_table_matches": [*(report.get("adjusted_eps_table_matches") or []), *matches]}
