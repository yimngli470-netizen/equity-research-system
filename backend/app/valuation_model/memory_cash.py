"""Bridge a distribution DCF to a 12-month price for the memory-cycle route.

The DCF assumes residual cash is paid out as generated. That is a useful
discounting convention, but ex-distribution value alone can badly understate
a target for a business that retains much of its cash. Count only unspent
projected cash earned between the two dates and deduct the modeled payout.
"""
from datetime import date
from math import isfinite
import re

from sqlalchemy import select

from app.forecast.model import _add_months
from app.models.document import Document

VERSION = "mu-residual-cash-1"
SEC = "https://www.sec.gov/Archives/edgar/data/723125/"
DECLARATION = re.compile(r"declared a quarterly dividend of \$(\d+(?:\.\d+)?) per share", re.I)


async def dividend(db, at):
    doc = await db.scalar(select(Document).where(
        Document.ticker == "MU", Document.doc_type == "earnings_release", Document.date <= at
    ).order_by(Document.date.desc(), Document.id.desc()).limit(1))
    if not doc or not (doc.source_url or "").startswith(SEC) or (at - doc.date).days > 120:
        raise ValueError("A recent Micron SEC dividend declaration is required for retained cash.")
    text = " ".join((doc.content or "").split())
    declarations = set(m.group(0) for m in DECLARATION.finditer(text))
    if len(declarations) != 1:
        raise ValueError("Verify the new dividend declaration before estimating retained cash.")
    return dict(date=str(doc.date), source=doc.source_url, excerpt=declarations.pop())


def retention(dcf, at, due, declaration):
    quote = DECLARATION.fullmatch(declaration["excerpt"])
    if (not quote or not declaration["source"].startswith(SEC)
            or not 0 <= (at - date.fromisoformat(declaration["date"])).days <= 120
            or due != _add_months(at, 12) or dcf.get("financing")):
        raise ValueError("Invalid Micron cash or distribution basis.")
    quarterly = float(quote[1])
    flows = dcf["cash_flows"]
    total, days, last = 0., 0, None
    for row in flows:
        start, end = (date.fromisoformat(row[k]) for k in ("start", "end"))
        if start >= due:
            break
        if last is not None and start != last or start >= end or row["phase"] != "explicit":
            raise ValueError("Require continuous forecast quarters through the target.")
        last = end
        overlap = max(0, (min(end, due) - max(start, at)).days)
        days += overlap
        total += row["value"] * overlap / (end - start).days
    shares = dcf["target_shares"]
    if (days != (due-at).days or not all(isfinite(x) and x > 0 for x in (quarterly, shares, total))
            or total / shares < quarterly * 4):
        raise ValueError("Unfunded distributions or incomplete cash-flow window.")
    residual = total / shares - quarterly * 4
    return dict(version=VERSION, declaration=declaration, after_buybacks=total, target_shares=shares,
                assumed_annual_dividend=quarterly * 4, retained_per_share=round(residual, 2),
                price=round(dcf["price_at_horizon"] + residual, 2))


async def apply(db, at, due, method, scenarios):
    info = await dividend(db, at)
    for case in scenarios.values():
        if case["w_dcf"] != 1 or case.get("multiple_value") is not None:
            raise ValueError("Retained cash must never be added to a market multiple.")
        retained = retention(case["dcf"], at, due, info)
        case.update(retention=retained, blended=retained["price"])
    method.update(selected="Cycle DCF plus retained cash", target_basis="Ex-distribution DCF plus net cash retained to target")
    method["warnings"].append(
        "The DCF and its stress tests exclude cash earned before the target date. The 12-month price adds "
        "cash left after capex and funded buybacks, less four dividends at the latest declared rate. "
        "It assumes no other deployment or interest on retained cash. No opening surplus cash or "
        "acquisition value is added. Present DCF retains its cash-as-distributed convention.")
