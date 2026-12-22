"""NOW gross RSU vesting and cash-funded offset sensitivity, outside valuation."""
from datetime import date
from decimal import Decimal, localcontext

from .funding import roll_forward
from .ledger import ZERO, amount, reconcile_cash

SOURCE = "https://www.sec.gov/Archives/edgar/data/1373715/000137371526000096/now-20260930.htm"
VESTED_NINE_MONTHS = 12_407_000


def _issuance_path(quarters):
    """Rebuild from the fixed ledger. Do not change the original cash schedule."""
    if not isinstance(quarters, (list, tuple)) or len(quarters) != 12:
        raise ValueError("NOW dilution requires twelve quarterly ledgers")
    previous = date(2026, 9, 30)
    result = []
    for i, row in enumerate(quarters, 1):
        if (not isinstance(row, dict) or type(row.get("q")) is not int or row["q"] != i
                or row.get("status", "ready") != "ready"):
            raise ValueError("Missing, blocked or out-of-sequence quarter")
        end = date.fromisoformat(str(row.get("end")))
        if not 89 <= (end - previous).days <= 93 or end.month != previous.month % 12 + 3:
            raise ValueError("NOW dilution expects consecutive quarters from Q4 2026")
        previous = end
        fixed = row.get("ledger")
        if (not isinstance(fixed, dict) or fixed.get("share_policy") != "fixed"
                or fixed.get("lease_policy") != "operating" or fixed.get("status") != "ready"
                or not isinstance(fixed.get("inputs"), dict)
                or fixed != reconcile_cash(**fixed["inputs"])):
            raise ValueError("Expected reconciled fixed-share NOW operating lease ledger")
        result.append(reconcile_cash(**(fixed["inputs"] | {"share_policy": "issuance"})))
    return result


def _service(row):
    """If exact debt flows are supplied, reserve them before future receipts."""
    outlays = ZERO
    for item in row.get("dated_cash", ()):
        outlay = -amount("dated_cash", item["amount"], signed=True)
        if outlay < 0:
            raise ValueError("Only debt service belongs in the NOW dated payment schedule")
        outlays += outlay
    return outlays


def _simulate(quarters, ledgers, shares, cash, reserve, debt, price):
    # Ring-fence the largest cumulative remaining cash deficit. This prevents
    # an early buyback from starving a later principal payment or cash trough.
    needed = [reserve] * len(ledgers)
    for i in range(len(ledgers) - 1, 0, -1):
        needed[i-1] = max(reserve + _service(quarters[i]), needed[i] - ledgers[i]["owner_cash"])
    opening = shares
    issued = spent = bought = ZERO
    rows = []
    for i, (q, ledger) in enumerate(zip(quarters, ledgers)):
        service = _service(q)
        if service and cash < reserve + service:
            return dict(status="unavailable", failed_q=i+1, reasons=["Unfunded dated debt service"],
                        shortfall=reserve + service - cash, quarters=rows)
        # Integer units. Exactly 12,407,000 gross RSUs per three quarters.
        vested = Decimal((i+1) * VESTED_NINE_MONTHS // 3) - issued
        draw = ledger["inputs"]["net_borrowing"]
        repayment = max(ZERO, -draw)
        borrowing = max(ZERO, draw)
        available = ledger["owner_cash"]
        budget = max(ZERO, min(available - borrowing, cash + available - needed[i]))
        retire = ZERO if price is None else min(vested, budget // price)
        spend = ZERO if price is None else retire * price
        funded = roll_forward(
            ledger=ledger, opening_cash=cash, reserve=reserve, opening_debt=debt,
            opening_shares=shares, grants=vested, vested=vested, buybacks=spend,
            repurchased_shares=retire, borrowing=borrowing, repayment=repayment, due=repayment,
        )
        if funded["status"] != "ready":
            return dict(status="unavailable", failed_q=i+1, reasons=funded["reasons"],
                        shortfall=funded["shortfall"], quarters=rows)
        rows.append(dict(
            q=i+1, end=str(q["end"]), opening_shares=shares, opening_cash=cash,
            gross_issuance=vested, repurchased_shares=retire, buyback_spend=spend,
            cash_before_buybacks=available, required_cash=needed[i], closing_cash=funded["closing_cash"],
            closing_shares=funded["closing_shares"], closing_debt=funded["closing_debt"],
        ))
        cash, debt, shares = funded["closing_cash"], funded["closing_debt"], funded["closing_shares"]
        issued += vested
        bought += retire
        spent += spend
    return dict(status="ready", opening_shares=opening, closing_shares=shares,
                gross_issuance=issued, repurchased_shares=bought, buyback_spend=spent,
                closing_cash=cash, dilution=(shares-opening)/opening, quarters=rows)


def simulate(quarters, *, shares, cash, reserve, debt, reference_price=None):
    """Compare no offset with repurchases at a constant external scenario price.

    Use September 2026 outstanding common shares, actual units and USD balances.
    Keep this comparison downstream of every intrinsic valuation calculation.
    """
    shares = amount("shares", shares)
    cash, reserve, debt = amount("cash", cash), amount("reserve", reserve), amount("debt", debt)
    price = None if reference_price is None else amount("reference_price", reference_price)
    if not shares or price == 0:
        raise ValueError("Positive shares and a positive price when provided are required")
    ledgers = _issuance_path(quarters)
    args = quarters, ledgers, shares, cash, reserve, debt
    with localcontext() as ctx:
        ctx.prec = 96
        no_offset = _simulate(*args, None)
        offset = (_simulate(*args, price) if price is not None else
                  dict(status="unavailable", reasons=["No external repurchase price"]))
    return dict(
        status=("unavailable" if no_offset["status"] != "ready" else offset["status"]),
        source=SOURCE, reference_price=price, no_offset=no_offset, affordable_offset=offset,
        basis="Three-year sensitivity, no per-share targets. Q3 2026 Form 10-Q Note 14 reports "
              "12.407 million RSUs vested in nine months. Repeat that gross pace as a proxy "
              "for employee issuance. Excludes unvested claims, tax withholding, employee "
              "purchase plans and option exercises. Reverse stock expense once. Retain all "
              "other cash. Repurchase at most current vesting at a constant comparison price "
              "from current cash generation excluding net borrowing, preserving the reserve "
              "and known future quarter-end cash deficits. Set aside dated debt service "
              "before the quarter where supplied. Other intraperiod needs are unmodeled.",
    )
