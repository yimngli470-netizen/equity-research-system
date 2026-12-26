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


def _interim_cash(dcf, at, end):
    """Reconcile the two values using the actual cash dates and partial periods."""
    try:
        at, end = date.fromisoformat(str(at)), date.fromisoformat(str(end))
        rate = dcf["discount_rate"]
        today, horizon = dcf["fair_value_per_share"], dcf["price_at_horizon"]
        if not (at < end and all(_positive(v) for v in (rate, today, horizon))):
            return
        prior, interim = None, 0.
        for row in dcf["cash_flows"]:
            start, stop = date.fromisoformat(row["start"]), date.fromisoformat(row["end"])
            if (start >= stop or (prior is not None and start != prior)
                    or (prior is None and start > at) or number(row["per_share"]) is None):
                return
            prior = stop
            elapsed = max(0, (min(stop, end) - max(start, at)).days)
            interim += row["per_share"] * elapsed / (stop-start).days * (1+rate)**((end-stop).days/365.25)
        factor = (1+rate)**((end-at).days/365.25)
        # The two published prices are rounded to cents independently.
        if (not prior or prior < end or (not _positive(interim) and not (interim == 0 and dcf.get("financing")))
                or abs(today * factor - interim - horizon) > .005001 * (factor + 1)):
            return
        return dict(as_of=str(at), end=str(end), fair_value=today, price_at_horizon=horizon,
                    discount_rate=rate, interim_cash_at_horizon=round(interim, 2))
    except (TypeError, ValueError, KeyError, ArithmeticError):
        return


def explain_gap(method, scenarios, close, *, as_of=None):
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
    if "aggregate_net_margin" in (base.get("cycle_earnings") or {}):
        label = "annualized forecast EPS over twelve quarters"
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
    power = base.get("cycle_earnings") or {}
    if power and power.get("model") == anchor.get("model") and power.get("eps") == eps:
        if "aggregate_net_margin" in power:
            lines.append(f"Modeled annual net margins of "
                         + ", ".join(f"{m:.1%}" for m in power["annual_net_margins"])
                         + " apply to each year’s own sales. The mature margin applies only to DCF.")
        margin, sales = power.get("sustainable_net_margin"), power.get("average_sales_per_share")
        if _positive(sales) and _positive(margin) and math.isclose(sales * margin, eps):
            info.update(scenario_margin=margin, price_implied_margin=close / pe / sales)
            lines.append(f"Average annual sales of ${sales:,.2f} per funded share at a {margin:.1%} "
                         f"sustainable net margin give ${eps:.2f} of cycle EPS. Holding sales and P/E "
                         f"constant, the close requires a {close / pe / sales:.1%} margin. Historical "
                         "ratios include two subsequent reported years and overlap.")
    normalized = base.get("normalized_pe") or {}
    if normalized and "historical mid-cycle margin" in anchor["source"]:
        # When the same constant net margin is used for all historical samples
        # and for the forecast, it cancels exactly. The sensitivity is to sales.
        m = normalized.get("historical_margin")
        sales = normalized.get("sales")
        shares = (base.get("dcf") or {}).get("target_shares")
        if (all(_positive(v) for v in (m, sales, shares)) and m <= 1
                and normalized.get("applied_margin") == m
                and math.isclose(eps, sales*m/shares, rel_tol=1e-8)):
            ps = pe * m
            info["sales_test"] = sales_test = dict(target_sales=sales, equivalent_ps=ps,
                                                  flat_price_sales=close*shares/ps)
            lines.append(f"The same {m:.1%} margin cancels on both sides of the calculation. "
                         f"The multiple is equivalent to {ps:.2f}× sales on ${sales/1e9:.2f}B of target-year revenue. "
                         f"At the same shares and multiple, ${close*shares/ps/1e9:.2f}B would leave the price flat.")
            if latest["end"] == method.get("financial_end"):
                last_sales = latest["denominator"] / m
                sales_test.update(last_sales=last_sales, flat_sales_value=round(ps*last_sales/shares,2))
                lines.append(f"At trailing revenue of ${last_sales/1e9:.2f}B, this gives ${ps*last_sales/shares:,.2f}.")
    margin = terms.get("sustainable_net_margin")
    if (cycle and not base.get("normalized_pe") and _positive(margin) and latest["end"] == method.get("financial_end")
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
        if base.get("cash_budget"):
            rows = base["funded_quarters"]
            info["initial_cash_margins"] = margins
            margins = []
            for i in range(0, len(rows), 4):
                year = rows[i:i+4]
                after = sum(q["revenue"]*(q["operating_cash_margin"]-q["capex_margin"]) for q in year)
                margins.append(after/sum(q["revenue"] for q in year))
            lines.append("After the quarterly cash reconciliation, operating cash less capital spending "
                         "as a share of sales by forecast year is "
                         + ", ".join(f"{x:.1%}" for x in margins) + ".")
        else:
            lines.append("Operating cash less capital spending, before buybacks, as a share of sales by year is "
                         + ", ".join(f"{x:.1%}" for x in margins) + ".")
        info["cash_after_capex_margins"] = margins
    timing = _interim_cash(base.get("dcf") or {}, as_of or method.get("valuation_date"), method.get("target_date"))
    if timing and timing["price_at_horizon"] == gap.get("dcf"):
        info["dcf_timing"] = timing
        lines.append(f"Base DCF fair value on {timing['as_of']} is ${timing['fair_value']:,.2f}. "
                     f"Carrying that forward at {timing['discount_rate']:.2%} and subtracting "
                     f"${timing['interim_cash_at_horizon']:,.2f} per share of modeled interim cash "
                     f"in target-date dollars gives ${timing['price_at_horizon']:,.2f} on {timing['end']}. "
                     "The model assumes this cash leaves the business. Actual payouts could differ.")
    stress = method.get("cash_stress") or {}
    if _positive(stress.get("low")) and _positive(stress.get("high")):
        lines.append(f"Changing one cash-flow assumption at a time gives a DCF range of "
                     f"${stress['low']:,.2f} to ${stress['high']:,.2f}.")
    return info
