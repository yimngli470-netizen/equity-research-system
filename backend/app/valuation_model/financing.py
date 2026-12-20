"""Admit disclosed financing to an equity DCF only with a complete cash ledger."""
from datetime import date
from math import isclose, isfinite
from types import SimpleNamespace

from sqlalchemy import select

from app.forecast.model import _add_months
from app.house_review.capital import conversion, liquidity_path, payment_schedule, require
from app.house_review.loaders import load_bundle, model_bundle
from app.models.forecast import Forecast

POLICY = dict(securities=.8, access=.5, interest=.06, service=0.)


async def financing_inputs(db, f, latest, at):
    """Verify the *original* linked case. Only dated financing facts may cross vintages."""
    try:
        bundle = load_bundle(f.ticker, at, "reinvestment")
        if not bundle:
            return None
        doc, terms = bundle
        origin = await db.scalar(select(Forecast).where(
            Forecast.ticker == f.ticker, Forecast.content_sha256 == terms["forecast"],
            Forecast.as_of == date.fromisoformat(terms["project"])))
        require(origin and latest.source == "edgar" and latest.filed_date
                and latest.period_end_date <= latest.filed_date <= at
                and latest.cash_and_equivalents and isclose(terms["opening_cash"], latest.cash_and_equivalents)
                and f.content_sha256 and origin.as_of <= f.as_of <= at,
                "Financing needs matching dated statements, original forecast and opening cash.")
        model_bundle(bundle, dict(as_of=str(origin.as_of), digest=origin.content_sha256,
                                  projections=origin.projections, scenarios=origin.assumptions["scenarios"]),
                     [dict(end=str(latest.period_end_date))])
        return dict(terms=terms, period=str(doc.period), cash_budget=doc.cash_budget,
                    securities=doc.securities, net_proceeds=doc.net_proceeds,
                    proceeds_cost=doc.proceeds_cost, sources=doc.sources + terms["extra"],
                    forecast=f.content_sha256, policy=POLICY.copy())
    except (OSError, KeyError, TypeError, ArithmeticError, ValueError) as exc:
        raise ValueError(f"Cannot verify the dated financing evidence. {exc}") from exc


def funded_cash(rows, plan, *, planned_draw=None):
    """Retain all explicit cash. A draw may pay for purchases, never a buyback."""
    terms = plan["terms"]
    check = SimpleNamespace(**{**plan, "period": date.fromisoformat(plan["period"])})
    require(rows[0]["end_approx"] == terms["fiscal_first"]
            and date.fromisoformat(terms["matures"]) > date.fromisoformat(rows[-1]["end_approx"]),
            "Financing requires the reviewed first quarter and post-forecast conversion.")
    flows = [(q["revenue"]*q["operating_cash_margin"], q["revenue"]*q["capex_margin"]) for q in rows]
    return liquidity_path(check, terms, rows, flows, planned_draw=planned_draw, **plan["policy"])


def plan_draws(rows, streams, plan):
    """Compute the minimum incremental draw at the last eligible equipment purchase.

    Before the five-year repayment date, $1 of incremental borrowing preserves
    $1 less simple interest. After that date it cannot cure any deficit. Replay
    the complete capped ledger, including repayment, even when a plan looks viable.
    """
    ledger = funded_cash(rows, plan)
    terms = plan["terms"]
    eligible = [q for q in ledger["quarters"] if terms["first_draw"] <= q["day"] <= terms["last_draw"]]
    if not eligible or not plan["policy"]["access"]:
        return ledger
    final = eligible[-1]
    start = date.fromisoformat(final["day"])
    expires = _add_months(start, 60)
    rate = plan["policy"]["interest"]
    required = 0.

    def check(day, balance):
        nonlocal required
        remaining = 1 - rate*(day-start).days/365
        if start <= day < expires and balance < 0 and remaining > 0:
            required = max(required, -balance/remaining)

    for row in ledger["quarters"]:
        check(date.fromisoformat(row["day"]), row["remaining"])
    balance = ledger["ending"]
    coupons = dict(payment_schedule(terms))
    loans = {date.fromisoformat(q["draw_due"]): q["draw"] for q in ledger["quarters"] if q["draw"]}
    events = set(coupons) | set(loans)
    last = streams[11]["end"]
    for stream in streams[12:]:
        if last >= expires:
            break
        end = min(stream["end"], expires)
        for day in sorted({d for d in events if last < d <= end} | {end}):
            days = (day-last).days
            balance += stream["value"]*days/(stream["end"]-stream["start"]).days
            principal = sum(amt for d,amt in loans.items() if d >= day)
            balance -= coupons.get(day, 0.) + loans.get(day, 0.) + rate*principal*days/365
            if str(day) == terms["matures"]:
                balance -= terms["face"]
            check(day, balance)
            last = day
    if required > .01:
        ledger = funded_cash(rows, plan, planned_draw={final["day"]: final["draw"]+required})
        ledger["planned_extra"] = dict(day=final["day"], required=required,
                                       drawn=ledger["drawn"]-sum(q["draw"] for q in eligible))
    return ledger


