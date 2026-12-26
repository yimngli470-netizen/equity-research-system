"""House-only model routing. Local ticker assignments carry no portfolio or analyst opinions."""
from dataclasses import replace
import json
from pathlib import Path

from .economics import number

CONFIG = Path(__file__).resolve().parents[2] / "config" / "valuation-routes.private.json"
# In order: preferred target method, challenge (also the permitted fallback if applicable).
PROFILES = {
    "reinvestment": ("Reinvestment DCF", "Own trailing P/E"),
    "franchise": ("Growth-duration DCF", "Own trailing P/E"),
    "subscription": ("Dilution-aware DCF", "Margin-matched trailing P/S"),
    "earnings": ("Comparable forward P/E", "Equity DCF"),
    "equipment": ("Through-cycle DCF", "Mid-cycle P/E"),
    "structural": ("Multi-stage growth DCF", "Comparable forward P/E"),
    "cycle": ("Mid-cycle P/E", "Cycle DCF"),
    "bank": ("Residual income", "Common equity and excess ROE"),
    "utility": ("Regulated earnings", "Allowed ROE and rate base"),
    "reit": ("Normalized AFFO", "Property NAV"),
    "fund": ("Holdings look-through", "NAV and distributions"),
}
CYCLE = {"cycle", "equipment"}
SCALE_PROFILES = CYCLE | {"structural"}


def route_for(ticker):
    if not CONFIG.exists():
        return None
    assignments = json.loads(CONFIG.read_text())
    name = ticker.upper()
    if name not in assignments:
        return None
    row = assignments[name]
    if (not isinstance(row, dict) or row.get("profile") not in PROFILES or
            not isinstance(row.get("driver"), str) or not row["driver"].strip()):
        raise ValueError(f"Invalid house valuation assignment for {name}")
    primary, check = PROFILES[row["profile"]]
    route = dict(version=2 if row["profile"] in SCALE_PROFILES else 1, profile=row["profile"], driver=row["driver"], primary=primary, check=check)
    if name == "MU" and row["profile"] == "cycle":
        from .micron_cycle import MODEL
        route.update(cycle_model=MODEL, primary="12-quarter funded EPS × matched P/E")
    if "reporting_currency" in row:
        currency = row["reporting_currency"]
        if (not isinstance(currency, str) or not currency.isascii() or len(currency) != 3
                or not currency.isalpha() or currency.upper() != currency or currency == "USD"
                or row["profile"] in ("fund", "bank", "reit", "utility")):
            raise ValueError(f"Invalid foreign statement currency for {name}")
        route["reporting_currency"] = currency
    return route


def directions(route):
    if not route:
        return ""
    profile = route["profile"]
    base = (f"House methodology · {route['primary']}. Check against {route['check']}. "
            f"{route['driver']} Use only supplied evidence. Never select the most favorable method.")
    if route.get("reporting_currency"):
        return (base + f" Statements are reported in {route['reporting_currency']}. Verify the units of each "
                "source, exchange rate and listing share basis before comparing to a USD price. "
                "Do not assume vendor fields are USD or issue an unverified target.")
    if profile in ("bank", "fund", "reit", "utility"):
        return base + " Report missing inputs. Do not issue an industrial cash-flow valuation."
    extra = ""
    if profile == "reinvestment" or route.get("explicit_cash"):
        extra = (" Include operating_cash_margin and capex_margin as two arrays of THREE annual fractions "
                 "of sales (forecast quarters 1–4, 5–8, 9–12). Use cash from operations including SBC, "
                 "and positive cash capex, with no buyback deduction. Explain replacement vs expansion, "
                 "the lag to utilization and incremental returns." +
                 (" Both arrays are required. Label unguided projections as assumptions."
                  if profile == "subscription" or route.get("explicit_cash") else " Omit both if unsupported."))
    if profile in SCALE_PROFILES:
        extra = (" Include sustainable_net_margin as a fraction of mature revenue, after all costs and tax. "
                 "Separate changes in business scale from temporary margins. Explain the investment "
                 "needed to sustain growth. Omit unsupported inputs.")
        if profile == "structural":
            extra += (" Also give post_forecast_sales_growth, annual revenue growth as a signed fraction "
                      "from the year-three sales level to maturity. Justify with segment demand, capacity, "
                      "competitive share and pricing. The maturity margin applies to that future scale.")
        elif route.get("cycle_model"):
            extra += (" Model memory pricing, bit demand, HBM mix, inventory and capacity through all 12 "
                      "forecast quarters. Tie each year's margins to prices, volumes, manufacturing costs "
                      "and depreciation in that same period. Test whether a shortage can persist or unwind. "
                      "Use sustainable_net_margin only for DCF maturity. Explain the capacity, cost base "
                      "and pricing required at maturity separately from the twelve explicit quarters. "
                      "Python computes and checks the applicability of all multiples.")
        elif profile == "equipment" and route.get("price_model"):
            extra += (" Test whether sales can persist across a wafer-fab spending cycle. "
                      "The 12-month estimates use sales and operating profit at historical multiples "
                      "from 20 post-filing observations. The separate ownership DCF uses average "
                      "sales across the three years grown to maturity at the stable rate.")
        else:
            extra += (" For DCF, sales at maturity use the three annual sales forecasts grown to maturity "
                      "at the stable growth rate, then averaged. The mid-cycle P/E "
                      + ("is primary" if profile == "cycle" else "is a cross-check")
                      + ". It is equivalent to historical price/sales because the same margin cancels. "
                      "Explain whether target-year revenue represents sustainable volumes and prices "
                      "and when an inventory or pricing reversal would affect cash generation.")
    return (base + " For EACH scenario include a valuation_inputs object with maturity_year "
            "(integer 5–12 counting from forecast start), basis (specific evidence and rationale "
            "for the persistence or erosion of excess growth and margins)." + extra +
            " Omit unsupported estimates instead of guessing. Python calculates all prices.")


