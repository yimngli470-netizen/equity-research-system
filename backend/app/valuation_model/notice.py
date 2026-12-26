"""Read-only explanations for a withheld price, tied to its own review."""
import re

from sqlalchemy import select

from app.models.accountability import ResearchEvidence
from app.models.assessment import AssessmentReport, AssessmentRun


def _sentence(value, limit=230):
    if not isinstance(value, str):
        return ""
    first = re.split(r"(?<=[.!?])\s+", " ".join(value.split()), maxsplit=1)[0]
    return first if len(first) <= limit else ""


def _challenge_reason(method, explanation):
    """Describe saved common assumptions only where the judge actually questions them."""
    packet = method.get("scenario_packet") or {}
    cases = list((packet.get("cases") or {}).values())
    words = explanation.lower()
    if (len(cases) != 3 or packet.get("explicit_reinvestment")
            or not all(c.get("dcf_weight") == 1 for c in cases)):
        return _sentence(explanation) or "The judge could not justify probabilities for this range."

    def shared(key):
        value = cases[0].get(key)
        if type(value) in (float, int) and all(c.get(key) == value for c in cases):
            return value

    rate, cash = shared("dcf_cost_of_equity"), shared("dcf_earnings_to_cash")
    income = None if method.get("scale_version") == 2 else method.get("normalized_net_income")
    reason = ""
    if (type(income) in (float, int) and income > 0 and "shared" in words
            and re.search(r"normalized[ -]income", words)):
        reason = (f"All three cases use the same ${income / 1e9:,.2f}B normalized annual profit. "
                  "The judge questioned whether that represents earnings across a full cycle.")
    elif (cash is not None and re.search(r"capex|capital spend", words)
          and re.search(r"conversion|cash flow", words)
          and re.search(r"recover|fade|too slow", words)):
        why = ("The judge thought cash flow could recover faster after heavy spending."
               if re.search(r"conversion.{0,35}slower than", words)
               else "The judge questioned how quickly cash flow could recover as capital spending changes.")
        reason = f"All three cases start with free cash flow at {cash:.1%} of earnings. {why}"
    elif (rate is not None and re.search(r"discount|cost of equity", words)
          and re.search(r"shared|structural bias|disagreement|common input", words)):
        if "terminal growth" in words and "common input" in words:
            other = "how quickly growth slows"
        elif cash is not None and re.search(r"conversion|earnings-to-cash", words):
            other = f"starting free cash flow at {cash:.1%} of earnings"
        else:
            other = None
        if other:
            reason = f"The judge questioned the {rate:.2%} discount rate common to all three cases and {other}."
    price = packet.get("price")
    targets = [case.get("target") for case in cases]
    if (type(price) in (int, float) and price > 0 and all(type(x) in (int, float) and x >= 0 for x in targets)
            and max(targets) < price and packet.get("price_date")):
        gap = f"Even the highest case was {1 - max(targets) / price:.1%} below the {packet['price_date']} close."
        reason = f"{reason} {gap}" if reason else f"{gap} The judge declined to assign probabilities."
    return reason or _sentence(explanation) or "The judge could not justify probabilities for this range."


def _next_evidence(trigger):
    # Preserve all conditions, including conjunctive thresholds. Keep the full text in the disclosure.
    text = _sentence(trigger, limit=380)
    text = re.sub(r" \((?:expected|late |early |mid-)[^()]*20\d\d\)(?=:)", "", text, flags=re.I)
    return text or None


