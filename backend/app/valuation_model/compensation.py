"""Optional dated filing evidence for gaps in cash-flow SBC.

The alternative expense tag is NOT interchangeable in general. Require two
reconciled annual bridges and discrete quarterly confirmation. Keep the original
statement rows intact, and use the evidence only after the observation date.
"""
from datetime import date, timedelta
import hashlib
import json
import re
from types import SimpleNamespace

from .economics import number
from .specialist import ROOT

TOTAL = "ShareBasedCompensation"
EXPENSE = "AllocatedShareBasedCompensationExpense"


def _equity_note(evidence, facts):
    """An opt-in second basis for partial disclosures, reviewed against a 10-K.

    Both years must match the stockholders' equity statement and the expense
    note in the same 10-K. Never treat an option-only APIC line as total SBC.
    """
    note = evidence["equity_note"]
    accession, filed = note["accession"], date.fromisoformat(note["filed"])
    cik = int(evidence["source"].split("CIK")[1].split(".")[0])
    root = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"
    if (not re.fullmatch(r"\d{10}-\d{2}-\d{6}", accession)
            or not note["url"].startswith(root)
            or not re.fullmatch(r"[\w.-]+\.htm", note["url"][len(root):])
            or len(note["years"]) != 2 or filed > date.fromisoformat(evidence["captured"])):
        raise ValueError("Check equity note citation.")
    for end, v in note["years"].items():
        found = [r for (tag, start, stop), data in facts.items() if tag == EXPENSE
                 and str(stop) == end and 350 <= (stop-start).days <= 380 for r in data
                 if r["accn"] == accession and r["form"] == "10-K" and r["filed"] == str(filed)]
        if (len(found) != 1 or (number(v["equity"]) or 0) <= 0
                or v["equity"] != v["expense"] or v["equity"] != found[0]["val"]):
            raise ValueError("The annual equity and expense amounts do not reconcile.")
    return note


