"""Explain a saved DCF with the same issuer's funded, forward GAAP earnings.

Current presentation only. Holding a multiple fixed is a sensitivity. This module
does not issue a price forecast, adjust the stored valuation or score an entry.
"""
from datetime import date
import math

from app.forecast.model import _add_months
from .economics import number, peer_basket, window_total


def _positive(x):
    return (number(x) or 0) > 0


def _concentration(pt, base, due):
    """Contribution to *earnings yield*, distinct from basket investment weights."""
    a = pt.method.get("comparable_anchor") or {}
    try:
        if (a.get("aggregation") != "earnings_yield_v1" or base.get("multiple_type") != "P/E"
                or a["earnings_start"] != str(pt.as_of) or a["earnings_end"] != str(due)
                or not math.isclose(base["multiple_eps"], base["eps_at_horizon"])):
            return
        rows = a["constituents"]
        pe = peer_basket(rows)["pe"]
        if (not math.isclose(pe, a["pe"]) or not math.isclose(pe * base["multiple_adjustment"], base["multiple_pe"])
                or not math.isclose(base["multiple_eps"] * base["multiple_pe"], base["multiple_value"], abs_tol=.00501)
                or any(not isinstance(r["ticker"], str) or r["ticker"] == pt.ticker
                       or date.fromisoformat(r["price_date"]) > pt.as_of
                       or not math.isclose(r["price"] / r["eps"], r["pe"]) for r in rows)):
            return
        contributions = {r["ticker"]: r["weight"] / r["pe"] for r in rows}
        name = max(contributions, key=contributions.get)
        share = contributions[name] / math.fsum(contributions.values())
        if _positive(share) and share <= 1:
            return {"count": len(rows), "largest": name, "yield_share": share}
    except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError):
        return


def pricing_test(pt):
    """Require two complete contiguous 12-month EPS windows from the same case."""
    try:
        m, cases = pt.method, pt.scenarios
        due = _add_months(pt.as_of, 12)
        end = _add_months(due, 12)
        if (m["status"] != "ready" or pt.horizon_months != 12 or m["earnings_basis"] != "GAAP"
                or m["valuation_date"] != str(pt.as_of) or m["target_date"] != str(due)
                or m["earnings_start"] != str(due) or m["earnings_end"] != str(end)
                or not 0 <= (pt.as_of - date.fromisoformat(m["price_date"])).days <= 7
                or not _positive(pt.price_at) or not _positive(pt.price_target)
                or any(f["level"] == "block" for f in (m.get("reconciliation") or {}).get("findings", []))
                or set(cases) != {"bear", "base", "bull"}):
            return
        probs = pt.probabilities
        if (any(number(probs[k]) is None or not 0 <= probs[k] <= 1 or number(c["w_dcf"]) != 1
                or not _positive(c["dcf"]["price_at_horizon"])
                or not math.isclose(c["dcf"]["price_at_horizon"], c["blended"], abs_tol=.00501)
                for k, c in cases.items())
                or not math.isclose(sum(probs[k] for k in cases), 1)
                or not math.isclose(sum(probs[k] * cases[k]["blended"] for k in cases),
                                    pt.price_target, abs_tol=.01001)):
            return
        base = cases["base"]
        quarters = base["funded_quarters"]
        first = window_total(quarters, pt.as_of, due, "eps")
        second = window_total(quarters, due, end, "eps")
        if not (_positive(first) and _positive(second) and math.isclose(second, base["eps_at_horizon"])):
            return
        close = pt.price_at
        figures = dict(first_eps=first, next_eps=second, current_pe=close / first,
                       flat_price_pe=close / second, base_dcf_pe=base["blended"] / second,
                       same_pe_price=close / first * second)
        if all(_positive(n) for n in figures.values()):
            return dict(**figures, role="sensitivity_only", price_date=m["price_date"],
                        peer=_concentration(pt, base, due))
    except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError):
        # Older/sparse receipts cannot support this comparison.
        return
