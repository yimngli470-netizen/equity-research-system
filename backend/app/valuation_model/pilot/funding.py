"""Funding constraints for a pilot quarter. No implicit borrowing or repurchase."""
from collections.abc import Mapping
from datetime import date
from decimal import Decimal, Inexact, localcontext

from .ledger import ZERO, Number, amount, reconcile_cash


def principal_due(
    start: date, end: date, maturities: Mapping[date, Number],
) -> Decimal:
    """Sum dated principal falling in (previous quarter end, this quarter end]."""
    if type(start) is not date or type(end) is not date or end <= start:
        raise ValueError("principal requires ordered quarter boundaries")
    if not isinstance(maturities, Mapping) or any(type(d) is not date for d in maturities):
        raise ValueError("maturities require a dated schedule")
    schedule = {d: amount("principal", v) for d, v in maturities.items()}
    return sum((v for d, v in schedule.items() if start < d <= end), ZERO)


def _balance(opening, changes, closing):
    return dict(opening=opening, changes=changes, closing=closing,
                residual=closing - opening - sum(changes.values()))


def roll_forward(
    *, ledger: dict, opening_cash: Number, reserve: Number,
    opening_debt: Number, opening_shares: Number,
    borrowing: Number = 0, repayment: Number = 0, due: Number = 0,
    distributions: Number = 0, opening_lease: Number = 0, lease_due: Number = 0,
    opening_awards: Number = 0, grants: Number = 0, forfeitures: Number = 0,
    vested: Number = 0, opening_legal_shares: Number | None = None,
    repurchased_shares: Number = 0, buybacks: Number = 0,
    new_shares: Number = 0, issuance_proceeds: Number = 0,
) -> dict:
    """Return closing liquidity, funded shares, debt and reasons to withhold.

    Opening cash includes the reserve and excludes restricted balances. Owner
    cash already includes net debt flows and senior distributions. External
    equity financing adds liquidity, never owner earnings. Paid distributions
    and buybacks spend liquidity. Unpaid cash remains on the balance sheet.

    In the fixed policy liquidity is economic cash after cash-equivalent pay.
    Track actual vesting separately where known. Explicit issuance uses legal
    shares and requires a vesting schedule. Dated due amounts can be supplied
    via principal_due. Call for each sub-period when liquidity is needed
    before quarter end. Omitted optional flows mean no such transaction.
    """
    if not isinstance(ledger, dict) or not isinstance(ledger.get("inputs"), dict):
        raise ValueError("a complete cash ledger is required")
    # A stale or altered number must not fund a path.
    if ledger != reconcile_cash(**ledger["inputs"]):
        raise ValueError("ledger does not reproduce from its inputs")
    raw = dict(
        opening_cash=opening_cash, reserve=reserve, opening_debt=opening_debt,
        opening_shares=opening_shares, borrowing=borrowing, repayment=repayment,
        due=due, distributions=distributions, opening_lease=opening_lease,
        lease_due=lease_due, opening_awards=opening_awards, grants=grants,
        forfeitures=forfeitures, vested=vested, repurchased_shares=repurchased_shares,
        buybacks=buybacks, new_shares=new_shares, issuance_proceeds=issuance_proceeds,
        opening_legal_shares=opening_shares if opening_legal_shares is None else opening_legal_shares,
    )
    x = {k: amount(k, v) for k, v in raw.items()}
    if not x["opening_shares"] or not x["opening_legal_shares"]:
        raise ValueError("opening shares must be positive")
    if bool(x["new_shares"]) != bool(x["issuance_proceeds"]):
        raise ValueError("new shares require matching issuance proceeds")
    if bool(x["repurchased_shares"]) != bool(x["buybacks"]):
        raise ValueError("repurchases require both shares and cash")
    l = ledger["inputs"]
    fixed = ledger["share_policy"] == "fixed"
    if fixed and (x["new_shares"] or x["buybacks"]):
        raise ValueError("fixed shares exclude additional funding shares and buybacks")
    if not fixed:
        if x["opening_legal_shares"] != x["opening_shares"]:
            raise ValueError("issuance requires the legal share count")
        if l["sbc"] and not (x["opening_awards"] or x["grants"]):
            raise ValueError("award roll-forward required to reverse stock compensation")
    if ledger["lease_policy"] == "operating" and (x["opening_lease"] or x["lease_due"]):
        raise ValueError("operating leases must not be charged again as debt")

    with localcontext() as ctx:
        ctx.prec = 96
        ctx.traps[Inexact] = True
        if x["borrowing"] - x["repayment"] != l["net_borrowing"]:
            raise ValueError("borrowing and repayment do not tie to net_borrowing")
        debt = x["opening_debt"] + x["borrowing"] - x["repayment"]
        lease = x["opening_lease"] + l["lease_additions"] - l["lease_principal"]
        if debt < 0 or lease < 0:
            raise ValueError("repayment exceeds outstanding principal")
        unpaid = max(ZERO, x["due"] - x["repayment"])
        unpaid_lease = max(ZERO, x["lease_due"] - l["lease_principal"])
        awards = x["opening_awards"] + x["grants"] - x["forfeitures"] - x["vested"]
        if awards < 0:
            raise ValueError("vesting and forfeitures exceed awards")
        legal = x["opening_legal_shares"] + x["vested"] + x["new_shares"] - x["repurchased_shares"]
        if legal <= 0:
            raise ValueError("closing shares must be positive")
        shares = x["opening_shares"] if fixed else legal
        after_buybacks = ledger["owner_cash"] - x["buybacks"]
        cash = x["opening_cash"] + after_buybacks + x["issuance_proceeds"] - x["distributions"]
        shortfall = max(ZERO, x["reserve"] - cash)
        reasons = list(ledger["reasons"])
        if unpaid or unpaid_lease:
            reasons.append("Unpaid debt or lease principal due in this period")
        if shortfall:
            reasons.append("Unfunded cash reserve or payments")
        audit = {
            "cash": _balance(x["opening_cash"], {
                "enterprise": ledger["fcff"], "interest": -ledger["after_tax_interest"],
                "borrowed": x["borrowing"], "repaid": -x["repayment"],
                "lease_additions": l["lease_additions"], "lease_principal": -l["lease_principal"],
                "senior_distributions": -l["senior_distributions"], "buybacks": -x["buybacks"],
                "issuance": x["issuance_proceeds"], "distributions": -x["distributions"],
            }, cash),
            "debt": _balance(x["opening_debt"],
                             {"borrowed": x["borrowing"], "repaid": -x["repayment"]}, debt),
            "lease": _balance(x["opening_lease"],
                              {"new": l["lease_additions"], "principal": -l["lease_principal"]}, lease),
            "awards": _balance(x["opening_awards"], {
                "granted": x["grants"], "forfeited": -x["forfeitures"], "vested": -x["vested"],
            }, awards),
            "legal_shares": _balance(x["opening_legal_shares"], {
                "vested": x["vested"], "issued": x["new_shares"], "repurchased": -x["repurchased_shares"],
            }, legal),
        }
        if any(row["residual"] for row in audit.values()):
            raise ArithmeticError("cash, claims or share balances failed to reconcile")
        return dict(
            status="unavailable" if reasons else "ready", reasons=reasons, inputs=x, audit=audit,
            closing_cash=cash, closing_debt=debt, closing_lease=lease,
            closing_shares=shares, closing_legal_shares=legal, closing_awards=awards,
            excess_cash=max(ZERO, cash - x["reserve"]), reserve=x["reserve"],
            shortfall=shortfall, unpaid_principal=unpaid, unpaid_lease_principal=unpaid_lease,
            cash_after_buybacks=after_buybacks,
        )