def forecast_directions(ticker, route, period, at):
    """The prompt, cache and target must all refer to the very same dated instructions."""
    from . import nvidia, software_market, software_cash
    from . import amat_cash
    if amat_cash.applies(ticker, (route or {}).get("profile"), period) and str(at) >= amat_cash.FILED:
        from .market import pricing_route
        return directions(pricing_route(ticker, route)) + amat_cash.guidance()
    if ticker == "ETN" and (route or {}).get("profile") == "reinvestment":
        from .market import pricing_route
        from . import eaton_market as etn
        text = directions(pricing_route(ticker, route)) + (
            " Include gross_margin_path for all 12 quarters in every case. Use consolidated GAAP "
            "gross profit and cash from operations after interest including the SBC add-back. "
            "Model backlog conversion, working capital and acquisition costs. Use the current "
            "consolidated perimeter. Treat the Mobility exchange as a separate risk, without "
            "assuming a reduction in shares or counting proceeds. Do not add acquisitions twice. "
            "Check 12-month pricing against post-capex cash and the cost of carrying acquisition debt.")
        if str(period) == str(etn.PERIOD) and str(etn.FILED) <= str(at) <= "2027-02-15":
            text += (f" Eaton Q3 2026 presentation, appendix ({etn.GUIDE}) projects FY26 operating "
                     "cash $5.0–5.4B, capex $1.15B. Less $2.943B and $721M YTD implies Q4 at "
                     "$2.257B and $429M at midpoint. These are cash inputs only, not EPS guidance. "
                     "Include Q4 in year one. Do not annualize one seasonal quarter.")
        return text
    if software_market.applies(ticker, route):
        from .market import pricing_route
        return (directions(pricing_route(ticker, route))
                + " All three cases require gross_margin_path with 12 explicit consolidated GAAP "
                  "fractions and valuation_inputs with both three-year cash arrays. Operating cash "
                  "includes the SBC add-back. Python separately funds repurchases or dilutes shares. "
                  "Use total revenue as the denominator throughout. Keep explanations concise."
                + (" Check the forecast against the eight reported cash-flow quarters below."
                   if route["profile"] == "subscription" else "")
                + software_cash.guidance(ticker, period, at))
    if nvidia.applies(ticker, route):
        from .market import pricing_route
        return (directions(pricing_route(ticker, route))
                + " Keep stock compensation in costs. Assume no speculative future investment gains. "
                  "Explain the bridge from operating profit to recurring net income. Cash conversion "
                  "uses operating profit after a normalized 17% tax. Provide a complete 12-quarter "
                  "gross_margin_path for each scenario. Explain the drivers of margins, expenses and "
                  "growth after year two. Python uses forward operating P/E for the one-year price, "
                  "forward EV/gross profit as a check and multi-stage DCF for ownership and entry. "
                  "The base holds both forward multiples steady. No peer premium."
                + nvidia.guidance(period, at))
    if ticker != "GOOGL" or (route or {}).get("profile") != "reinvestment":
        return directions(route)
    from datetime import date
    from .alphabet_cash import PERIOD, FILED, guidance
    from .market import pricing_route

    text = directions(pricing_route(ticker, route))
    if str(period) != PERIOD or not date.fromisoformat(FILED) <= at <= date(2027, 2, 15):
        return text
    info = guidance()
    return (text + " Both market multiples are before capital expenditure. After-capex cash funds "
            "the share path and a separate equity DCF. Do not infer a probability from a multiple. "
            f"Alphabet's {info['date']} earnings call ({info['source']}) maintained FY2026 capex "
            "of $195–205B and expected a significant FY2027 increase without a dollar figure. "
            "The midpoint less filed YTD purchases gives $68.047B for Q4 2026. This dated evidence "
            "covers capex only. Do not assign it an EPS guidance ID. In EACH valuation_inputs, include "
            "fy2027_capex_usd, your independent estimate of calendar 2027 spending in whole US dollars, "
            "and explain it in basis. Reconcile any departure from that direction. This number is your "
            "assumption, never numeric issuer guidance. It sets the spending total for forecast quarters "
            "2–5. Spread this one annual envelope across those four quarters in proportion to "
            "their projected sales. Still supply both rolling cash margin arrays for later years. "
            "Think through utilization, depreciation on the new fleet and sales of TPU systems. "
            "The same Q3 call reports a $5.2B European Commission payment and a TPU inventory build. "
            "Separate the one-off payment from recurring capital needs. Do not assume immediate "
            "inventory release. Reflect debt service in operating cash and distinguish operating "
            "earnings from investments. No shareholder distributions from future borrowings.")


