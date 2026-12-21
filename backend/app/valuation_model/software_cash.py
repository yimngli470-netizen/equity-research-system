"""Dated issuer disclosures and constraints shared by the forecast, judge and calculator."""
from datetime import date
from math import isclose

PERIOD = "2026-09-30"
FILED = "2026-10-28"
EXPIRES = date(2027, 2, 15)
NOW_RELEASE = "https://www.sec.gov/Archives/edgar/data/1373715/000137371526000092/erq3fy26.htm"
MSFT_CALL = "https://www.microsoft.com/en-us/Investor/events/fy-2027/earnings-fy-2027-q1"
MSFT_FILING = "https://www.sec.gov/Archives/edgar/data/789019/000119312526436133/msft-20260930.htm"


def current(period, at):
    return str(period) == PERIOD and date.fromisoformat(FILED) <= at <= EXPIRES


def guidance(ticker, period, at):
    if not current(period, at):
        return ""
    if ticker == "NOW":
        return (f" October 28 ServiceNow guidance ({NOW_RELEASE}). Q4 subscription revenue $4.245–4.255B "
                "excludes services. Build total sales separately. Q4 GAAP operating margin 12%, adjusted 32%. "
                "FY2026 operating cash 37% of sales less 3% capex implies 34% cash after capex. The "
                "company's 36% adjusted measure adds back two points of acquisition-related costs. "
                "Base Q4 cash will bridge the unadjusted annual margins less nine-month actuals. "
                "Model collection seasonality, acquisition integration, stock compensation and dilution.")
    if ticker == "MSFT":
        return (f" Microsoft October 28 call ({MSFT_CALL}). Q2 FY27 revenue $96–97.1B, COGS $32.7–32.9B, "
                "operating expense $18.5–18.6B, roughly 20% tax and other expense about $0.3B excluding "
                "OpenAI. Q2 capital spending above $50B, CY26 about $170B and accelerating in H2 FY27 "
                "include finance leases. These are not cash PP&E targets. Q1 total capex $45.2B vs "
                "cash purchases $39.367B. Model cash purchases separately. Test FY27 positive FCF outlook, "
                "cloud utilization, depreciation and customer concentration. Exclude speculative investment gains.")
    return ""


def prepare(ticker, budget, latest, day, at):
    history = budget["history"]
    if (not current(latest.period_end_date, at) or str(latest.filed_date) != FILED
            or latest.filed_date > day or latest.source != "edgar"
            or len(history) < 8 or history[0]["end"] != PERIOD):
        raise ValueError(f"Refresh {ticker} cash-flow history, dated guidance and liquidity inputs.")
    if ticker == "NOW":
        ytd = {k: sum(q[k] for q in history[:3]) for k in ("revenue","operating_cash_margin","capex_margin")}
        if (budget["next_quarter"] != 4 or budget["guidance"] or
                ytd != dict(revenue=11863e6, operating_cash_margin=3096e6, capex_margin=346e6)):
            raise ValueError("ServiceNow's fiscal calendar, cash guidance or YTD cash basis changed.")
        budget["now_base"] = dict(source=NOW_RELEASE, date=FILED, sales=ytd["revenue"],
                                   operating_cash_margin=.37, capex_margin=.03)
        budget["basis"] += " ServiceNow base Q4 reconciles 37% operating cash and 3% capex against nine months filed."
    elif ticker == "MSFT" and (latest.cash_and_equivalents != liquidity()["cash"]
                                or budget["next_quarter"] != 2):
        raise ValueError("Microsoft's liquidity or fiscal calendar changed.")


def bridge(path, key, budget):
    """Allocate the base annual guide to Q4 and preserve the four-quarter cash plan."""
    guide = budget["now_base"]
    if (guide != dict(source=NOW_RELEASE, date=FILED, sales=11863e6, operating_cash_margin=.37, capex_margin=.03)
            or path[0]["end_approx"][:7] != "2026-12"):
        raise ValueError("ServiceNow guidance does not match the projected quarter.")
    first = path[0]
    remaining = (guide["sales"]+first["revenue"])*guide[key] - sum(r[key] for r in budget["history"][:3])
    total = sum(q["revenue"]*q[key] for q in path[:4])
    later = total-first["revenue"]*first[key]
    if not 0 < remaining < total or later <= 0:
        raise ValueError("Annual cash plan does not cover the remaining guided quarter.")
    first[key] = remaining/first["revenue"]
    for q in path[1:4]:
        q[key] *= (total-remaining)/later


def liquidity():
    # Microsoft 10-Q, notes on investments, debt, leases and dividends. Short-term
    # US government holdings only, excluding cash equivalents and long-term assets.
    cash, gov = 20281e6, 31427e6
    debt, leases, dividend = 4391e6, 5005e6, 7279e6
    return dict(policy="msft-liquidity-2026q1fy27", period=PERIOD, filed=FILED, source=MSFT_FILING,
                cash=cash, government=gov, current_debt=debt, current_leases=leases,
                declared_dividend=dividend, limit=.10*cash+.80*gov-debt-leases-dividend,
                basis="Temporary liquidity only. Retain earlier surplus before a deficit. Allow 10% of "
                      "cash and 80% of short-term US government securities less current debt, current "
                      "lease principal and the declared dividend. Restore all draws before year three.")


def verified(reserve):
    return isinstance(reserve, dict) and all(reserve.get(k) == v for k,v in liquidity().items())


def reviewed_liquidity(packet):
    from .software_market import MODELS, CASES
    try:
        model = packet["market_model"]
        reserves = packet["reserve_tests"]
        return (model["version"] == MODELS["MSFT"][0] == packet["assignment"]["price_model"]
                and model["ticker"] == "MSFT" and model["source"] == MSFT_FILING
                and model["period"] == PERIOD and model["filed"] == FILED
                and current(PERIOD, date.fromisoformat(model["quote_date"]))
                and set(reserves) == set(CASES)
                and all(verified(r) and 0 <= r["peak"] <= r["limit"]
                        and isclose(r["peak"], model["cases"][k]["reserve_peak"], abs_tol=.01)
                        for k, r in reserves.items()))
    except (KeyError, AttributeError, TypeError, ValueError, ArithmeticError):
        return False
