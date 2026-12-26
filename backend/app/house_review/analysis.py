"""A price-blind operating pass, followed by conditional repricing and decision tests."""

import itertools
from datetime import date
from math import fsum, isclose

from app.forecast.model import _add_months
from app.reconciliation.audit import Audit, numeric
from app.reconciliation.valuation import cash_flows
from app.valuation_model.market_outlook import _eps, _ledger, _pv

from .capital import CASES, positive, require

VERSION = "house-comparison-1"
# Fixed before outcomes. These are hurdles for a shadow rule, never a live mandate.
POLICY = {
    "version": VERSION,
    "entry_margin": 0.15,
    "annual_hurdle": 0.10,
    "max_estimated_weight": 0.10,
    "one_way_cost": 0.001,
    "horizons": [12, 36],
    "checkpoint": 3,
    "price_rule": "log premium fades by maturity",
    "candidate": "base business only",
    "decision": "long or cash",
    "first_only": True,
    "matching": "first eligible per ticker and horizon, never replace missing outcomes",
    "grades": "absolute price error / realized close, realized in case range",
    "investment": "next SPY close to first close at or after due, within seven days, adjusted closes",
    "old_entry": ["BUY", "STRONG BUY"],
    "old_continue": ["BUY", "STRONG BUY", "HOLD"],
    "cash_rate": 0.0,
    "max_delay": 7,
    "basis_tolerance": 0.005,
}


def operating(statements, projected):
    """No quote, author opinions, targets, or portfolio data accepted by this step."""
    require(len(statements) >= 4, "Four filed quarters are needed.")
    dates = [date.fromisoformat(s["end"]) for s in statements]
    require(
        all(70 <= (a - b).days <= 115 for a, b in itertools.pairwise(dates))
        and all(positive(x["revenue"]) and numeric(x["net_income"]) for x in statements),
        "Reconcile reporting periods, revenue and income.",
    )
    recent = statements[:4]
    sales = sum(s["revenue"] for s in recent)
    margin = sum(s["net_income"] for s in recent) / sales
    out = {"end": statements[0]["end"], "sales": sales, "margin": margin, "drivers": []}
    prior = recent[-1]
    fields = {"revenue": prior["revenue"], "eps": prior["eps"]}
    if numeric(prior["operating_income"]):
        fields["operating_margin"] = prior["operating_income"] / prior["revenue"]
    # A deterministic filing-only counterpart. It never sees quotes, published
    # verdicts, sentiment or estimates from a different model.
    out["seasonal"] = {k: v for k, v in fields.items() if numeric(v)}
    if projected:
        # Record actual falsification thresholds instead of generating prose
        # about the analyst's confidence. Require one common next fiscal period.
        first = [projected[n]["quarters"][0] for n in CASES]
        next_day = date.fromisoformat(first[1]["end_approx"])
        require(
            all(
                r["end_approx"] == str(next_day)
                and positive(r["revenue"])
                and numeric(r["operating_income"])
                and numeric(r["eps"])
                for r in first
            )
            and 70 <= (next_day - dates[0]).days <= 115,
            "Forecast does not follow the last filed quarter.",
        )
        fields = {
            "revenue": [r["revenue"] for r in first],
            "operating_margin": [r["operating_income"] / r["revenue"] for r in first],
            "eps": [r["eps"] for r in first],
        }
        out.update(
            next_end=str(next_day),
            origin="Saved projection",
            drivers=[
                {"metric": k, "low": min(v), "base": v[1], "high": max(v)} for k, v in fields.items()
            ],
        )
        return out
    # Explicit seasonal control only. It cannot substitute for a house forecast.
    fields = out["seasonal"]
    out.update(
        next_end=str(_add_months(dates[0], 3)),
        origin="Prior-year quarter",
        drivers=[{"metric": k, "base": v} for k, v in fields.items() if numeric(v)],
    )
    return out