def reconcile(rows, evidence, at):
    """Return a private calculation copy and audit trail, or decline the whole substitution."""
    partial = "equity_note" in evidence
    if len(rows) != 8 or (not partial and any(r.stock_based_comp is not None for r in rows)):
        raise ValueError("Expected an eight-quarter compensation window.")
    captured = date.fromisoformat(evidence["captured"])
    if not rows[0].period_end_date <= captured <= at or (at - rows[0].period_end_date).days > 150:
        raise ValueError("Review the stock-compensation evidence date.")
    url = evidence["source"]
    if not re.fullmatch(r"https://data\.sec\.gov/api/xbrl/companyfacts/CIK\d{10}\.json", url):
        raise ValueError("Expected a Companyfacts source.")
    for r in rows:
        if (r.ticker != evidence["ticker"] or r.source != "edgar" or r.source_url != url
                or not r.filed_date or not r.period_end_date <= r.filed_date <= captured):
            raise ValueError("Share-compensation evidence does not match the filed company and quarter.")
    if any(not 75 <= (a.period_end_date - b.period_end_date).days <= 100 for a, b in zip(rows, rows[1:])):
        raise ValueError("Missing consecutive quarters in share compensation.")
    facts = {}
    for tag in (TOTAL, EXPENSE):
        for r in evidence[tag]:
            start, end, filed = (date.fromisoformat(r[key]) for key in ("start", "end", "filed"))
            if r["form"] not in ("10-K", "10-Q") or filed > captured or end > rows[0].period_end_date:
                continue
            if (not start < end <= filed or (number(r["val"]) or 0) < 0 or number(r["val"]) is None
                    or not r["accn"]):
                raise ValueError("Unreconciled compensation amount.")
            facts.setdefault((tag, start, end), []).append(r)

    def value(tag, start, end, filed, form):
        items = facts.get((tag, start, end), [])
        current = [r for r in items if r["filed"] == str(filed) and r["form"] == form]
        if len(current) != 1 or len({r["val"] for r in items}) != 1:
            raise ValueError("Missing or revised share-compensation disclosure.")
        return current[0]["val"], current[0]["accn"]

    note = _equity_note(evidence, facts) if partial else None
    quarters = []
    previous = None
    prior_total = 0
    years = 0
    for row in reversed(rows):
        fp, fy = row.period.split(" FY")
        n = int(fp.removeprefix("Q"))
        if n not in range(1, 5) or (previous and (n, int(fy)) != (previous[0] % 4 + 1, previous[1] + (n == 1))):
            raise ValueError("Check fiscal sequencing in share compensation.")
        end, filed = row.period_end_date, row.filed_date
        form = "10-K" if n == 4 else "10-Q"
        starts = [start for tag, start, stop in facts if tag == EXPENSE and stop == end
                  and abs((stop - start).days - 91 * n) <= 14]
        if len(starts) != 1 or (previous and starts[0] != (previous[2] + timedelta(days=1) if n == 1 else previous[3])):
            raise ValueError("Check share-compensation period labels.")
        start = starts[0]
        ytd, accn = value(EXPENSE, start, end, filed, form)
        if n == 1:
            prior_total = 0
        elif previous is None:
            prior = [stop for tag, a, stop in facts if tag == EXPENSE and a == start and 75 <= (end-stop).days <= 100]
            if len(prior) != 1:
                raise ValueError("Missing starting share-compensation period.")
            entries = facts[EXPENSE, start, prior[0]]
            prior_total, _ = value(EXPENSE, start, prior[0], min(r["filed"] for r in entries), "10-Q")
        amount = ytd - prior_total
        if amount < 0:
            raise ValueError("Negative incremental share compensation.")
        if n == 4:
            if note and str(end) not in note["years"]:
                raise ValueError("Annual compensation note is stale.")
            if (not note or any(tag == TOTAL and b == end for tag, a, b in facts)) and (
                    (ytd, accn) != value(TOTAL, start, end, filed, form)):
                raise ValueError("Allocated expense and cash-flow compensation differ.")
            years += 1
        elif n > 1:
            discrete = [a for tag, a, b in facts if tag == EXPENSE and b == end and 75 <= (b-a).days <= 100]
            if (len(discrete) != 1 or discrete[0] != (previous[2] if previous else prior[0]) + timedelta(days=1)
                    or (amount, accn) != value(EXPENSE, discrete[0], end, filed, form)):
                raise ValueError("Standalone compensation differs from the cumulative change.")
        if n < 4 and any(tag == TOTAL and b == end for tag, a, b in facts):
            if not note or (ytd, accn) != value(TOTAL, start, end, filed, form):
                raise ValueError("Check the direct interim cash-flow disclosure before using an alternate tag.")
        if row.stock_based_comp is not None and (row.stock_based_comp != amount or not any(
                tag == TOTAL and b == end for tag, a, b in facts)):
            raise ValueError("Direct quarterly expense differs from the proposed supplement.")
        quarters.append(dict(end=str(end), amount=amount, ytd=ytd, accession=accn))
        previous = (n, int(fy), end, start)
        prior_total = ytd
    if years != 2:
        raise ValueError("Two complete annual comparisons are required.")
    return ([SimpleNamespace(stock_based_comp=q["amount"], revenue=r.revenue)
             for q, r in zip(reversed(quarters), rows)],
            dict(captured=str(captured), source=url, tags=[EXPENSE, TOTAL], quarters=quarters,
                 **({"equity_note": note} if note else {})))


def evidence_marker(ticker):
    """Invalidate cached valuation text on addition, removal or revision of a supplement."""
    if not re.fullmatch(r"[A-Z0-9.-]{1,15}", ticker):
        return None
    path = ROOT / (ticker + ".compensation.json")
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def supplement(ticker, rows, at):
    if (not re.fullmatch(r"[A-Z0-9.-]{1,15}", ticker) or len(rows) != 8
            or all(r.stock_based_comp is not None for r in rows)):
        return rows, None
    path = ROOT / (ticker + ".compensation.json")
    if not path.is_file():
        return rows, None
    try:
        raw = path.read_bytes()
        data = json.loads(raw)
        if "equity_note" not in data and any(r.stock_based_comp is not None for r in rows):
            return rows, None
        adjusted, proof = reconcile(rows, data, at)
    except (KeyError, TypeError, AttributeError, OSError, ValueError) as exc:
        raise ValueError("Refresh and reconcile the dated stock-compensation evidence.") from exc
    return adjusted, dict(proof, sha256=hashlib.sha256(raw).hexdigest())
