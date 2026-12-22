"""One-quarter enterprise and owner cash, with a second route from CFO.

This module knows no prices, persistence, or company identifiers. Use matching
periods and one currency unit. Gross outlays are positive. The default policy
treats stock awards as a cash cost under a fixed economic share count.
"""
from collections.abc import Mapping
from decimal import Decimal, Inexact, InvalidOperation, localcontext

Number = int | float | str | Decimal
ZERO = Decimal(0)


def amount(name: str, value: Number, *, signed: bool = False) -> Decimal:
    """Do not silently replace unknown, infinite or incorrectly signed fields."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError(f"{name} requires a number")
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"{name} requires a number") from None
    if not result.is_finite() or (result < 0 and not signed):
        raise ValueError(f"{name} must be finite" + ("" if signed else " and nonnegative"))
    return result


def reconcile_cash(
    *,
    ebit: Number, tax_rate: Number, depreciation: Number, capex: Number,
    delta_wc: Number, sbc: Number, interest: Number, cfo: Number, acquisitions: Number,
    net_borrowing: Number = 0, senior_distributions: Number = 0,
    nonoperating_cfo: Number = 0, tax_adjustment: Number = 0,
    other_investment: Number = 0, capitalized_development: Number = 0,
    proceeds: Number = 0, grants_received: Number = 0,
    lease_policy: str = "operating", lease_additions: Number = 0, lease_principal: Number = 0,
    share_policy: str = "fixed", cfo_source: str = "reported",
    rounding: Mapping[str, Number] | None = None,
) -> dict:
    """Reconcile normal operating income to equity cash and to the CFO bridge.

    EBIT includes equity compensation, depreciation and any operating rents.
    The depreciation input contains only eligible noncash reversals. Document
    replacement spending separately in the gross cash purchases. All optional
    amounts mean *no such activity* when omitted. Unknown facts must be passed
    as None and fail validation. Investment lines are disjoint and outside CFO.
    Acquisitions count the price of purchased growth in this period only.

    Positive delta_wc absorbs cash. Interest paid in CFO is deductible at the
    supplied rate. Nonoperating CFO is after tax. Positive tax_adjustment adds
    cash tax above the standard tax on operating profit, including adjustments
    for unusable shields. Net borrowing excludes leases. Under financing,
    lease assets enter investment and lease liabilities enter funding together.

    Rounding provides absolute half-widths per source field, e.g. 500000 for
    a cash figure rounded to USD millions. Inputs without a range are exact.
    Shared terms cancel before error propagation. A derived CFO check tests
    arithmetic only and must never be labeled an independent observation.
    """
    raw = dict(
        ebit=ebit, tax_rate=tax_rate, depreciation=depreciation, capex=capex,
        delta_wc=delta_wc, sbc=sbc, interest=interest, cfo=cfo, acquisitions=acquisitions,
        net_borrowing=net_borrowing, senior_distributions=senior_distributions,
        nonoperating_cfo=nonoperating_cfo, tax_adjustment=tax_adjustment,
        other_investment=other_investment, capitalized_development=capitalized_development,
        proceeds=proceeds, grants_received=grants_received,
        lease_additions=lease_additions, lease_principal=lease_principal,
    )
    signed = {"ebit", "delta_wc", "cfo", "net_borrowing", "nonoperating_cfo", "tax_adjustment"}
    x = {k: amount(k, v, signed=k in signed) for k, v in raw.items()}
    if x["tax_rate"] > 1:
        raise ValueError("tax_rate requires a decimal fraction between 0 and 1")
    if share_policy not in ("fixed", "issuance"):
        raise ValueError("share_policy must be fixed or issuance")
    if lease_policy not in ("operating", "financing"):
        raise ValueError("lease_policy must be operating or financing")
    if lease_policy == "operating" and (x["lease_additions"] or x["lease_principal"]):
        raise ValueError("operating rents exclude financing-lease additions and principal")
    if cfo_source not in ("reported", "forecast", "derived"):
        raise ValueError("unknown cfo_source")
    if rounding is None:
        rounding = {}
    if not isinstance(rounding, Mapping) or set(rounding) - x.keys():
        raise ValueError("rounding must give half-widths for named numeric inputs")
    r = {k: amount(f"{k} rounding", v) for k, v in rounding.items()}
    inputs = dict(x, share_policy=share_policy, lease_policy=lease_policy,
                  cfo_source=cfo_source, rounding=r)

    # Intermediate rounding must not create a difference between the two routes.
    with localcontext() as ctx:
        ctx.prec = 96
        ctx.traps[Inexact] = True
        retained = 1 - x["tax_rate"]
        tax = x["ebit"] * x["tax_rate"] + x["tax_adjustment"]
        nopat = x["ebit"] - tax
        interest_net = x["interest"] * retained
        gross = (x["capex"] + x["capitalized_development"] + x["acquisitions"]
                 + x["other_investment"] + x["lease_additions"])
        investment = gross - x["grants_received"] - x["proceeds"]
        add_back = x["sbc"] if share_policy == "issuance" else ZERO
        net_investment = investment + x["delta_wc"] - x["depreciation"]
        fcff = nopat + add_back - net_investment
        financing = x["net_borrowing"] + x["lease_additions"] - x["lease_principal"]
        owner_cash = fcff - interest_net + financing - x["senior_distributions"]

        # The cash statement already includes working capital and the award
        # reversal. Do not debit working capital again or add back awards twice.
        reported_fcf = x["cfo"] - x["capex"]
        changes = {
            "remove_nonoperating": -x["nonoperating_cfo"],
            "restore_interest": interest_net,
            "expense_stock_pay": add_back - x["sbc"],
            "development": -x["capitalized_development"],
            "acquisitions": -x["acquisitions"],
            "other_investment": -x["other_investment"],
            "lease_additions": -x["lease_additions"],
            "proceeds": x["proceeds"],
            "grants": x["grants_received"],
        }
        cfo_fcff = reported_fcf + sum(changes.values())
        cfo_owner_cash = cfo_fcff - interest_net + financing - x["senior_distributions"]
        residual = fcff - cfo_fcff

        # The residual simplifies to (EBIT - interest) * (1 - rate)
        # plus signed cash conversions. Include the product of both errors.
        pre_tax_width = r.get("ebit", ZERO) + r.get("interest", ZERO)
        width = (pre_tax_width * retained
                 + (abs(x["ebit"] - x["interest"]) + pre_tax_width) * r.get("tax_rate", ZERO)
                 + sum(r.get(k, ZERO) for k in (
                     "tax_adjustment", "depreciation", "delta_wc", "sbc", "cfo", "nonoperating_cfo")))
        ready = abs(residual) <= width
        return dict(
            inputs=inputs, status="ready" if ready else "needs_review",
            reasons=[] if ready else ["Unexplained difference between operating and CFO routes"],
            cfo_source=cfo_source, share_policy=share_policy, lease_policy=lease_policy,
            cash_tax=tax, nopat=nopat, net_investment=net_investment, sbc_reversal=add_back,
            reported_fcf=reported_fcf, changes=changes, fcff=fcff, cfo_fcff=cfo_fcff,
            after_tax_interest=interest_net, net_financing=financing,
            owner_cash=owner_cash, cfo_owner_cash=cfo_owner_cash,
            residual=residual, rounding_bound=width,
        )
