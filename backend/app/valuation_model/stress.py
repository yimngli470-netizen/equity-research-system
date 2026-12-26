"""Deterministic, one-factor cash and discount sensitivities for the judge's base DCF."""
from app.fiscal_periods import consecutive
from .economics import number
from .equity import equity_dcf
from .funding import funded_share_path


def conversion_history(rows, *, operating_tax=None):
    out = []
    for label, block in (("recent", rows[:4]), ("prior", rows[4:8])):
        if len(block) != 4 or any(number(r.free_cash_flow) is None or number(r.net_income) is None for r in block):
            continue
        if not consecutive(block):
            continue
        income, cash = sum(r.net_income for r in block), sum(r.free_cash_flow for r in block)
        if operating_tax is not None:
            income = sum(r.operating_income for r in block) * (1-operating_tax)
        out.append(dict(window=label, end=str(block[0].period_end_date), income=income,
                        free_cash_flow=cash, conversion=cash/income if income > 0 else None))
    return out


def stress_cash(quarters, conversion, rate, policy, at, due, shares, price, sbc, normalized,
                reserve_limit, base, history, *, sales_path=None, financing=None, prefund=False, issue_price=None):
    """Hold sales, earnings and duration fixed. Fund repurchases from the changed cash path."""
    explicit = "capex_margin" in quarters[0]
    values = []

    def trial(label, discount=rate, shift=0., historical=None, plan=financing, next_capex=None, issue=issue_price):
        test = dict(test=label, rate=discount)
        try:
            q = quarters
            ratio = conversion if historical is None else historical
            if explicit:
                q = [dict(r, capex_margin=r["capex_margin"] + shift) for r in quarters]
                if next_capex is not None:
                    # Only the Alphabet Q3 2026 path has this dated sensitivity.
                    year = q[1:5]
                    budget = sum(r["revenue"]*r["capex_margin"] for r in year)
                    if budget <= 0:
                        raise ValueError("No FY2027 capex to rescale")
                    for r in year:
                        r["capex_margin"] *= next_capex/budget
                if any(r["capex_margin"] < 0 or r["capex_margin"] > 1 for r in q):
                    raise ValueError("Invalid capital spending")
                cash = sum(r["revenue"] * (r["operating_cash_margin"] - r["capex_margin"]) for r in q[-4:])
                earnings = sum(r["net_income"] for r in q[-4:])
                if earnings <= 0:
                    raise ValueError("Final-year earnings are nonpositive")
                ratio = cash / earnings
                test["final_year_cash"] = cash
            else:
                ratio += shift
            test["conversion"] = ratio
            if not 0 < ratio <= 3 and not explicit:
                raise ValueError("Cash conversion outside the supported range")
            funded, changes = funded_share_path(q, shares, conversion=ratio, reference_price=price,
                                                stock_comp_ratio=sbc, issue_price=issue, reserve_limit=0. if issue else reserve_limit,
                                                retain_cash=bool(plan), prefund=prefund)
            result = equity_dcf(funded, ratio, discount, policy, at, due, shares, normalized_income=normalized, sales_path=sales_path,
                                financing=plan, issue_price=issue,
                                reference_price=price, stock_comp_ratio=sbc)
            target = result["price_at_horizon"]
            if number(target) is None or target <= 0:
                raise ValueError("No positive, finite target")
            test.update(target=target, vs_price=round(target / price - 1, 5),
                        end_shares=funded[-1]["shares"], constrained_quarters=len(changes))
        except (ValueError, ArithmeticError) as exc:
            test.update(target=None, blocked=str(exc)[:200])
        values.append(test)

    trial("base")
    if values[0]["target"] != base["price_at_horizon"]:
        raise ValueError("Base cash path fails independent funding replay")
    trial("cost of equity -150 bp", rate - .015)
    trial("cost of equity +150 bp", rate + .015)
    if issue_price:
        trial("Issue at half the quote", issue=price*.5)
        trial("Issue at the quote", issue=price)
    if explicit:
        trial("capex/sales -1 pp", shift=-.01)
        trial("capex/sales +1 pp", shift=.01)
        if prefund and str(quarters[0]["end_approx"])[:7] == "2026-12":
            trial("FY2027 capex $220B", next_capex=220e9)
            trial("FY2027 capex $240B", next_capex=240e9)
        if financing:
            trial("no equipment facility", plan=dict(financing, policy=dict(financing["policy"], access=0.)))
            trial("equipment interest +200 bp", plan=dict(financing, policy=dict(
                financing["policy"], interest=financing["policy"]["interest"]+.02)))
    else:
        trial("FCF/income -10 pp", shift=-.10)
        trial("FCF/income +10 pp", shift=.10)
        for h in history:
            if h["conversion"] is not None:
                trial(h["window"] + " four-quarter conversion", historical=h["conversion"])
    targets = [x["target"] for x in values if x["target"] is not None]
    return dict(basis="Base DCF only, one variable at a time. No probabilities or new targets.",
                cash_path="operating less capex" if explicit else "earnings conversion", history=history,
                tests=values, low=min(targets), high=max(targets), crosses_price=min(targets) <= price < max(targets),
                blocked=len(values) - len(targets))


def saved_cash_test(pt, method):
    """Optional display diagnostic from the dated scenario alone. Never write to the target."""
    from datetime import date
    from .economics import ValuationPolicy
    try:
        case = pt.scenarios["base"]
        dcf = case["dcf"]
        rows = case["funded_quarters"]
        if len(rows) != 12 or pt.price_at != dcf["repurchase_reference_price"]:
            return None
        requested = []
        for funded in rows:
            q = dict(funded)
            q["shares"] = q.pop("requested_shares", q["shares"])
            if "requested_eps" in q:
                q["eps"] = q.pop("requested_eps")
            for key in ("funding_carry_shares", "reserve_change", "reserve_drawn", "set_aside", "earmarked", "issue_price", "issue_shares", "new_capital"):
                q.pop(key, None)
            requested.append(q)
        opening = rows[0]["shares"] - dcf["cash_flows"][0]["net_share_change"]
        path = dcf.get("sales_path")
        normalized = None if path else case.get("cycle_income", method.get("normalized_net_income"))
        stress = stress_cash(requested, dcf["fcf_conversion"], dcf["discount_rate"],
            ValuationPolicy(**case["policy"]), pt.as_of, date.fromisoformat(method["target_date"]),
            opening, pt.price_at, dcf["stock_comp_ratio"], normalized,
            (case.get("operating_reserve") or {}).get("limit",0.), dcf, [], sales_path=path,
            issue_price=rows[0].get("issue_price"), financing=(dcf.get("financing") or {}).get("inputs"), prefund="set_aside" in rows[0])
        if abs(stress["tests"][0]["end_shares"] - rows[-1]["shares"]) > .0001:
            return None
        return dict(stress, retrospective=True)
    except (AttributeError, TypeError, KeyError, ValueError, IndexError, ArithmeticError):
        return None
