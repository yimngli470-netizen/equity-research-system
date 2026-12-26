"""Verify historical adjusted EPS premises inside the existing House judge.

The issuer supplies the numbers. The judge explains comparability and decision
impact. A parsing gap is different from contradictory evidence.
"""
import hashlib
import json
import re
from dataclasses import asdict
from decimal import Decimal

from .adjusted_eps import EPS, IssuerEps, _CLAUSE_BREAK, unsupported_claims

POLICY_VERSION = "issuer-rows-v1"


def evidence_marker(evidence: IssuerEps) -> str:
    payload = [evidence.marker(), evidence.basis_note, [asdict(row) for row in evidence.facts]]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]


def _rows(evidence):
    if evidence.url and evidence.filed:
        return {f"EPS{i}": row for i, row in enumerate(evidence.facts, 1)}
    return {}


def judge_context(evidence: IssuerEps) -> str:
    lines = ["Issuer EPS rows (current vs same quarter a year ago, USD)."]
    for key, row in _rows(evidence).items():
        rate = "" if row.growth_pct is None else f", issuer change {row.growth_pct:g}%"
        lines.append(f"{key} {row.period} {row.label} {row.current:g} vs {row.prior:g}{rate}.")
    if evidence.basis_note:
        lines.append("Basis warning from the issuer. Prior figures were not recast. Use comparable GAAP diluted EPS instead of adjusted growth. " + evidence.basis_note)
    if len(lines) == 1:
        return "No structured EPS pair. Use a verified issuer passage or leave historical growth unknown."
    return "\n".join(lines)


def _text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def _sentences(report):
    """Preserve whether a comparison appears in a decision-driving field."""
    factors = report.get("decisive_factors")
    action, scenarios = report.get("investment_action"), report.get("scenario_review")
    premises = list(factors) if isinstance(factors, list) else []
    if isinstance(action, dict):
        premises.append(action.get("mechanism"))
    if isinstance(scenarios, dict):
        premises.append(scenarios.get("gap_driver"))
    other = [report.get("verdict_summary"), report.get("synthesis")]
    if isinstance(scenarios, dict):
        other.append(scenarios.get("resolution_test"))
    seen = set()
    for field in premises + other:
        for part in _CLAUSE_BREAK.split(_text(field)):
            claim = part.strip()
            if claim not in seen and EPS.search(claim):
                seen.add(claim)
                yield claim, field in premises


# Anchor amounts and changes at the EPS label. A later price, margin or
# guidance number cannot verify the quarter.
_PAIR = re.compile(
    r"\s*(?:(?:grew|rose|fell|increased|declined)(?: only)? to |of |was |is |: ?)?"
    r"\$\s*(\d+(?:\.\d+)?)\s*,?\s+(?:vs\.?|versus|compared (?:with|to)|from)\s+"
    r"\$\s*(\d+(?:\.\d+)?)(?![\d.]?\d)", re.I)
_DATED_PAIR = re.compile(
    r"\s*(?:of |was )?\$\s*(\d+(?:\.\d+)?)\s*\(Q([1-4]) (20\d\d)\)"
    r"\s+(?:vs\.?|versus)\s+\$\s*(\d+(?:\.\d+)?)\s*\(Q\2 (20\d\d)\)", re.I)
_CHANGE = re.compile(
    r"^[\s,(]*(?:(grew|up|rose|increased|growth|down|declined|decreased|fell)"
    r"(?: by| of| just| only)?\s+)?([+−-]?\d+(?:\.\d+)?)\s*%(?!\s*(?:margin|revenue|sales))", re.I)
_NON_QUARTER = re.compile(r"\b(?:ytd|qoq|q/q|sequential\w*|annual|full[- ]year|year[- ]to[- ]date|"
                          r"(?:three|six|nine|twelve|3|6|9|12)[- ]months?|constant currency|ex[- ]53rd)\b", re.I)