def diagnostic(pt, body):
    """Attribute the gap to basis, cash duration and relative pricing. No averaging."""
    base = pt.scenarios["base"]
    dcf = base["dcf"]
    price = pt.price_at
    case = body["scenarios"]["base"]
    multiple = case["multiple"]
    value = case["dcf"]
    profile = (pt.method.get("assignment") or {}).get("profile")
    require(positive(value) and positive(price), "Missing positive primary evidence.")
    dc = base["w_dcf"] == 1
    require(dc or base["w_dcf"] == 0, "No single primary valuation.")
    primary = value if dc else multiple
    require(positive(primary), "No primary value.")
    forward = case.get("eps_at_horizon")
    gap = {
        "primary": primary,
        "method": pt.method.get("selected") or ("DCF" if dc else "Multiple"),
        "dcf": value,
        "multiple": multiple,
        "quote": price,
        "profile": profile,
        "test": (pt.method.get("assignment") or {}).get("driver"),
        "forward_eps": forward,
        "date": pt.method["price_date"],
    }
    require(positive(forward), "Negative earnings require separate review.")
    gap.update(flat_pe=price / forward, implied_dcf_pe=value / forward)
    if positive(multiple):
        gap.update(
            low=min(value, multiple),
            high=max(value, multiple),
            direction=(
                "above"
                if min(value, multiple) > price
                else "below"
                if max(value, multiple) < price
                else "split"
            ),
            implicit_check_pe=multiple / forward,
        )
        if positive(base.get("multiple_eps")) and positive(base.get("multiple_pe")):
            # Start with DCF on forward earnings. Change only the denominator
            # first, then the multiple. Components telescope to the price gap.
            basis = base["multiple_eps"]
            require(
                isclose(basis * base["multiple_pe"], multiple, abs_tol=0.011), "Comparison basis changed."
            )
            intermediate = value * basis / forward
            gap.update(
                basis_eps=basis, basis_effect=intermediate - value, pricing_effect=multiple - intermediate
            )
        if base.get("normalized_pe"):
            norm = base["normalized_pe"]
            gap["effective_ps"] = multiple * dcf["target_shares"] / norm["sales"]
    assumptions = base.get("valuation_inputs") or {}
    if "capex_margin" in assumptions:
        gap["after_capex"] = [
            a - b for a, b in zip(assumptions["operating_cash_margin"], assumptions["capex_margin"])
        ]
    gap["income_change"] = dcf["ni_years"][-1] / dcf["ni_years"][2] - 1
    gap["maturity"] = dcf["maturity_year"]
    gap["premium"] = price / dcf["fair_value_per_share"] - 1
    reasons = []
    if gap.get("direction") == "split":
        reasons.append("The methods reverse the direction of the valuation gap.")
    power = base.get("cycle_earnings")
    if power and "aggregate_net_margin" in power and positive(multiple):
        reasons.append(f"At a {power['aggregate_net_margin']:.1%} three-year net margin, annualized earnings "
                       f"of ${power['eps']:,.2f} per funded share use {base['multiple_pe']:.2f}×.")
    elif power and positive(multiple):
        reasons.append(
            f"Average annual sales of ${power['average_sales_per_share']:,.2f} per funded share at "
            f"{power['sustainable_net_margin']:.1%} net margin imply ${power['eps']:.2f} in cycle EPS. "
            f"The matched historical multiple is {base['multiple_pe']:.2f}×."
        )
    if gap.get("effective_ps"):
        reasons.append(
            f"Cycle normalization makes the comparison equivalent to {gap['effective_ps']:.2f}× sales."
        )
    if gap.get("after_capex"):
        a = gap["after_capex"]
        reasons.append(f"Operating cash after capex must move from {a[0]:.1%} to {a[-1]:.1%} of sales.")
    if "basis_effect" in gap:
        reasons.append(
            f"Switching the earnings basis moves DCF by ${gap['basis_effect']:+,.2f}. "
            f"Changing the multiple accounts for the other ${gap['pricing_effect']:+,.2f}."
        )
    reasons.append(
        f"Net income changes {gap['income_change']:+.0%} from year three to year {gap['maturity']}."
    )
    basket = (pt.method.get("comparable_anchor") or {}).get("constituents") or []
    if basket and all(positive(p.get("weight")) and positive(p.get("pe")) for p in basket):
        top = max(basket, key=lambda r: r["weight"] / r["pe"])
        part = (top["weight"] / top["pe"]) / fsum(r["weight"] / r["pe"] for r in basket)
        gap["peer_share"] = part
        reasons.append(f"{top['ticker']} contributes {part:.0%} of comparable earnings yield.")
    gap["explanation"] = reasons
    return gap


def path(case, start, close):
    dcf = case["dcf"]
    qs = case["funded_quarters"]
    require(
        len(qs) == 12
        and positive(dcf["fair_value_per_share"])
        and dcf["repurchase_reference_price"] == close,
        "Unmatched cash and share path.",
    )
    rows = []
    for i, row in enumerate(dcf["cash_flows"]):
        if i < 12:
            require(
                qs[i]["end_approx"] == row["end"]
                and qs[i]["shares"] == row["shares"]
                and row["phase"] == "explicit",
                "Unmatched quarter.",
            )
            eps = qs[i]["eps"]
        else:
            income = dcf["ni_years"][i - 9]
            require(
                row["phase"] == "cash_settled_tail"
                and isclose(row["shares"], qs[-1]["shares"])
                and isclose(income * row["cash_conversion"], row["value"], abs_tol=0.01),
                "Tail earnings mismatch.",
            )
            eps = income / row["shares"]
        cash = row["per_share"]
        if -1e-12 < cash < 0 and -0.01 < row["value"] <= 0:
            cash = 0.0
        rows.append({"start": row["start"], "end": row["end"], "cash": cash, "eps": eps})
    # A period can end before its earnings release. Retain it for
    # reconciliation, excluding elapsed days in both PV and earnings.
    ledger = _ledger(rows, date.fromisoformat(rows[0]["start"]))
    require(
        ledger[0][0] <= start < ledger[1][1] and ledger[-1][1] >= _add_months(start, 48),
        "The forecast needs a newer business quarter.",
    )
    k, g = dcf["discount_rate"], dcf["terminal_growth"]
    end = ledger[-1][1]
    fair = _pv(ledger, start, k, g)[0]
    require(
        isclose(fair, dcf["fair_value_per_share"], abs_tol=0.00501) and 0 <= g < k < 1,
        "DCF failed replay.",
    )
    return {"rows": ledger, "rate": k, "growth": g, "fair": fair, "end": end}


