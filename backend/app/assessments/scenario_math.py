"""Compute an independent analyst's 36-month estimate without choosing the model or odds."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import math

CASE = {"type": "object", "additionalProperties": False,
        "properties": {"name": {"type": "string"}, "price_usd": {"type": "number"},
                       "probability_pct": {"type": "number"}},
        "required": ["name", "price_usd", "probability_pct"]}
SCENARIOS = {"anyOf": [{"type": "null"}, {
    "type": "object", "additionalProperties": False,
    "properties": {"basis": {"type": "string", "enum": ["weighted", "discretionary"]},
                   "cases": {"type": "array", "items": CASE}},
    "required": ["basis", "cases"]}]}

INSTRUCTION = (
    "Include scenarios_36m. Use null if you do not use a probability distribution. Otherwise give "
    "{basis, cases}, each case {name, probability_pct, price_usd}. Supply mutually exclusive, "
    "exhaustive outcomes in percentage points totaling 100 and nominal USD per current listed "
    "share on target_date, excluding dividends. Choose your own cases and odds. Use basis "
    "'weighted' ONLY to elect the probability-weighted mean as your three-year target. In that "
    "case set top-level target_usd to null and leave the arithmetic to Python. Use 'discretionary' "
    "if your chosen target is a different estimate, and give it in target_usd. Never use this "
    "field for the 12-month outlook. Do not invent scenarios to fill it."
)


def _decimal(n):
    if type(n) not in (int, float) or not math.isfinite(n) or n < 0:
        raise ValueError
    return Decimal(str(n))


def calculate(distribution, reported):
    """Return (issued target, calculation). An invalid election cannot fall back to a guess."""
    if distribution is None:
        return reported, None
    basis = distribution.get("basis") if isinstance(distribution, dict) else None
    try:
        if basis not in ("weighted", "discretionary") or set(distribution) != {"basis", "cases"}:
            raise ValueError
        rows = distribution["cases"]
        if not isinstance(rows, list) or len(rows) < 2:
            raise ValueError
        names, total, expected = set(), Decimal(0), Decimal(0)
        for row in rows:
            if not isinstance(row, dict) or set(row) != set(CASE["required"]):
                raise ValueError
            label = row["name"]
            if not isinstance(label, str) or not label.strip() or label.strip().casefold() in names:
                raise ValueError
            names.add(label.strip().casefold())
            weight = _decimal(row["probability_pct"])
            if weight > 100:
                raise ValueError
            total += weight
            expected += weight * _decimal(row["price_usd"])
        if total != 100:
            raise ValueError
        target = float((expected / 100).quantize(Decimal(".01"), rounding=ROUND_HALF_UP))
    except (ValueError, InvalidOperation, OverflowError):
        return (reported if basis == "discretionary" else None), {
            "status": "invalid", "reason": "Check distinct cases, nonnegative USD prices and odds totaling 100%."}
    return (target if basis == "weighted" else reported), {
        "status": "calculated", "basis": basis, "weighted_usd": target, "cases": rows,
        "reported_usd": reported,
    }
