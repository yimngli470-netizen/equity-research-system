"""Optional dated filing evidence for gaps in cash-flow SBC.

Quarterly substitution requires two reconciled annual bridges and discrete
quarterly confirmation. A separate reviewed annual forecast proxy never
substitutes a quarterly expense. Keep the original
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
    if not path.is_file() and ticker == "CEG":
        path = ROOT / "CEG.issuance.json"
    if not path.is_file() and ticker in ANNUAL_DIGESTS:
        path = ROOT / (ticker + ".annual.json")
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


# Exception for issuers reporting only award-type annual expense. A new filing
# requires independent review of whether award types still exhaust the note.
ANNUAL_DIGESTS = {"ETN": "0f441655a73d485e854d84bfc69b31cf3cc37557dd60dc04d725bdf75cb151d4"}
ANNUAL_POLICY = "annual-sbc-1"


def annual_ratio(proof):
    """Recompute the annual expense assumption from the original reviewed filing packet."""
    data = proof["filing"]
    canonical = (json.dumps(data, sort_keys=True, indent=2) + "\n").encode()
    digest = hashlib.sha256(canonical).hexdigest()
    if (proof["policy"] != ANNUAL_POLICY or digest != proof["sha256"]
            or digest != ANNUAL_DIGESTS.get(data["ticker"])):
        raise ValueError("Unreviewed annual compensation evidence.")
    sales, expense, ids = 0, 0, set()
    for year in data["annual"].values():
        if len(year["awards"]) != 3 or (number(year["sales"]) or 0) <= 0:
            raise ValueError("Incomplete annual compensation note.")
        sales += year["sales"]
        for award in year["awards"].values():
            if (number(award["expense"]) or 0) <= 0 or award["fact"] in ids:
                raise ValueError("Invalid or repeated award expense.")
            expense += award["expense"]
            ids.add(award["fact"])
    if len(ids) != 6 or not 0 < expense < sales:
        raise ValueError("Annual compensation bridge requires two complete years.")
    return expense / sales


def annual_basis(ticker, rows, at):
    """Use a dated two-year sales-weighted forecast assumption only for a complete disclosure gap."""
    if ticker not in ANNUAL_DIGESTS or len(rows) < 11 or any(
            r.stock_based_comp is not None for r in rows[:11]):
        return None
    path = ROOT / (ticker + ".annual.json")
    if not path.is_file():
        return None
    try:
        raw = path.read_bytes()
        data = json.loads(raw)
        proof = dict(policy=ANNUAL_POLICY, filing=data, sha256=hashlib.sha256(raw).hexdigest())
        ratio = annual_ratio(proof)
        through, captured = date.fromisoformat(data["through"]), date.fromisoformat(data["captured"])
        if (ticker != data["ticker"] or not through <= captured <= at or (at - through).days > 150
                or through != rows[0].period_end_date or str(rows[0].filed_date) != "2026-11-03"
                or str(rows[3].filed_date) != data["filed"]):
            raise ValueError("Review the annual compensation evidence date.")
        for i, r in enumerate(rows[:11]):
            fy, q = 2024 + (10-i)//4, (10-i)%4 + 1
            if (r.ticker != ticker or r.source != "edgar"
                    or r.source_url != "https://data.sec.gov/api/xbrl/companyfacts/CIK0001551182.json"
                    or r.period != f"Q{q} FY{fy}" or r.period_end_date != date(fy, q*3, 31 if q in (1, 4) else 30)
                    or not r.period_end_date <= r.filed_date <= captured or (number(r.revenue) or 0) <= 0):
                raise ValueError("Annual stock compensation requires the same issuer and consecutive fiscal disclosures.")
        for fy, start in (("2025", 3), ("2024", 7)):
            if sum(r.revenue for r in rows[start:start+4]) != data["annual"][fy]["sales"]:
                raise ValueError("Annual sales differ from the filed quarters.")
        return dict(proof, ratio=ratio, source=data["source"], captured=str(captured),
                    basis=f"FY2024–25 award expense / sales ({ratio:.3%}) from 10-K Note 14. "
                          "Forecast proxy only. Quarterly expense is unavailable.")
    except (KeyError, TypeError, AttributeError, OSError, ValueError) as exc:
        raise ValueError("Refresh and reconcile annual stock-compensation evidence.") from exc
