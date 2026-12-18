"""Research-only price scenarios. Never feed a price sensitivity into a house decision.

Solve one discount rate against the dated close using the funded base business.
At each future date keep that rate, close half the gap in rates or use the house
rate. Use the same rates for all operating cases. There are no transition odds.
"""
from __future__ import annotations

from datetime import date
import logging
from math import fsum, isclose, nextafter

from app.forecast.model import _add_months
from app.reconciliation.audit import Audit, CASES, numeric

from .price_sensitivity import pricing_test

VERSION = "market-pricing-v1"
PATHS = ("unchanged", "halfway", "house")
logger = logging.getLogger(__name__)


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _inputs(pt):
    """Keep a compact per-share ledger, independent of mutable daily price_target rows."""
    from app.reconciliation.valuation import cash_flows

    _require(pricing_test(pt), "Needs reviewed GAAP DCF cases with funded earnings.")
    _require(not pt.method.get("disagreement"), "The two valuation methods remain under review.")
    day, method = pt.as_of, pt.method
    audit = Audit()
    cash_flows(audit, pt.scenarios, day, _add_months(day, 12))
    _require(audit.measures["dcf_paths"] >= 3 and not any(f["level"] == "block" for f in audit.findings),
             "Cash flows or funded earnings did not reconcile.")
    evidence = method["reconciliation"]["measures"]
    packet = method["scenario_packet"]
    forecast = packet["forecast_id"]
    _require(forecast and evidence["forecast_id"] == forecast and evidence["weighted_target"] == pt.price_target
             and packet["price"] == pt.price_at and packet["price_date"] == method["price_date"]
             and packet["target_date"] == method["target_date"],
             "The forecast and the reviewed valuation differ.")
    base = pt.scenarios["base"]["dcf"]
    cases = {}
    for name in CASES:
        case = pt.scenarios[name]
        dcf, quarters = case["dcf"], case["funded_quarters"]
        reviewed = packet["cases"][name]
        _require(reviewed["dcf_weight"] == 1 and reviewed["target"] == reviewed["dcf_target"] == case["blended"]
                 and reviewed["forward_gaap_eps"] == round(case["eps_at_horizon"], 4),
                 "The reviewed case no longer matches the underlying valuation.")
        annual = dcf["ni_years"]
        rows = dcf["cash_flows"]
        _require(len(quarters) == 12 and len(rows) == 9 + len(annual)
                 and dcf["discount_rate"] == base["discount_rate"]
                 and dcf["repurchase_reference_price"] == pt.price_at,
                 "All cases need the same cash, rate and share basis.")
        flows = []
        for i, row in enumerate(rows):
            if i < 12:
                q = quarters[i]
                _require(row["phase"] == "explicit" and q["end_approx"] == row["end"]
                         and q["shares"] == row["shares"] and numeric(q["eps"]),
                         "Funded quarter does not match its cash date.")
                eps = q["eps"]
            else:
                # In the cash-settled tail the diluted share count freezes. Use
                # the matching year's net income, never its smaller distribution.
                income = annual[i-9]
                _require(row["phase"] == "cash_settled_tail"
                         and row["shares"] == quarters[-1]["shares"] == dcf["terminal_shares"]
                         and numeric(income) and income > 0 and numeric(row["cash_conversion"])
                         and isclose(income * row["cash_conversion"], row["value"], abs_tol=.01),
                         "Cannot reconcile post-forecast income to distributions.")
                eps = income / row["shares"]
            # Repurchases can exactly exhaust FCF. Match only sub-cent
            # floating-point residue across the whole company to zero.
            cash = row["per_share"]
            if -1e-12 < cash < 0 and -.01 < row["value"] <= 0:
                cash = 0.
            flows.append(dict(start=row["start"], end=row["end"], cash=cash, eps=eps))
        cases[name] = dict(flows=flows, weight=pt.probabilities[name], growth=dcf["terminal_growth"],
                           fair=dcf["fair_value_per_share"],
                           dcf_12m=dcf["price_at_horizon"], eps_12m=case["eps_at_horizon"])
    return dict(version=VERSION, ticker=pt.ticker, as_of=str(day), price_date=method["price_date"],
                forecast_id=forecast, close=pt.price_at, house_target=pt.price_target,
                house_rate=base["discount_rate"], cases=cases)