def validate_inputs(route, assumptions):
    """No hidden clamping of malformed forecasts. Omission is an explicit fallback."""
    if not route or route["profile"] in ("bank", "fund", "reit", "utility"):
        return
    for case in ("bear", "base", "bull"):
        inputs = assumptions.get(case, {}).get("valuation_inputs")
        if inputs is None:
            continue
        if (not isinstance(inputs, dict) or not isinstance(inputs.get("basis"), str)
                or not inputs["basis"].strip() or type(inputs.get("maturity_year")) is not int
                or not 5 <= inputs["maturity_year"] <= 12):
            raise ValueError(f"Unjustified or invalid {case} growth duration")
        if "sustainable_net_margin" in inputs and (route["profile"] not in SCALE_PROFILES or
                not 0 < (number(inputs["sustainable_net_margin"]) or 0) <= 1):
            raise ValueError(f"Invalid {case} mid-cycle margin")
        if "post_forecast_sales_growth" in inputs:
            growth = number(inputs["post_forecast_sales_growth"])
            if route["profile"] != "structural" or growth is None or not -1 < growth <= 1:
                raise ValueError(f"Invalid {case} post-forecast sales growth")
        keys = ("operating_cash_margin", "capex_margin")
        if any(k in inputs for k in keys):
            for key in keys:
                row = inputs.get(key)
                if ((route["profile"] != "reinvestment" and not route.get("explicit_cash"))
                        or not isinstance(row, list) or len(row) != 3 or
                        not all(number(x) is not None and 0 <= x <= 1 for x in row)):
                    raise ValueError(f"Invalid {case} cash-flow assumption for {key}")


def duration(policy, inputs):
    if not inputs:
        return policy
    return replace(policy, maturity_year=inputs["maturity_year"], rationale=inputs["basis"],
                   source="Scenario-specific duration from the saved house forecast")


def cash_path(quarters, inputs):
    """Keep dated budgets on the funded ledger so both buybacks and DCF use identical dollars."""
    if "operating_cash_margin" not in inputs:
        return quarters
    if len(quarters) != 12:
        raise ValueError("The reinvestment path needs exactly 12 quarters")
    return [dict(q, operating_cash_margin=inputs["operating_cash_margin"][i // 4],
                 capex_margin=inputs["capex_margin"][i // 4]) for i, q in enumerate(quarters)]


def projected_cash(row, income, conversion):
    if "operating_cash_margin" in row:
        return row["revenue"] * (row["operating_cash_margin"] - row["capex_margin"])
    return income * conversion
