"""Reconcile CEG's issued shares, independently of its mixed cash/equity award expense.

The funding engine uses a dollar budget divided by a constant reference price.
Converting the observed issuance rate to dollars at that same price preserves the
share count. It never fills an absent historical stock compensation expense.
"""
from datetime import date
from hashlib import sha256
import json

from .economics import number
from .specialist import ROOT

POLICY = "ceg-plan-issuance-1"
DIGEST = "4c5d6421d57f25b886939828609b5e30629f0b02801f32a4e63509c38a2ea1e0"
FACTS = "https://data.sec.gov/api/xbrl/companyfacts/CIK0001868275.json"
THROUGH = date(2026, 9, 30)


def _issuance(data):
    # Employee incentive plans, acquisition consideration and treasury
    # purchases have distinct rows in both changes-in-equity statements.
    annual, prior, current = data["fy2025"], data["ytd2025"], data["ytd2026"]
    if len(current) != 3 or len(prior) != 3 or len(data["sales_usd"]) != 4:
        raise ValueError("Incomplete CEG issued-share history.")
    q4 = {key: annual[key] - sum(q[key] for q in prior) for key in ("employee", "buybacks")}
    q4["closing"] = annual["closing"]
    running = data["opening"]
    for row in [*prior, q4, *current]:
        running += row["employee"] + row.get("calpine", 0) - row["buybacks"]
        if running != row["closing"] or min(row.values()) < 0:
            raise ValueError("CEG issuance, Calpine and repurchases do not reconcile.")
    return 1000 * (q4["employee"] + sum(q["employee"] for q in current))


def _proof(data, price, price_date, at):
    digest = sha256((json.dumps(data, sort_keys=True, indent=2) + "\n").encode()).hexdigest()
    if digest != DIGEST or data["ticker"] != "CEG" or data["through"] != str(THROUGH):
        raise ValueError("Unreviewed CEG employee issuance evidence.")
    if (not THROUGH <= date.fromisoformat(data["captured"]) <= at or (at - THROUGH).days > 150
            or not 0 <= (at - price_date).days <= 7 or (number(price) or 0) <= 0):
        raise ValueError("Refresh CEG issuance evidence and current close before valuing dilution.")
    shares = _issuance(data)
    sales = sum(data["sales_usd"])
    ratio = shares * price / sales
    if not 0 < ratio < 1:
        raise ValueError("Invalid CEG employee share funding ratio.")
    basis = (f"TTM employee plan issuance of {shares:,} shares per ${sales / 1e9:.2f}B of sales, "
             f"equivalent to {ratio:.3%} at the reference close. Excludes Calpine consideration "
             "and buybacks. Cash awards stay in operating cash flow. Forecast dilution proxy only, "
             "with one pre-acquisition quarter and no assumption of repeated acquisition issuance.")
    return dict(policy=POLICY, filing=data, sha256=digest, captured=data["captured"], source=data["source"],
                start="2025-10-01", end=data["through"], shares=shares, sales=sales, ratio=ratio, basis=basis)


def ceg_issuance(ticker, fins, px, at):
    """Admit only a fully missing expense series and the reviewed, dated TTM denominator."""
    if ticker != "CEG" or len(fins) < 8 or any(r.stock_based_comp is not None for r in fins[:8]):
        return None
    path = ROOT / "CEG.issuance.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_bytes())
        proof = _proof(data, px.close, px.date, at)
        ends = ["2025-12-31", "2026-03-31", "2026-06-30", "2026-09-30"]
        for i, row in enumerate(reversed(fins[:4])):
            sources = {FACTS}
            if i == 3:
                sources.add(data["source"])
            if i == 0:
                sources.add(data["annual_source"])
            if (row.ticker != ticker or row.source != "edgar" or row.source_url not in sources
                    or str(row.period_end_date) != ends[i] or str(row.filed_date) != data["filed"][i]
                    or row.period != (f"Q{i} FY2026" if i else "Q4 FY2025")
                    or row.revenue != data["sales_usd"][i]):
                raise ValueError("CEG statements differ from the reviewed period, revenue or source.")
        return proof
    except (KeyError, TypeError, AttributeError, IndexError, OSError, ValueError) as exc:
        raise ValueError("Refresh and reconcile CEG's post-Calpine employee issuance bridge.") from exc


def check_issuance(method, cases, packet):
    """Recompute from the frozen review, without rereading a later file."""
    saved = method.get("compensation_evidence") or {}
    reviewed = packet.get("compensation_evidence") or {}
    if POLICY not in (saved.get("policy"), reviewed.get("policy")):
        return False
    funding = method["share_funding"]
    expected = _proof(saved["filing"], packet["price"], date.fromisoformat(packet["price_date"]),
                      date.fromisoformat(method["valuation_date"]))
    if (reviewed != expected or saved != expected or method["financial_end"] != expected["end"]
            or packet["price_date"] != method["price_date"] or packet["price"] != funding["reference_price"]
            or funding["stock_comp_ratio"] != expected["ratio"]
            or set(cases) != {"bear", "base", "bull"}
            or any(c.get("annual_sbc_ratio") != expected["ratio"] for c in cases.values())):
        raise ValueError("CEG dilution differs from the reviewed equity roll-forward or close.")
    return True