def _ledger(rows, start):
    ledger = []
    for i, row in enumerate(rows):
        a, b = date.fromisoformat(row["start"]), date.fromisoformat(row["end"])
        cash, eps = row["cash"], row["eps"]
        _require((a == ledger[-1][1] if i else a <= start < b)
                 and (75 <= (b-a).days <= 100 if i < 12 else b == _add_months(a, 12))
                 and numeric(cash) and cash >= 0 and numeric(eps),
                 "Incomplete dates, negative distribution or invalid earnings.")
        ledger.append((a, b, cash, eps))
    _require(len(ledger) >= 14 and ledger[-1][1] >= _add_months(start, 48) and ledger[-1][2] > 0,
             "The valuation does not cover at least four full years.")
    return ledger


def _eps(ledger, at):
    end = _add_months(at, 12)
    _require(ledger[0][0] <= at < end <= ledger[-1][1], "Incomplete EPS window.")
    total = fsum(eps * (min(b, end) - max(a, at)).days / (b-a).days
                 for a, b, _, eps in ledger if a < end and b > at)
    _require(numeric(total) and total > 0, "Forward EPS must be positive for a P/E comparison.")
    return total


def _pv(ledger, at, rate, growth):
    """The house convention removes elapsed cash pro rata and discounts to payment dates."""
    _require(rate > growth, "Rate must exceed perpetual growth.")
    final = ledger[-1]
    terminal = final[2] * (1+growth) / (rate-growth) / (1+rate)**((final[1]-at).days/365.25)
    explicit = fsum(cash * (b-max(a, at)).days / (b-a).days / (1+rate)**((b-at).days/365.25)
                    for a, b, cash, _ in ledger if b > at)
    return explicit + terminal, terminal


def _implied(ledger, at, close, growth):
    """Monotone on the admissible interval for nonnegative distributions."""
    lo, hi = nextafter(growth, 1.), 1.
    _require(_pv(ledger, at, hi, growth)[0] <= close <= _pv(ledger, at, lo, growth)[0],
             "No supported implied rate up to 100%.")
    for _ in range(70):
        mid = (lo+hi) / 2
        if _pv(ledger, at, mid, growth)[0] > close:
            lo = mid
        else:
            hi = mid
    rate = (lo+hi) / 2
    _require(isclose(_pv(ledger, at, rate, growth)[0], close, abs_tol=.00001),
             "Implied rate cannot reproduce the quote.")
    return rate


