"""Invert a frozen base-case equity DCF at the dated market close, never at the target.

Keep all explicit-quarter distributions, the post-forecast conversion path, share
count and terminal economics. Ask what constant annual net-income growth after
the explicit forecast would pay for the spot price. A sensitivity, never a target.
"""
from datetime import date
from math import isclose

from .economics import number


def reverse_dcf(case, at, price):
    try:
        d = case["dcf"]
        if d.get("financing"):
            return  # The fixed conversion inversion cannot replay dated debt service.
        start = date.fromisoformat(str(at))
        rate, stable = d["discount_rate"], d["terminal_growth"]
        shares = d["terminal_shares"]
        n = len(case["funded_quarters"])
        flows = d["cash_flows"]
        years = d["ni_years"]
        if (not 0 <= stable < rate or n != 12 or len(flows) <= n or len(years) != 3+len(flows)-n
                or not 0 < price or not 0 < shares or not 0 < years[2]
                or d["repurchase_reference_price"] != price):
            return
        prev = None
        explicit, pv, tail = 0., 0., []
        for i, row in enumerate(flows):
            a, b = [date.fromisoformat(row[k]) for k in ("start", "end")]
            if (prev and a != prev) or a >= b or (not prev and a > start):
                return
            prev = b
            factor = (1+rate)**(-((b-start).days/365.25))
            if i < n:
                if row["phase"] != "explicit":
                    return
                explicit += row["per_share"] * max(0, (b-max(a,start)).days)/(b-a).days * factor
                continue
            c = row["cash_conversion"]
            if (row["phase"] != "cash_settled_tail" or row["shares"] != shares or a < start
                    or not c >= 0 or not isclose(years[i-n+3]*c/shares, row["per_share"], abs_tol=1e-7)):
                return
            tail.append(c / shares * factor)
            pv += row["per_share"] * factor
        terminal = flows[-1]["per_share"] * (1+stable) / (rate-stable) * factor
        total = explicit + pv + terminal
        if (not isclose(total, d["fair_value_per_share"], abs_tol=.00501)
                or total <= 0 or tail[-1] <= 0):
            return
        tail[-1] *= 1+(1+stable)/(rate-stable)
        def value(growth):
            return explicit + years[2]*sum(k*(1+growth)**i for i,k in enumerate(tail,1))
        lo, hi = -1., 1.
        required = None
        if value(lo) < price <= value(hi):
            for _ in range(55):
                mid = (hi+lo)/2
                if value(mid) < price:
                    lo = mid
                else:
                    hi = mid
            required = round(hi,6)
        result = dict(price=price, as_of=str(start), year_three_income=years[2],
                      mature_income=round(years[-1]), end=str(prev), years=len(tail),
                      rate=rate, stable_growth=stable, required_growth=required,
                      flat_value=round(value(0),2), explicit_value=round(explicit,2),
                      terminal_share=round(terminal/total,4), present_value=d["fair_value_per_share"])
        if any(number(x) is None for k,x in result.items() if k not in {"as_of","end","required_growth"}):
            return
        return result
    except (KeyError, IndexError, TypeError, ValueError, ArithmeticError):
        return