def reprice(pt):
    """Test an explicit convergence hypothesis. Duration is determined by the filed model."""
    start, close = pt.as_of, pt.price_at
    audit = Audit()
    cash_flows(audit, pt.scenarios, start, _add_months(start, 12))
    require(
        not any(x["level"] == "block" for x in audit.findings) and audit.measures["dcf_paths"] >= 3,
        "The cash and share projections do not reconcile.",
    )
    legs = {n: path(pt.scenarios[n], start, close) for n in CASES}
    base = legs["base"]
    premium = close / base["fair"]
    eps0 = _eps(base["rows"], start)
    modeled = []
    for month in POLICY["horizons"]:
        when = _add_months(start, month)
        remaining = (base["end"] - when).days / (base["end"] - start).days
        require(0 < remaining < 1, "Forecast falls outside cash projection.")
        prices = {}
        for name, leg in legs.items():
            dcf = _pv(leg["rows"], when, leg["rate"], leg["growth"])[0]
            prices[name] = round(dcf * premium**remaining, 2)
        eps = _eps(base["rows"], when)
        require(all(positive(v) for v in prices.values()), "Invalid repricing result.")
        value = _pv(base["rows"], when, base["rate"], base["growth"])[0]
        # This is capacity for distributions in the funded ledger. Do not
        # include buybacks again, or promise these as declared dividends.
        capacity = fsum(
            cash * (min(b, when) - max(a, start)).days / (b - a).days
            for a, b, cash, _ in base["rows"]
            if b > start and a < when
        )
        modeled.append(
            {
                "full_convergence": round(value, 2),
                "premium_unchanged": round(value * premium, 2),
                "cash_capacity": capacity,
                "return_with_capacity": (prices["base"] + capacity) / close - 1,
                "quote_pe": close / eps,
                "base_pe": prices["base"] / eps,
                "months": month,
                "due": str(when),
                "prices": prices,
                "flat": close,
                "constant_pe": round(close * eps / eps0, 2),
                "forward_eps": eps,
                "remaining": remaining,
                "explicit_through": str(base["rows"][11][1]),
            }
        )
    return modeled


def decision(gap, windows, *, original, reviewed, disputed, held, weight=None):
    """A shadow research policy. Action and technical entry are separate."""
    owner = "Review thesis" if held else "Watch"
    detail = []
    one, three = windows
    spot = gap["quote"]
    impaired = (
        three["prices"]["base"] < spot and gap["income_change"] < 0 and gap.get("direction") == "below"
    )
    hurdle = (1 + POLICY["annual_hurdle"]) ** 3
    cheap = gap["primary"] >= spot * (1 + POLICY["entry_margin"])
    attractive = cheap and three["prices"]["base"] >= spot * hurdle
    if held and weight is None:
        detail.append("Portfolio exposure is unknown. Do not size an addition.")
    if held and weight is not None and weight > POLICY["max_estimated_weight"]:
        detail.append(
            "Estimated concentration exceeds the research limit. Check the actual weight before adding."
        )
    if not reviewed:
        detail.append("Unresolved financial, forecast or analyst check. Keep this case diagnostic.")
    elif disputed:
        detail.append(
            "Keep the primary value as a reference. Resolve the competing assumption before entry."
        )
    if reviewed:
        if held:
            owner = (
                "Review impairment"
                if impaired
                else "Monitor holding"
                if not attractive
                else "Ownership case supported"
            )
        else:
            owner = "Investigate" if attractive else "Watch"
    if impaired and held:
        detail.append(
            "Compare the impairment risk with alternatives, switching costs and tax before any reduction."
        )
    if not attractive:
        detail.append("The primary value or three-year scenario misses the research hurdle.")
    if one["prices"]["base"] <= spot:
        detail.append("The one-year repricing test offers no price upside.")
    eligible = reviewed and not disputed and not detail
    return {
        "owner": owner,
        "entry": "Test entry" if eligible else "Deferred" if disputed or not reviewed else "Wait",
        "prior": original,
        "reasons": detail,
        "held": held,
        "invest": eligible,
        "holder_invest": bool(held and reviewed and not disputed and not impaired) if held else None,
        "cagr": (three["prices"]["base"] / spot) ** (1 / 3) - 1,
    }