def calculate(source):
    """Replay a frozen calculation with no price history, web calls or AI."""
    start = date.fromisoformat(source["as_of"])
    ref = date.fromisoformat(source["price_date"])
    cases = source["cases"]
    close, k, g = source["close"], source["house_rate"], cases["base"]["growth"]
    _require(source["version"] == VERSION and 0 <= (start-ref).days <= 7
             and numeric(close) and close > 0 and numeric(k) and numeric(g) and 0 <= g < k <= 1
             and set(cases) == set(CASES), "Invalid version, quote, rate or cases.")
    _require(all(numeric(c["weight"]) and 0 <= c["weight"] <= 1 for c in cases.values())
             and isclose(fsum(c["weight"] for c in cases.values()), 1, abs_tol=1e-8),
             "The business weights cannot be reconciled.")
    ledgers = {name: _ledger(cases[name]["flows"], start) for name in CASES}
    base = ledgers["base"]
    due = _add_months(start, 12)
    for name, leg in ledgers.items():
        c = cases[name]
        _require(numeric(c["growth"]) and 0 <= c["growth"] < k, "Invalid case growth.")
        _require([f[:2] for f in leg[:12]] == [f[:2] for f in base[:12]]
                 and isclose(_pv(leg, start, k, c["growth"])[0], c["fair"], abs_tol=.00501)
                 and isclose(_pv(leg, due, k, c["growth"])[0], c["dcf_12m"], abs_tol=.00501)
                 and isclose(_eps(leg, due), c["eps_12m"], abs_tol=1e-7),
                 "Saved DCF, EPS or cash dates failed replay.")
    implied = _implied(base, start, close, g)
    rates = dict(unchanged=implied, halfway=(implied+k)/2, house=k)
    current_eps = _eps(base, start)
    horizons = []
    for months in (12, 36):
        day = _add_months(start, months)
        rows = {}
        for name, leg in ledgers.items():
            eps = _eps(leg, day)
            raw = {key: _pv(leg, day, rate, cases[name]["growth"])[0] for key, rate in rates.items()}
            _require(all(numeric(v) and v >= .005 for v in raw.values()), "Unusable future value.")
            rows[name] = dict(eps=round(eps, 6), weight=cases[name]["weight"],
                              prices={p: round(v, 2) for p, v in raw.items()},
                              forward_pe={p: round(v/eps, 4) for p, v in raw.items()})
        # Condition on each pricing regime separately. Never make up weights
        # across changes in market pricing. Preserve the issued DCF to the cent.
        # The existing valuation weights cent-rounded scenario prices.
        weighted = {p: round(fsum(c["weight"] * c["prices"][p] for c in rows.values()), 2) for p in PATHS}
        if months == 12:
            original = source["house_target"]
            _require(numeric(original) and weighted["house"] == original,
                     "The reviewed 12-month value could not be reproduced.")
        base_eps = _eps(base, day)
        horizons.append(dict(months=months, date=str(day), cases=rows, weighted=weighted,
                             break_even_rate=_implied(base, day, close, g),
                             flat_price_pe=close/base_eps, constant_pe_price=round(close*base_eps/current_eps, 2),
                             earnings_through=str(_add_months(day, 12))))
    return dict(version=VERSION, role="research_only", ticker=source["ticker"], as_of=str(start),
                forecast_id=source["forecast_id"], reference=close, price_date=str(ref),
                current_eps=current_eps, current_pe=close/current_eps, rates=rates, growth=g,
                explicit_end=str(base[11][1]), terminal_fraction=_pv(base, start, implied, g)[1]/close,
                horizons=horizons)


def market_outlook(pt):
    """Return the display and replay data separately. A failed test cannot block publication."""
    try:
        source = _inputs(pt)
        return calculate(source), source
    except (ValueError, AttributeError, TypeError, KeyError, ArithmeticError, IndexError) as exc:
        logger.info("Market pricing omitted for %s (%s)", getattr(pt, "ticker", None), exc)
        return None, None


def for_publication(pt, run, body, target):
    """Attach only the just-valued, matching cases. No lookup of another day's model."""
    reason = "A matching reviewed, funded GAAP DCF is required."
    skipped = dict(version=VERSION, status="withheld", reason=reason)
    if pt is None or not target:
        return None, skipped
    try:
        from .target import scenario_summary
        checks = body["reconciliation"]
        if any(f["level"] in ("block", "existing") for f in checks["findings"]):
            return None, dict(skipped, reason="The published decision still has an unresolved check.")
        if (run.ticker != pt.ticker or run.as_of != pt.as_of
                or body["valuation_day"] != str(pt.as_of) or body["status"] != "ready"
                or body["price_at"] != pt.price_at or body["price_date"] != pt.method["price_date"]
                or body["probabilities"] != pt.probabilities or body.get("method_disagreement")
                or body["targets"] != [dict(date=pt.method["target_date"], usd=pt.price_target)]
                or checks["measures"].get("weighted_target") != pt.price_target
                or target["method"]["scenario_packet"] != pt.method["scenario_packet"]
                or body["scenarios"] != scenario_summary(pt.scenarios)):
            return None, skipped
        report, inputs = market_outlook(pt)
        if not report or report["forecast_id"] != body["forecast_id"]:
            return None, skipped
        return report, dict(version=VERSION, status="recorded", inputs=inputs)
    except (ValueError, AttributeError, TypeError, KeyError, ArithmeticError, IndexError):
        return None, skipped
