"""Alphabet Q3 2026 only. Explicit issuer outlook and a stressed liquidity limit."""
from datetime import date
from math import isclose

PERIOD = "2026-09-30"
FILED = "2026-10-29"
SOURCE = "https://www.sec.gov/Archives/edgar/data/1652044/000165204426000084/goog-20260930.htm"
CALL = "https://abc.xyz/investor/events/event-details/2026/2026-Q3-Earnings-Call-2026-Ujou16CTw9/default.aspx"
POLICY = "googl-liquidity-2026q3"


def guidance():
    return dict(source=CALL, date="2026-10-28", year=2026, low=195e9, high=205e9,
                annual=200e9, ytd=131953e6, remaining=68047e6, quarters=1,
                quote="our full‑year 2026 CapEx guidance range of $195‑$205 billion remain unchanged.")


def liquidity():
    # Balance sheet and notes 3, 5, 10 and MD&A. Never count government bonds
    # classified as cash equivalents twice. No equity marks or new debt proceeds.
    cash, government, current = 56334e6, 68629e6, 1016e6
    equity_commitments = 21900e6
    distributions = 4*.22*12294e6 + .0625*19250e6
    limit = .10*cash + .80*government - current - equity_commitments - distributions
    return dict(policy=POLICY, period=PERIOD, filed=FILED, source=SOURCE, cash=cash,
                government=government, current_debt=current, equity_commitments=equity_commitments,
                dividend_allowance=distributions, limit=limit, purchases_due=213400e6,
                basis="USD. Use 10% of cash plus 80% of marketable government bonds. Set aside current debt, "
                      "all equity funding commitments and a year of dividends at current rates. "
                      "Purchases due within a year overlap operating costs and capex. Check coverage against "
                      "the spending budget. No incremental financing assumed. This is a liquidity scenario.")


CALENDAR = "fy27-rolling-reconciled-v2"
ISSUE_FRACTION = .70  # Net proceeds vs report close, an explicit stress rather than a commitment.


def conditional_price(rows, price, reserve):
    """Avoid treating persistent external funding as a temporary reserve draw."""
    from itertools import accumulate
    flows = [r["revenue"]*(r["operating_cash_margin"]-r["capex_margin"]) for r in rows]
    cumulative = list(accumulate(flows))
    buffer = purchase_buffer(sum(r["revenue"]*r["capex_margin"] for r in rows[:4])/1e6)
    # In the last forecast year the starting reserve must already have been restored.
    if (min(cumulative) < -(reserve["limit"] - buffer) or min(cumulative[7:]) < 0):
        return ISSUE_FRACTION * price
    return None
EXTENDED = "googl-marketable-debt-2026q3"


def available_assets():
    """An additional stress tier, identified in note 3 separately from cash equivalents."""
    base = liquidity()
    bonds = 27054e6
    return dict(base, policy=EXTENDED, corporate_bonds=bonds, corporate_fraction=.50,
                government_only=base["limit"], limit=base["limit"] + .50*bonds,
                basis=base["basis"] + " Also test access to half the separately reported marketable "
                "corporate debt securities at September 30. Exclude mortgage and equity exposures, "
                "credit facilities and later note proceeds. Do not add maturities again. "
                "The smaller limit is the stress without these corporate bonds. "
                "Availability is uncertain. Restore liquidity before buybacks.")


def qualify(budget, latest, day, at):
    history = budget["history"]
    guide = guidance()
    if (not date.fromisoformat(FILED) <= day <= at <= date(2027, 2, 15)
            or str(latest.period_end_date) != PERIOD or str(latest.filed_date) != FILED
            or latest.source != "edgar" or latest.cash_and_equivalents != liquidity()["cash"]
            or len(history) < 4 or history[0]["end"] != PERIOD
            or not isclose(sum(r["capex_margin"] for r in history[:3]), guide["ytd"], abs_tol=.01)):
        raise ValueError("Refresh Alphabet’s dated spending guidance, cash and commitments for this filing.")
    if ("capex_margin" in budget["guidance"] and budget["guidance"]["capex_margin"] != guide):
        raise ValueError("Reconcile the newer Alphabet capex disclosure before using the October range.")
    budget["guidance"]["capex_margin"] = guide
    budget["calendar_capex"] = CALENDAR
    budget["basis"] = (budget.get("basis", "") + " Alphabet FY2027 overrides rolling capex ratios. "
                       "Allocate one independently estimated annual amount by quarterly revenue. "
                       "Delivery dates and funding peaks can differ from this assumption.")


def verified(reserve):
    if not isinstance(reserve, dict) or reserve.get("policy") not in (POLICY, EXTENDED):
        return False
    inputs = available_assets() if reserve["policy"] == EXTENDED else liquidity()
    return set(reserve) <= set(inputs) | {"peak"} and all(reserve.get(k) == v for k, v in inputs.items())


def purchase_buffer(capex_millions):
    """Reserve the whole difference, even though some contract costs are operating expenses."""
    return max(0., liquidity()["purchases_due"] - capex_millions*1e6)


def reviewed_liquidity(packet):
    """Only this matching disclosure and funded plan may clear the generic cash hold."""
    from .alphabet_market import MODEL
    try:
        model = packet["market_model"]
        draws = packet["reserve_tests"]
        return (model["version"] == MODEL and model["source"] == SOURCE and model["period"] == PERIOD
                and packet["assignment"]["price_model"] == MODEL
                and packet["cash_plan"]["guidance"]["capex_margin"] == guidance()
                and set(draws) == {"bear", "base", "bull"}
                and all(verified(r) and 0 <= r["peak"] <= r["limit"]
                        and isclose(r["peak"], model["cases"][name]["reserve_peak"]*1e6, abs_tol=.01)
                        and isclose(purchase_buffer(model["cases"][name].get("commitment_capex", model["cases"][name]["capex"])),
                                    model["cases"][name]["purchase_buffer"]*1e6, abs_tol=.01)
                        and r["peak"] + purchase_buffer(model["cases"][name].get("commitment_capex", model["cases"][name]["capex"])) <= r["limit"]
                        for name, r in draws.items()))
    except (KeyError, TypeError, AttributeError, ArithmeticError):
        return False