def settle(streams, annual_incomes, plan, ledger, price, growth):
    """Pay liabilities on their dates. Accrue annual operating cash pro rata within each year.

    Only cash above opening liquidity AND remaining principal can be distributed.
    Pending obligations extend the projection at mature growth, never the growth fade.
    End on a clean year to keep extraordinary repayments out of the perpetuity.
    """
    terms, policy = plan["terms"], plan["policy"]
    pool = plan["cash_budget"] + plan["securities"]*policy["securities"]
    balance = ledger["ending"]
    loans = [(date.fromisoformat(q["draw_due"]), q["draw"]) for q in ledger["quarters"] if q["draw"]]
    maturity = date.fromisoformat(terms["matures"])
    strike = conversion(terms, price)
    coupons = dict(payment_schedule(terms))
    outstanding = ledger["outstanding"]
    payments = []
    shares = streams[11]["shares"]
    last = streams[11]["end"]
    dates = {d for d, _ in loans} | {d for d in coupons if d > last}
    require(maturity in dates and all(d > last for d, _ in loans), "Invalid debt service schedule.")
    i, max_periods = 12, len(streams)+10
    while i < len(streams):
        s = streams[i]
        begin, end, gross = s["start"], s["end"], s["value"]
        opening = balance
        for day in sorted({d for d in dates if begin < d <= end} | {end}):
            interest = sum(amount for due, amount in loans if due >= day)*policy["interest"]*(day-last).days/365
            coupon = coupons.get(day, 0.)
            principal = sum(amount for due, amount in loans if due == day)
            if day == maturity:
                principal += terms["face"]
                shares += strike["hedged_shares"]
            cash = gross*(day-last).days/(end-begin).days
            balance += cash - interest - coupon - principal
            outstanding -= principal
            require(isfinite(balance) and balance >= -.01,
                    f"Operating funding gap at {day} after debt service of "
                    f"${principal+interest+coupon:,.0f}. Missing ${-balance:,.0f}.")
            payments.append(dict(day=str(day), operating=cash, interest=interest, coupon=coupon,
                                 principal=principal, remaining=balance))
            last = day
        available = max(0., balance-pool-max(0., outstanding))
        balance -= available
        s.update(value=available, shares=shares, per_share=available/shares,
                 before_service=gross, remaining=balance)
        i += 1
        if i == len(streams) and (end <= max(dates) or abs(opening-pool) > .01
                                  or not isclose(gross, available, abs_tol=.01)):
            require(i < max_periods, "Operating cash fails to repay financing and restore liquidity.")
            annual_incomes.append(annual_incomes[-1]*(1+growth))
            streams.append(dict(start=end, end=_add_months(end, 12), value=gross*(1+growth),
                                cash_conversion=s["cash_conversion"], phase="cash_settled_tail"))
    require(abs(outstanding) <= .01 and abs(balance-pool) <= .01, "Unsettled financing balance.")
    return dict(explicit=ledger, payments=payments, conversion=strike,
                above_cap_test=conversion(terms, terms["cap"]*1.25),
                principal_paid=sum(e["principal"] for e in payments),
                interest_and_coupons=ledger["servicing"]+sum(e["coupon"]+e["interest"] for e in payments),
                opening_pool=pool, ending_pool=balance, debt_remaining=max(0., outstanding),
                inputs=plan)


def summary(finance):
    terms = finance["inputs"]["terms"]
    return dict(available=finance["opening_pool"], note=terms["face"],
                draws=finance["explicit"]["drawn"], interest_and_coupons=finance["interest_and_coupons"],
                planned_extra=finance["explicit"].get("planned_extra"),
                repaid=finance["principal_paid"], restored=finance["ending_pool"],
                conversion=finance["conversion"], above_cap_test=finance["above_cap_test"],
                cap=terms["cap"], maturity=terms["matures"])
