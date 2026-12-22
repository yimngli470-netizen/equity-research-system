"""Audit saved forecast assumptions and carry three explicit years through maturity."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from app.forecast.model import _add_months


def number(value) -> Decimal:
    """Interpret archived JSON decimals at their printed precision."""
    try:
        x = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"Missing or invalid numeric input: {value!r}") from exc
    if not x.is_finite():
        raise ValueError("Inputs must be finite")
    return x


def day(value) -> date:
    if type(value) is date:
        return value
    if not isinstance(value, str):
        raise ValueError("A fiscal or valuation date is missing")
    return date.fromisoformat(value)


def quarter_ends(rows, *, anchor=None, key="end"):
    """Validate sequence including leap and 52/53-week calendars, without sorting."""
    if not isinstance(rows, (list, tuple)) or len(rows) != 12:
        raise ValueError("Expected exactly 12 quarters")
    ends = []
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict) or type(row.get("q")) is not int or row["q"] != n:
            raise ValueError(f"Quarter {n} missing or out of sequence")
        ends.append(day(row.get(key)))
    bounds = [day(anchor), *ends] if anchor is not None else ends
    lengths = [(b - a).days for a, b in zip(bounds, bounds[1:])]
    for i, days in enumerate(lengths):
        if days not in (84, 91, 98, 112, 119) and not 89 <= days <= 93:
            raise ValueError(f"Invalid quarter ending {bounds[i+1]}")
        if i >= 3:
            span = lengths[i-3:i+1]
            if sum(span) not in (364, 365, 366, 367, 371):
                raise ValueError(f"Invalid fiscal year ending {bounds[i+1]}")
            if max(span) > 98 and sorted(span)[:3] != [84, 84, 84]:
                raise ValueError("A long Q4 requires three preceding 12-week quarters")
    return ends


def validate_forecast(projections, assumptions, *, actual_revenue=None):
    """Check operating inputs *before* allowing the compiler to hide substitutions.

    Saved rates are rounded to 4 decimals. Revenue and operating income are rounded
    to whole dollars. Reconcile at these precisions, preserving the source arrays.
    """
    if not isinstance(projections, dict) or not isinstance(assumptions, dict):
        raise ValueError("Missing saved forecast")
    scenarios = assumptions.get("scenarios")
    if not isinstance(scenarios, dict):
        raise ValueError("Missing original scenarios")
    if actual_revenue is not None and len(actual_revenue) != 4:
        raise ValueError("Need four filed revenue anchors")
    calendar = None
    audit = {}
    for name in ("bear", "base", "bull"):
        raw, compiled = scenarios.get(name), projections.get(name)
        if not isinstance(raw, dict) or not isinstance(compiled, dict):
            raise ValueError(f"Missing {name} assumptions or compiled forecast")
        rows = compiled.get("quarters")
        ends = quarter_ends(rows, key="end_approx")
        if calendar and calendar != ends:
            raise ValueError("Scenario calendars differ")
        calendar = ends
        adjustments = compiled.get("adjustments", [])
        if not isinstance(adjustments, list) or any(
            not isinstance(a, str) or "padded" in a or "truncated" in a for a in adjustments
        ):
            raise ValueError(f"{name} has padded or truncated assumptions")
        for key in ("revenue_yoy_path", "operating_margin_path", "gross_margin_path", "opex_ratio_path"):
            values = raw.get(key)
            if key in ("gross_margin_path", "opex_ratio_path") and values is None:
                continue
            if not isinstance(values, list) or len(values) != 12:
                raise ValueError(f"{name} needs 12 explicit values for {key}")
            for v in values:
                number(v)
        deltas = []
        for i, row in enumerate(rows):
            label = f"{name} Q{i+1}"
            growth = number(raw["revenue_yoy_path"][i])
            margin = number(raw["operating_margin_path"][i])
            sales, ebit = number(row.get("revenue")), number(row.get("operating_income"))
            if sales <= 0 or growth <= -1 or abs(margin) > 1:
                raise ValueError(f"{label} unsupported operating assumptions")
            dg = number(row.get("revenue_yoy")) - growth
            dm = number(row.get("operating_margin")) - margin
            if max(abs(dg), abs(dm)) > Decimal("0.00005"):
                raise ValueError(f"{label} compiled growth or margin differs from raw path")
            if abs(ebit - sales * margin) > 1:
                raise ValueError(f"{label} EBIT does not reconcile")
            delta = None
            if actual_revenue is not None or i >= 4:
                prior = number(actual_revenue[i] if i < 4 else rows[i-4]["revenue"])
                delta = sales - prior * (1 + growth)
                # Half a dollar of rounding on each of the two reported sales amounts.
                if abs(delta) > Decimal("0.5") * (2 + growth) + Decimal("0.001"):
                    raise ValueError(f"{label} revenue does not reconcile")
            deltas.append(dict(q=i+1, growth_delta=dg, margin_delta=dm,
                               sales_delta=delta, ebit_delta=ebit - sales * margin))
        audit[name] = dict(adjustments=list(adjustments), deltas=deltas,
                           revenue_anchors_verified=actual_revenue is not None)
    return audit


def annual_path(quarters, ends, *, basis, growth, years, hold, mature_margin,
                mature_nopat_margin=None, initial_return=None, mature_return=None,
                extension_growth=None):
    """Return fiscal years 1..N and the first perpetuity year.

    Owner margins are already net of investment. The enterprise reference instead
    funds next year's new sales a year in advance at the specified incremental
    return. Margin gains on existing assets are never attributed to that spend.
    """
    if type(years) is not int or type(hold) is not int or not 0 <= hold < years - 3:
        raise ValueError("Allow at least one transition year after the 12 quarters and hold")
    if basis not in ("owner", "enterprise"):
        raise ValueError("Expected owner or enterprise basis")
    owner = basis == "owner"
    if owner and (initial_return is not None or mature_return is not None):
        raise ValueError("Owner cash margin already includes reinvestment")
    if not owner:
        initial_return, mature_return = number(initial_return), number(mature_return)
        if initial_return <= 0 or mature_return <= growth or mature_nopat_margin is not None:
            raise ValueError("Specify positive returns funding growth and one mature NOPAT margin")
    target = number(mature_margin)
    if not 0 < target <= 1:
        raise ValueError("Mature margin must be positive and no more than 100%")
    path = []
    for i in range(0, 12, 4):
        group = quarters[i:i+4]
        if any(number(q.get("revenue")) <= 0 for q in group):
            raise ValueError("Quarterly revenue must be positive")
        sales, profit, fcff, cash = (
            sum(number(q.get(key)) for q in group)
            for key in ("revenue", "nopat", "fcff", "owner_cash" if owner else "fcff")
        )
        path.append(dict(year=len(path)+1, end=str(ends[i+3]), revenue=sales,
                         growth=sales / path[-1]["revenue"] - 1 if path else None,
                         nopat=profit, nopat_margin=profit/sales, cash=cash,
                         cash_margin=cash/sales, reinvestment=sum(number(q["net_investment"]) for q in group)
                         if all("net_investment" in q for q in group) else profit-fcff,
                         incremental_return=None))
    last = path[-1]
    start_growth = last["growth"] if extension_growth is None else number(extension_growth)
    if not -1 < start_growth <= 1:
        raise ValueError("Extension growth must be above -100% and at most 100%")
    start_margin = last["cash_margin"]
    if owner and any("extension_cash" in q for q in quarters[-4:]):
        normalized = sum(number(q.get("extension_cash")) for q in quarters[-4:])
        start_margin = normalized/last["revenue"]
        last.update(normalized_margin=start_margin, normalization=normalized-last["cash"])
    terminal_nopat = target if not owner else (
        last["nopat_margin"] if mature_nopat_margin is None else number(mature_nopat_margin)
    )
    if not 0 < terminal_nopat <= 1:
        raise ValueError("Need a profitable mature operating path")
    for year in range(4, years+2):
        w = min(Decimal(1), number(max(0, year-3-hold)) / (years-3-hold))

        def fade(start, finish):
            return (1-w)*start + w*finish

        g = fade(start_growth, growth)
        sales = path[-1]["revenue"] * (1+g)
        op = fade(last["nopat_margin"], terminal_nopat)
        row = dict(year=year, end=str(_add_months(ends[-1], 12*(year-3))),
                   revenue=sales, growth=g, nopat=sales*op, nopat_margin=op,
                   incremental_return=None, reinvestment=None)
        if owner:
            margin = fade(start_margin, target)
            row.update(cash_margin=margin, cash=sales*margin)
        else:
            row["incremental_return"] = fade(initial_return, mature_return)
        path.append(row)
    for i, row in enumerate(path):
        if not owner and i >= 3:
            if row["nopat"] <= 0:
                raise ValueError("Negative operating profit requires a physical investment schedule")
            next_g = path[i+1]["growth"] if i+1 < len(path) else growth
            if next_g < 0:
                raise ValueError("A declining business needs explicit disinvestment evidence")
            spend = row["nopat"] * next_g / row["incremental_return"]
            row.update(reinvestment=spend, cash=row["nopat"]-spend,
                       cash_margin=(row["nopat"]-spend)/row["revenue"])
        if i:
            prev = path[i-1]
            sales_effect = prev["nopat_margin"] * (row["revenue"]-prev["revenue"])
            margin_effect = row["revenue"] * (row["nopat_margin"]-prev["nopat_margin"])
            invested = prev["reinvestment"]
            row.update(sales_effect=sales_effect, margin_effect=margin_effect,
                       lagged_return=((row["nopat"]-prev["nopat"]) / invested
                                      if invested is not None and invested > 0 else None))
    return path[:-1], path[-1]