def valuation_notice(method, judge=None, *, current_route=None):
    """Never let an entry opinion, stale data or failed arithmetic impersonate a challenged range."""
    status = method.get("status")
    if status not in {"review_required", "unavailable", "refresh_required"}:
        return None
    issues = method.get("issues") or []
    issue = str(issues[0]) if issues else ""
    blocks = [f["detail"] for f in (method.get("reconciliation") or {}).get("findings", [])
              if f.get("level") == "block" and f.get("detail")]
    profile = (method.get("assignment") or {}).get("profile")

    def notice(title, reason, action, *, evidence=None, detail=None):
        result = dict(title=title, reason=reason, action=action, evidence=evidence, detail=detail)
        ref = method.get("earnings_reference")
        if (ref and not blocks and status != "refresh_required" and ref == (method.get("scenario_packet") or {}).get("earnings_reference")):
            cases = ref["cases"]
            result["earnings"] = dict(
                base=cases["base"]["price"], bear=cases["bear"]["price"], bull=cases["bull"]["price"],
                eps=cases["base"]["eps"], pe=ref["pe"], due=ref["due"])
        return result

    if status == "refresh_required":
        return notice("Valuation out of date", str(issues[-1]) if issues else "The inputs need refreshing.",
                      "A new full run will check the latest data and rebuild the estimate.")
    if blocks:
        return notice("Financial checks failed", blocks[0],
                      "The system must reconcile the inputs before it can publish a price.")
    from .ceg_cash import reviewed_liquidity as ceg_liquidity
    from .alphabet_cash import reviewed_liquidity
    from .software_cash import reviewed_liquidity as software_liquidity
    if (status == "review_required" and method.get("reserve_tests") and not blocks
            and not reviewed_liquidity(method.get("scenario_packet") or {})
            and not software_liquidity(method.get("scenario_packet") or {})
            and not ceg_liquidity(method.get("scenario_packet") or {})):
        return notice("Liquidity check needed", "One scenario depends on drawing cash during heavy reinvestment.",
                      "Check available cash and commitments before relying on a price.")
    if status == "review_required" and issue.startswith("Judge challenged the scenario range."):
        explanation = issue.removeprefix("Judge challenged the scenario range.").strip()
        trigger = ((judge or {}).get("investment_action") or {}).get("review_trigger") or method.get("review_trigger")
        reason = _challenge_reason(method, explanation)
        market = method.get("market_model") or {}
        if (market.get("version") == "googl-operating-1" and market.get("capital_conflict")
                and reviewed_liquidity(method.get("scenario_packet") or {})):
            reason = ("Both market multiples exclude capital spending. The base case projects a decline in 2027 "
                      "while Alphabet expects a significant increase. The judge withheld probabilities.")
        evidence = _next_evidence(trigger)
        extra = ("Review trigger from this report\n" + trigger.strip()
                 if isinstance(trigger, str) and trigger.strip() and trigger.strip() != evidence else "")
        return notice("Valuation withheld", reason,
                      "The next full run will reassess the assumptions. No manual approval is needed.",
                      evidence=evidence,
                      detail="\n\n".join(t for t in (explanation if explanation != reason else "", extra) if t) or None)
    if status == "review_required":
        return notice("Target withheld", issue or "The scenario review was incomplete.",
                      "The system needs a matching review of all three prices and probabilities.")
    # Only the live decision may explain a coverage gap using a newly assigned method.
    if current_route and (current_route.get("profile") in {"bank", "fund", "utility", "reit"} or current_route.get("reporting_currency")):
        reason = {
            "utility": "The regulated rate base, allowed return and financing plan need verification.",
            "reit": "The property model needs recurring maintenance, AFFO and comparable asset values.",
            "bank": "Book value alone cannot establish future profitability or credit losses.",
            "fund": "This fund needs a holdings-based return estimate, including fees and distributions.",
        }.get(current_route.get("profile"), "The model needs consistent financial statements, listing units and exchange rates.")
        return notice("Specialist valuation needed", reason,
                      "The system needs verified inputs for this method. No manual approval is needed.")
    if profile in {"bank", "fund", "utility", "reit"} or (method.get("assignment") or {}).get("reporting_currency"):
        return notice("Specialist valuation needed", issue or "Required model inputs are missing.",
                      "The system needs verified inputs for this method. No manual approval is needed.")
    if issue.startswith("Unstable earnings-to-cash bridge"):
        return notice("Cash flow assumptions needed",
                      "Past earnings are an unreliable guide to cash flow while investment spending is changing.",
                      "The next forecast needs separate estimates for operating cash flow and capital spending.")
    if issue.startswith("Operating funding gap in cash-settled tail"):
        gap = method.get("tail_funding_gap")
        if gap:
            detail = (f"The last explicit year generates ${gap['final_explicit_year_cash']:,.0f} before "
                      f"replacing share compensation of ${gap['final_explicit_year_compensation']:,.0f} with cash. "
                      "The model phases in a mature payout rate. Annual shortfalls follow. "
                      + ", ".join(f"{item['end']} (${item['deficit']:,.0f})" for item in gap["shortfalls"]) + ".")
            if "fraction_of_filed_cash" in gap:
                detail += (f" The total equals {gap['fraction_of_filed_cash']:.1%} of cash reported on "
                           f"{gap['cash_period']}. Future cash availability and commitments are unverified.")
            return notice("Funding gap", f"The {gap['scenario']} case needs ${gap['shortfall']:,.0f} "
                          "of cash after the model stops issuing shares for compensation.",
                          "The model needs evidence for future dilution, available cash or financing.", detail=detail)
        return notice("Funding gap", "The later years assume cash instead of new shares for compensation. "
                      "Projected cash flow cannot cover that cost.",
                      "Check sustainable cash generation and dilution before relying on a target.", detail=issue)
    if issue.startswith("Operating funding gap") and method.get("financing"):
        return notice("Funding gap after financing", issue,
                      "Check eligible equipment funding, borrowing costs and debt maturities.")
    if issue.startswith("Operating funding gap"):
        return notice("Funding gap", "Projected cash flow falls below zero and the model cannot cover the shortfall.",
                      "The model needs cash reserves or financing assumptions before it can value these scenarios.")
    if issue.startswith("No company forecast available"):
        return notice("Forecast missing", "The house has no forecast to price for this report.",
                      "The next full pipeline run will try to build the missing scenarios.")
    return notice("Valuation unavailable", issue or "There is no supported estimate for this run.",
                  "The next full run rechecks coverage. Persistent gaps need a data or model fix.")


async def matching_review(db, ticker, value):
    """Older daily rows lack the trigger. Require the identical dated, sealed calculation."""
    method = value["method"]
    if method.get("status") != "review_required" or method.get("review_trigger"):
        return None
    packet = method.get("scenario_packet")
    if not packet or not method.get("issues") or not value.get("as_of"):
        return None
    payload = ResearchEvidence.payload
    saved = payload["valuation"]
    query = (select(payload["judge"]["investment_action"]).select_from(AssessmentReport)
             .join(AssessmentRun, AssessmentRun.id == AssessmentReport.run_id)
             .join(ResearchEvidence, ResearchEvidence.id == AssessmentReport.evidence_id)
             .where(AssessmentRun.ticker == ticker, AssessmentReport.author == "house",
                    AssessmentReport.status == "published", saved["as_of"].as_string() == value["as_of"],
                    saved["method"]["issues"] == method["issues"],
                    saved["method"]["scenario_packet"] == packet).limit(2))
    actions = (await db.scalars(query)).all()
    return {"investment_action": actions[0]} if len(actions) == 1 else None
