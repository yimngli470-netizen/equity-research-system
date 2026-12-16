"""Explain a historical-multiple disagreement using only that vintage's inputs.

These are one-at-a-time sensitivities, never replacement prices or ratings.
"""
from datetime import date
import math
from statistics import median

from .economics import number


def _positive(value):
    return (number(value) or 0) > 0


def _history(anchor, price_date):
    samples = anchor.get("samples")
    if not isinstance(samples, list) or len(samples) < 8:
        return
    prior = date.min
    ends = set()
    try:
        cutoff = date.fromisoformat(price_date)
        for row in samples:
            end, filed, day = (date.fromisoformat(row[k]) for k in ("end", "filed", "date"))
            if (not end <= filed < day <= cutoff or day <= prior or end in ends
                    or not all(_positive(row[k]) for k in ("ratio", "close", "shares", "denominator"))
                    or not math.isclose(row["ratio"], row["close"] * row["shares"] / row["denominator"])):
                return
            ends.add(end)
            prior = day
    except (KeyError, ValueError, TypeError, OverflowError):
        return
    return [r["ratio"] for r in samples]


def explain_gap(method, scenarios, close):
    """Only attribute a gap after reproducing its reported historical P/E leg."""
    gap = method.get("disagreement")
    base = (scenarios or {}).get("base") or {}
    anchor = method.get("comparable_anchor") or {}
    if not (gap and base.get("multiple_type") == "P/E" and _positive(close)
            and str(anchor.get("source")).startswith("Own post-filing closes")):
        return
    ratios = _history(anchor, method.get("price_date"))
    eps = base.get("multiple_eps")
    if not ratios or not _positive(eps):
        return
    pe = median(ratios)
    value = pe * eps
    if not all(_positive(x) and math.isclose(x, pe) for x in (anchor.get("multiple"), base.get("multiple_pe"))):
        return
    if not all(_positive(x) and math.isclose(x, value, abs_tol=.006)
               for x in (base.get("multiple_value"), gap.get("multiple"))):
        return
    n = len(ratios)
    latest = anchor["samples"][-1]
    recent = median(ratios[-4:])
    earlier = median(ratios[:-4])
    terms = base.get("valuation_inputs") or {}
    cycle = _positive(base.get("cycle_income"))
    label = "normalized EPS" if cycle else "trailing GAAP EPS at target"
    lines = [
        f"{n} post-filing prices through {latest['date']} give a median {pe:.2f}×. "
        f"Applied to ${eps:.2f} {label}, that gives ${value:,.2f}. "
        f"The {method['price_date']} close of ${close:,.2f} implies {close / eps:.2f}× on that same estimate.",
        f"Excluding the latest four observations gives ${earlier * eps:,.2f}. "
        f"Using only those four gives ${recent * eps:,.2f}.",
    ]
    info = dict(role="sensitivity_only", observations=n, last_sample=latest["date"], unit=label,
                eps=eps, median_pe=pe, price_implied_pe=close / eps, recent_pe=recent,
                excluding_recent_pe=earlier, recent_value=round(recent * eps, 2),
                excluding_recent_value=round(earlier * eps, 2), explanation=lines)
    margin = terms.get("sustainable_net_margin")
    if (cycle and _positive(margin) and latest["end"] == method.get("financial_end")
            and "historical mid-cycle margin" in anchor["source"]):
        # Same trailing sales, terminal growth and share count. Swap only the margin.
        aligned = latest["denominator"] / base["cycle_income"]
        required = margin * close / value
        info.update(historical_margin=margin * aligned, scenario_margin=margin,
                    price_implied_margin=required, same_margin_value=round(value * aligned, 2))
        lines.append(f"Historical multiples use a {margin * aligned:.1%} margin. The base case uses {margin:.1%}. "
                     f"Keeping the historical margin gives ${value * aligned:,.2f}. "
                     f"Matching the close at the median multiple requires {required:.1%}. "
                     "Check whether the margin improvement is already reflected in the multiple.")
    cash, spend = terms.get("operating_cash_margin"), terms.get("capex_margin")
    if (method.get("explicit_reinvestment") and isinstance(cash, list) and isinstance(spend, list)
            and len(cash) == len(spend) > 0 and all(number(v) is not None for v in cash + spend)):
        margins = [a - b for a, b in zip(cash, spend)]
        info["cash_after_capex_margins"] = margins
        lines.append("Operating cash less capital spending, before buybacks, as a share of sales by year is "
                     + ", ".join(f"{x:.1%}" for x in margins) + ".")
    stress = method.get("cash_stress") or {}
    if _positive(stress.get("low")) and _positive(stress.get("high")):
        lines.append(f"Changing one cash-flow assumption at a time gives a DCF range of "
                     f"${stress['low']:,.2f} to ${stress['high']:,.2f}.")
    return info