_Q = re.compile(r"\bF?Q([1-4])(?:[- ]?(?:FY)?['’]?(\d{4}|\d{2})\b)?", re.I)
_COMPARABLE = re.compile(r"\b(?:same|common|unchanged|consistent)(?: stated)? (?:basis|definition)|"
                         r"\blike.for.like\b|(?<!not )\b(?:fully )?comparable\b", re.I)
_DRIVER = re.compile(
    r"\b(?:because|based on|driven by|decisive)\b[^,;:]{0,45}?" + EPS.pattern + "|"
    + EPS.pattern + r"[^,;:]{0,75}?\b(?:drives?|justif(?:ies|y)|therefore|grounds for|supports? (?:a |the )?(?:buy|sell|hold|reduce))\b",
    re.I)
_UNKNOWN = re.compile(r"\b(?:unknown|unavailable|cannot be verified|not comparable|cannot be compared)\b", re.I)


def _rate(match):
    if not match:
        return None
    direction, number = match.groups()
    value = Decimal(number.replace("−", "-"))
    if (direction or "").lower() in {"down", "declined", "decreased", "fell"}:
        return -abs(value)
    return value


def _consistent(current, prior, rate):
    """Allow rounding of printed cents and of the claimed percentage, in either direction."""
    if prior <= Decimal(".005") or current < 0:
        return None
    if (current - prior) * rate < 0:
        return False
    half = Decimal(".005")
    tolerance = Decimal(".5").scaleb(rate.as_tuple().exponent)
    low = ((current - half) / (prior + half) - 1) * 100
    high = ((current + half) / (prior - half) - 1) * 100
    return low <= rate + tolerance and high >= rate - tolerance


def _check_row(claim, rows, key):
    """Return one proved row or an explicit contradiction. Ambiguity proves neither."""
    labels = list(EPS.finditer(claim))
    if len(labels) != 1:
        return None, None
    label = labels[0]
    tail = claim[label.end():]
    dated = _DATED_PAIR.match(tail)
    pair = dated or _PAIR.match(tail)
    change = _CHANGE.match(tail[pair.end():] if pair else tail)
    # An unsigned percentage after a comma can belong to a different metric.
    if change and not change[1] and change[2][0].isdigit() and "(" not in change[0]:
        change = None
    rate = _rate(change)
    if not pair and rate is None:
        return None, None
    if pair:
        if dated:
            if abs(int(dated[3]) - int(dated[5])) != 1:
                return None, None
            a, b = Decimal(dated[1]), Decimal(dated[4])
            if dated[3] < dated[5]:
                a, b = b, a
        else:
            a, b = map(Decimal, pair.groups())
        if ((a > b and re.search(r"fell|declined", pair[0], re.I)) or
                (a < b and re.search(r"rose|grew|increased", pair[0], re.I))):
            return None, "The adjusted EPS direction contradicts the stated amounts."
        if rate is not None and _consistent(a, b, rate) is False:
            return None, "Adjusted EPS growth contradicts the stated amounts."
    # Separate unrelated metrics before and after the comparison. Retain a
    # leading quarter when it scopes a list of results ("Q3 ... revenue, EPS").
    lead = re.split(r"[,;—]|\band\b", claim[:label.start()], flags=re.I)[-1]
    after = re.split(r",? with |,? and | — | because ", tail, flags=re.I)[0]
    scope = lead + label[0] + after
    if (_NON_QUARTER.search(scope) or re.search(
            r"\b(?:forecast|hypothetical|assume|scenario|guidance|guide[ds]?|basic|normalized|underlying|"
            r"non[- ]IFRS|foreign|CAD|AUD|EUR|HKD|TWD)\b", scope, re.I)):
        return None, None
    quarters = _Q.findall(scope)
    if dated and len(quarters) == 2:
        quarters = [(dated[2], max(dated[3], dated[5]))]
    if not quarters:
        if re.search(r"\bFY\s*['’]?\d{2,4}\b", scope, re.I):
            return None, None
        quarters = [(n, y) for n, y in _Q.findall(claim[:label.start()]) if y]
    if len(quarters) > 1:
        # Accept only explicitly ordered current and previous-year quarters.
        if (len(quarters) != 2 or not pair or not quarters[0][1] or not quarters[1][1]
                or quarters[0][0] != quarters[1][0]
                or int(quarters[0][1]) - int(quarters[1][1]) != 1):
            return None, None
        quarters = quarters[:1]
    if not pair and ((not key and not quarters) or "$" in after):
        return None, None
    possible = []
    for name, row in rows.items():
        if key and name != key:
            continue
        if (("core" in label[0].lower()) != ("core" in row.label.lower())
                or "diluted" in label[0].lower() and "diluted" not in row.label.lower()):
            continue
        q, year = row.period.split()
        if any(q != "Q"+n or y and y[-2:] != year[-2:] for n, y in quarters):
            continue
        possible.append(row)
    if len(possible) != 1:
        return None, "The cited adjusted EPS row does not match the claimed period or basis." if key in rows else None
    row = possible[0]
    if not pair and row.growth_pct is None and re.search(r"\b(?:issuer.reported|as reported)\b", scope, re.I):
        # An implied growth rate cannot establish that the issuer printed it.
        return None, None
    current, prior = Decimal(str(row.current)), Decimal(str(row.prior))
    if pair and (a, b) != (current, prior):
        if key or quarters or (a, b) == (prior, current):
            return None, "The adjusted EPS amounts or their order conflict with the issuer’s quarter."
        return None, None
    if rate is not None:
        if (row.growth_pct is not None and
                abs(rate - Decimal(str(row.growth_pct))) > Decimal(".5").scaleb(rate.as_tuple().exponent)):
            return None, "The adjusted EPS growth rate conflicts with the issuer’s reported change."
        if _consistent(current, prior, rate) is not True:
            if pair or key or quarters:
                return None, "Adjusted EPS growth conflicts with the issuer’s quarterly figures."
            return None, None
    return row, None


