"""Independent Arena purchase cases. No provider, research archive or account access."""
from decimal import Decimal, ROUND_FLOOR
from math import isfinite

import arena_runtime as f

VERSION = "purchase-case-v1"
NUMBERS = ("reference_usd", "target_3y_usd", "required_return_pct", "max_entry_usd")
EXPLANATIONS = ("valuation", "key_assumption", "opportunity_cost")
FIELDS = {**{k: {"type": "number"} for k in NUMBERS},
          **{k: {"type": "string"} for k in EXPLANATIONS}}
SCHEMA = {"anyOf": [{"type": "null"}, {"type": "object", "properties": FIELDS,
          "required": list(FIELDS), "additionalProperties": False}]}

MANDATE = """
For EVERY new purchase or increase in shares, give an entry object. Use null for
holds, trims and exits. You can keep cash. Use only public research and your own
account. Choose your own valuation method, assumptions and annual return hurdle.
All per-share values use the current US listing basis in USD. Provide:
- reference_usd: current share price used in your analysis.
- target_3y_usd: your central or expected share price three years from now.
- valuation: show the method and numbers behind that value, including the range
  if you use one. Make clear how investment needs affect the economics.
- required_return_pct: minimum acceptable annual price appreciation in positive
  percentage points, excluding dividends. Explain your hurdle in valuation.
- max_entry_usd: maximum acceptable cost per share including slippage and commission.
- key_assumption: the most consequential measurable assumption and what it
  implies for your valuation if wrong.
- opportunity_cost: why this allocation beats a specific alternative or keeping cash.
Give a concrete, observable exit condition in invalidation. Keep each explanation concise.
The simulator computes annualized price appreciation from your prices, sizes at a
fresh quote and enforces BOTH your limit and your three-year hurdle on the all-in
purchase cost. No unfilled instruction carries over to another review.
Return only the requested JSON."""


def annual_return(target, price):
    return round(100 * ((target / price) ** (1 / 3) - 1), 4)


def case(value):
    """Invalid purchase evidence blocks only that purchase. Preserve the raw receipt."""
    if not isinstance(value, dict) or set(value) != set(FIELDS):
        return None
    if any(not isinstance(value[k], str) or not value[k].strip() or len(value[k]) > 12000
           for k in EXPLANATIONS):
        return None
    try:
        numbers = {k: f.number(value[k], positive=True) for k in NUMBERS}
        target = numbers["target_3y_usd"]
        expected = annual_return(target, numbers["reference_usd"])
        if not isfinite(expected):
            return None
        # Never round the manager's ceiling or its hurdle-implied maximum up.
        rate = Decimal(str(numbers["required_return_pct"])) / 100
        discounted = Decimal(str(target)) / (1 + rate) ** 3
        cap = min(Decimal(str(numbers["max_entry_usd"])), discounted)
        limit = float(cap.quantize(Decimal(".01"), rounding=ROUND_FLOOR))
    except (ArithmeticError, ValueError):
        return None
    return dict(value, expected_return_pct=expected, effective_max_usd=limit)


def exceeds_limit(entry, quantity, price, commission):
    """Check both per-share economics and the actual cent-rounded cash debit."""
    total = Decimal(str(price)) * quantity + Decimal(str(commission))
    booked = Decimal(str(f.fill_cash(quantity, price, commission, True)))
    return max(total, booked) > Decimal(str(entry["effective_max_usd"])) * quantity
