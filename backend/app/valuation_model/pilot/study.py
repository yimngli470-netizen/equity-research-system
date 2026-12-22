"""Separate issuance of intrinsic and comparison receipts. No write path to House."""
from datetime import date
from decimal import Decimal as D
import hashlib
from pathlib import Path

from . import receipts
from .compare import compare, pair
from .issuers.now import CASES, VERSION, prepare, reprice, run_case
from .issuers.now_facts import M


def json_safe(x):
    if isinstance(x, dict):
        return {k: json_safe(v) for k, v in x.items()}
    if isinstance(x, (tuple, list)):
        return [json_safe(v) for v in x]
    if isinstance(x, D):
        return str(x)
    return x


def engine_version():
    root = Path(__file__).parent
    files = sorted(root.rglob("*.py")) + [root.parent/name for name in
            ("cash_budget.py", "software_cash.py", "servicenow_filings.csv", "routes.py")]
    return hashlib.sha256(b"".join(p.name.encode()+b"\0"+p.read_bytes() for p in files)).hexdigest()


def calculate(forecast, at):
    inputs = prepare(forecast, at)
    cases = {k: run_case(inputs, k) for k in CASES}
    base = cases["base"]
    tests = {"no_new_deals": dict(no_deals=True), "pay_up_1pt": dict(pay_shift=D(".01")),
             "collections_delayed_300m": dict(collection_delay=300*M),
             "seasonal_instead_of_guide": dict(guided=False),
             "flat_advances": dict(flat_advances=True),
             "compute_up_1pt": dict(extra_compute=D(".01")), "reserve_up_1b": dict(reserve=2500*M)}
    shocks = {k: pair(run_case(inputs, "base", **v)["value"]) for k, v in tests.items()}
    shocks["shorter_advantage"] = pair(reprice(base, hold=0))
    # Remove the tax benefit of the finite acquired amortization from the
    # transition anchor. Pre-amortization operating earnings are held fixed.
    runoff = [dict(q, extension_cash=q["extension_cash"] -
                   q["intangible_amortization"]*base["assumptions"]["tax"])
              for q in base["quarters"]]
    shocks["amortization_runoff"] = pair(reprice(dict(base, quarters=runoff)))
    grid = []
    for rate in (".09", ".10", ".11", ".12"):
        for margin in (".12", ".14", ".16", ".18", ".20"):
            grid.append(dict(rate=D(rate), mature_margin=D(margin),
                             **pair(reprice(base, rate=D(rate), mature_margin=D(margin),
                                            mature_nopat_margin=D(margin)+base["assumptions"]["net_reinvestment"]))))
    for case in cases.values():
        for horizon in ("today", "month_12"):
            v = case["value"][horizon]
            cash = sum(row["cash"]*row["discount"] for row in v["flows"])
            implied = (cash+v["pv_terminal"]+v["surplus"])/v["shares"]
            if abs(implied-v["per_share"]) > D(".0001"):
                raise ArithmeticError("PV replay failed")
    return dict(ticker="NOW", version=VERSION, engine=engine_version(), as_of=str(at),
                mode="reconstructed", status="research_only", forecast_id=inputs["packet"]["id"],
                packet=inputs["packet"], forecast_audit=inputs["audit"], history=inputs["history"],
                cases=cases, stresses=shocks, grid=grid,
                registration_quarters=[{k: q[k] for k in ("end", "revenue", "operating_income",
                                                           "owner_cash_proxy")}
                                       for q in base["quarters"]])


def run(directory, baseline_id, *, register=False):
    b = receipts.read(directory, baseline_id, kind="baseline")
    issuer = b["issuers"]["NOW"]
    try:
        if (b["mode"] != "reconstructed" or not issuer.get("financials")
                or issuer["financials"][0]["period_end_date"] != "2026-09-30"):
            raise ValueError("Missing or stale September filing")
        eps = issuer["shares"].get("weighted_average") or {}
        last = issuer["financials"][0]
        if (eps.get("diluted") != 1_043_011_000 or last.get("shares_outstanding") != eps["diluted"]
                or last.get("revenue") != 4_106_000_000 or last.get("operating_cash_flow") != 839_000_000
                or last.get("stock_based_comp") != 630_000_000 or last.get("free_cash_flow") != 748_000_000):
            raise ValueError("Refresh NOW share or cash evidence before a new run")
        f = issuer["forecast"]
        if not f or not f.get("inputs") or f["inputs"]["drivers"][-1]["end"] != "2026-09-30":
            raise ValueError("Missing sealed operating evidence")
        result = calculate(f, date.fromisoformat(b["as_of"]))
    except (KeyError, ValueError, ArithmeticError, TypeError, IndexError) as exc:
        receipts.seal(directory, "withheld", dict(baseline_id=baseline_id, version=VERSION,
                                                  ticker="NOW", reason=str(exc)))
        raise
    sealed = json_safe(dict(result, baseline_id=baseline_id))
    cid = receipts.seal(directory, "calculation", sealed)
    ids = dict(baseline=baseline_id, calculation=cid)
    # Comparisons are downstream. A quote is never required to produce intrinsic value.
    comparison = compare(issuer, result)
    ids["comparison"] = receipts.seal(directory, "comparison",
                                      json_safe(dict(comparison, calculation_id=cid)))
    if register:
        ids["registration"] = receipts.register(directory, baseline_id=baseline_id, calculation_id=cid)
    return ids, b, result, comparison