def _summary(blocks, warnings, matches):
    if blocks:
        return "blocked", blocks[0]["reason"]
    if warnings:
        return "warning", warnings[0]["reason"]
    if matches:
        row = matches[0].get("row")
        if row:
            return "verified", (f"{row['period']} {row['label']} matches the filing "
                                "($%.2f vs $%.2f a year earlier)." % (row["current"], row["prior"]))
        return "verified", "Adjusted EPS matches the issuer’s disclosed comparison."
    return "unused", "The report makes no historical adjusted EPS growth claim to verify."


def _quantitative(claim):
    """Catch an undeclared numeric premise, even an abbreviated 'EPS +15%'."""
    for label in EPS.finditer(claim):
        tail = claim[label.end():]
        if (_PAIR.match(tail) or _DATED_PAIR.match(tail) or _CHANGE.match(tail)
                or re.match(r"\s+(?:growth )?(?:of )?[+−-]?\d+(?:\.\d+)?\s*%", tail)
                or re.search(r"\b[+−-]?\d+(?:\.\d+)?%\s*$", claim[:label.start()])
                and re.match(r"\s+growth", tail, re.I)):
            return True
    return False


def assess(report: dict, evidence: IssuerEps, *, historical=False) -> dict:
    """Return audit fields only. Never mutate the saved decision during replay."""
    rows = _rows(evidence)
    raw = report.get("adjusted_eps_comparisons")
    declarations = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    use = report.get("adjusted_eps_use")
    blocks, warnings, matches, context, verified = [], [], [], [], []
    processed = set()
    for claim, decisive in _sentences(report):
        applicable = [(i, d) for i, d in enumerate(declarations)
                      if _text(d.get("claim")).rstrip(".") == claim.rstrip(".")]
        index, item = applicable[0] if len(applicable) == 1 else (None, {})
        impact, basis = item.get("impact"), item.get("basis")
        key = _text(item.get("fact_id"))
        row, conflict = _check_row(claim, rows, key)
        proofs = []
        unknown = unsupported_claims([claim], [], evidence, table_matches=proofs, context_only=context)
        quantitative = _quantitative(claim)
        if not (applicable or row or conflict or unknown or proofs or quantitative):
            continue
        if item:
            processed.add(index)
        elif (not quantitative and not proofs and not conflict and
              re.search(r"\$[\d.]+ (?:of )?normalized EPS\b", claim, re.I)
              and not re.search(r"\b(?:yoy|y/y|qoq|growth|decline|versus|vs|rose|fell)\b", claim, re.I)):
            context.append(claim)
            continue
        elif not quantitative and not proofs and _UNKNOWN.search(claim):
            # Explicitly declining to compare is a disclosure, not an EPS premise.
            context.append(claim)
            continue
        material = (impact == "material" or
                    (decisive or _DRIVER.search(claim)) and
                    (quantitative or re.search(r"\b(?:grew|rose|declined|fell|versus|vs)\b", claim, re.I)))
        quote = _text(item.get("issuer_quote"))
        if row:
            proofs = [dict(claim=claim, row=asdict(row), issuer_quote=row.quote,
                           source=evidence.url, filed=evidence.filed)]
        elif not key and quote and evidence.supports(quote) and claim.rstrip(".") in quote:
            # Paraphrases need a period-bound row or the existing table verifier.
            proofs = [dict(claim=claim, issuer_quote=quote, source=evidence.url, filed=evidence.filed)]
        changed = evidence.basis_note or (row and row.basis_note)
        if conflict:
            blocks.append(dict(claim=claim, reason=conflict))
            continue
        if changed and (row or proofs or item):
            reason = "The issuer changed its adjusted EPS basis without recasting prior figures."
            if material or basis == "comparable" or _COMPARABLE.search(claim):
                blocks.append(dict(claim=claim, reason=reason))
                continue
            if row:
                reason = (f"{row.period} {row.label} matches the filing "
                          "($%.2f vs $%.2f), but the issuer changed the basis without recasting prior figures."
                          % (row.current, row.prior))
            warnings.append(dict(claim=claim, reason=reason))
        declared = (basis == "comparable" and impact == "material" and _text(item.get("reason"))
                    and use == "material" and (not key or row))
        if material and (not proofs or not (historical or declared)):
            blocks.append(dict(claim=claim, reason="A decision depends on adjusted EPS without verified comparable evidence."))
            continue
        if proofs:
            matches.extend(proofs)
            if item:
                verified.append({**item, "issuer_quote": proofs[0]["issuer_quote"]})
        if not proofs or (basis in ("uncertain", "reported_only") and not changed):
            warnings.append(dict(claim=claim, reason="Adjusted EPS is unverified context. Exclude it from the investment case."))
    if not historical and any(i not in processed and d.get("impact") != "material"
                              for i, d in enumerate(declarations)):
        warnings.append(dict(claim="Unmatched declaration",
                             reason="An adjusted EPS reference could not be linked to the judge’s reasoning."))
    missing = [d for i, d in enumerate(declarations) if i not in processed and d.get("impact") == "material"]
    if missing or (use == "material" and not any(d.get("impact") == "material" for d in verified) and not blocks):
        blocks.append(dict(claim="Material declaration", reason="The judge’s material adjusted EPS claim lacks a matching evidence record."))
    status, summary = _summary(blocks, warnings, matches)
    return dict(adjusted_eps_comparisons=verified, adjusted_eps_review_required=bool(blocks),
                unsupported_adjusted_eps_claims=[b["claim"] for b in blocks],
                adjusted_eps_table_matches=matches, adjusted_eps_context=context,
                adjusted_eps_review=dict(version=POLICY_VERSION, status=status, summary=summary,
                    url=evidence.url, filed=evidence.filed, basis_note=evidence.basis_note,
                    evidence_marker=evidence_marker(evidence),
                    warnings=warnings, blocks=blocks, declarations=declarations))
