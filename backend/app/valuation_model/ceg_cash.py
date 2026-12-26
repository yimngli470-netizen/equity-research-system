"""Conditional liquidity bridge for Constellation's first post-sale quarter.

Use the lower headroom when the CDHI payoff is additional to current maturities.
Neither divestiture proceeds nor credit capacity enter forecast cash flows.
"""
from datetime import date
from math import isclose

from .economics import number
from . import issuer_claims

POLICY = "ceg-disposals-2026q3"
FILED = "2026-11-09"
PERIOD = "2026-09-30"
SOURCE = "https://www.sec.gov/Archives/edgar/data/1868275/000186827526000119/ceg-20260930.htm"
CLOSED = "2026-11-25"
RELEASE = ("https://www.constellationenergy.com/news/2026/11/"
           "constellation-completes-divestiture-of-legacy-calpine-pjm-generation-assets-to-ls-power.html")


def liquidity():
    # 10-Q cover and notes 2, 13 and 18, MD&A pp.73–75. Separate operating
    # commitments, including benefit payments, stay in CFO and capex budgets.
    # Do not infer unused dollars from total credit facilities or sale prices.
    cash, restricted = 603e6, 406e6
    brazos, pjm = 860e6, 5e9
    principal, current, cdhi = 3989e6, 359e6, 269e6
    risec, dividend = 715e6, .4265 * 351_608_504  # Oct 31 cover count, approximate Nov 16 record count
    sales = brazos + pjm
    uses = principal + current + cdhi + risec + dividend
    headroom = cash + .85 * sales - uses
    return dict(policy=POLICY, ticker="CEG", source=SOURCE, filed=FILED, period=PERIOD,
                closing_source=RELEASE, pjm_closed=CLOSED, cash=cash, excluded_restricted=restricted,
                brazos_gross=brazos, pjm_gross=pjm, short_borrowings=principal, current_maturities=current,
                cdhi_repaid=cdhi, risec_reserved=risec, december_dividend_estimate=dividend,
                stressed_uses=uses, after_10pct_haircut=cash + .90 * sales - uses,
                after_15pct_haircut=headroom, if_cdhi_in_current=headroom + cdhi,
                after_20pct_haircut=cash + .80 * sales - uses, limit=min(.10 * cash, headroom),
                basis="USD. Exclude restricted cash. October Brazos and November PJM sales closed. "
                      "Net proceeds are unknown. Test 10%, 15% and 20% deductions from gross prices for "
                      "taxes, adjustments and other uses. Require 15% stress coverage and cap the operating "
                      "draw at 10% of filed cash. Reserve short debt, current maturities, signed RISEC price "
                      "and the December dividend. CDHI is long-term debt. Test both possible overlaps with "
                      "current maturities and use lower headroom. Assume operating and capital budgets cover "
                      "Calpine commitments, pensions and ordinary collateral changes. Exclude a downgrade "
                      "collateral call and discretionary buybacks beyond modeled cash. No revolver, new debt "
                      "or sale proceeds credited to value. Restore the draw from next quarter's cash first.")


def _receipt(first, second, at, peak):
    facts = liquidity()
    if (first["end"] != "2026-12-30" or second["end"] != "2027-03-30"
            or any((number(q[k]) or 0) <= 0 for q in (first, second) for k in ("operating", "capex"))
            or number(peak) is None or not 0 < peak <= facts["limit"]
            or not isclose(first["capex"] - first["operating"], peak, abs_tol=.01)
            or second["operating"] - second["capex"] < peak):
        raise ValueError("CEG needs a covered December shortfall restored by March before repurchases.")
    return dict(**facts, at=str(at), peak=peak, restoration_quarter=second,
                min_realization=(facts["stressed_uses"] + peak - facts["cash"]) /
                                (facts["brazos_gross"] + facts["pjm_gross"]),
                remaining_at_15pct=facts["after_15pct_haircut"] - peak,
                gap_at_20pct=max(0., peak - facts["after_20pct_haircut"]))


def _quarter(q):
    return dict(end=q["end_approx"], operating=q["revenue"] * q["operating_cash_margin"],
                capex=q["revenue"] * q["capex_margin"])


def restoration(quarters, at):
    return dict(at=at, **_quarter(quarters[1]), repaid=-quarters[1]["reserve_change"],
                outstanding=quarters[1]["reserve_drawn"])


def certify(reserve, quarters, latest, day, at, evidence):
    """Narrowly qualify the existing draw, without increasing its limit or changing funded shares."""
    if (latest.ticker != "CEG" or latest.source != "edgar" or latest.source_url not in (SOURCE, issuer_claims.FACTS)
            or str(latest.period_end_date) != PERIOD or str(latest.filed_date) != FILED
            or latest.cash_and_equivalents != liquidity()["cash"] or not _current(evidence, day, at)
            or len(quarters) != 12):
        return None
    try:
        result = _receipt(_quarter(quarters[0]), _quarter(quarters[1]), at, reserve["peak"])
        if (any(result[k] != reserve[k] for k in ("period", "filed", "cash", "limit"))
                or quarters[0]["reserve_drawn"] != result["peak"]
                or quarters[0]["reserve_change"] != result["peak"]
                or quarters[1]["reserve_change"] != -result["peak"]
                or any(q.get("reserve_drawn", 0) for q in quarters[1:])):
            return None
    except (ValueError, KeyError, TypeError, ArithmeticError):
        return None
    reserve.update(result)
    return (f"Conditional CEG cash bridge. Restore ${result['peak']/1e6:.1f}M in March. "
            f"Needs {result['min_realization']:.1%} of gross proceeds from two closed sales. "
            f"A 15% haircut leaves ${result['remaining_at_15pct']/1e6:.1f}M. "
            f"A 20% haircut leaves a ${result['gap_at_20pct']/1e6:.1f}M shortfall. "
            "Net proceeds and future collateral needs remain uncertain.")


def _current(evidence, day, at):
    return (date.fromisoformat(CLOSED) <= day <= at <= date(2027, 2, 15) and (at-day).days <= 7
            and isinstance(evidence, dict) and evidence.get("policy") == issuer_claims.POLICY
            and evidence.get("sha256") == issuer_claims.DIGEST and evidence.get("source") == SOURCE
            and evidence.get("end") == PERIOD and evidence.get("captured") == "2026-12-26"
            and date.fromisoformat(evidence["captured"]) <= at)


def reviewed_liquidity(packet):
    """Only admit the exact, dated sale bridge and the two matching quarterly cash budgets."""
    try:
        tests = packet["reserve_tests"]
        if (not tests or packet.get("financing") or not packet["explicit_reinvestment"]
                or packet["assignment"]["profile"] != "reinvestment"
                or set(packet["cases"]) != {"base", "bear", "bull"}):
            return False
        firsts = packet["cash_plan"]["first_quarters"]
        needs = {name for name in packet["cases"] if firsts[name]["operating"] < firsts[name]["capex"]}
        if set(tests) != needs:
            return False
        for name, receipt in tests.items():
            at, day = date.fromisoformat(receipt["at"]), date.fromisoformat(packet["price_date"])
            expected = dict(at=str(at), **receipt["restoration_quarter"], repaid=receipt["peak"], outstanding=0.)
            if (not _current(packet["compensation_evidence"], day, at)
                    or expected != packet["cases"][name]["reserve_restoration"]
                    or _receipt(firsts[name], receipt["restoration_quarter"], at, receipt["peak"]) != receipt):
                return False
        return True
    except (KeyError, TypeError, AttributeError, ValueError, ArithmeticError):
        return False
