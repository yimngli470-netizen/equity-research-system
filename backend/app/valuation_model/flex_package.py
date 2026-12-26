"""FLEX regular-way earnings bridge, pending the proposed Axiom spin-off.

USD millions and millions of shares. This separate calculation answers what a
pre-event holder would own if the announced terms close. It does not reprice a
historical assessment, award an entitlement, or authorize a trade or grade.
"""
from datetime import date

from .economics import number

_SEC = "https://www.sec.gov/Archives/edgar/data/866374/"
SOURCES = {
    "FY26 segment sales": _SEC + "000086637426000012/R113.htm",
    "H1 interest expense": _SEC + "000086637426000042/flex-20260925.htm",
    "Oct 28 segment growth, tax and Q3 share count": _SEC + "000086637426000039/flexex991-9252026.htm",
    "Nov 10 continuing margin and debt": _SEC + "000119312526454502/d150156dex991.htm",
    "Dec 11 board terms": _SEC + "000086637426000048/axflexx121126_sporexhcappr.htm",
    "Dec 15 preferred issuance": _SEC + "000086637426000054/flex-20261215.htm",
    "Dec 18 Axiom CY27, slides 20 and 23": _SEC + "000119312526502212/d177782dex991.htm",
}
ANNOUNCED = date(2026, 12, 11)
REVIEWED = date(2026, 12, 26)
EXPECTED = date(2027, 1, 4)
RATIO = 1
RETAINED = .12


def flex_guard(ticker, at, target_date):
    """A consolidated forecast and an ex-distribution quote represent different claims."""
    if ticker != "FLEX" or at < ANNOUNCED or target_date < EXPECTED:
        return None
    if at >= EXPECTED:
        return ("Confirm Axiom distribution and entitlement, then check both raw closes and "
                "rebuild continuing FLEX on a standalone basis. A calendar date cannot verify completion.")
    return ("Regular-way FLEX carries the right to one AXM if the January 4 separation closes. "
            "A FLEX-only price target would omit that share.")


def _case(idx):
    # Keep the FY27 continuing business run rate flat for CY27. October's
    # 8–11% RMS+ITS range puts numbers on November's high single to low
    # double digit outlook. Use the *standalone* updated operating margin.
    sales = (11109 + 10191) * (1 + (.08, .11)[idx])
    parent_ebit = sales * (.057, .059)[idx]
    # Assume H1 gross interest annualizes on the ~$5.2B continuing debt.
    # The stake is retained here, so no interest savings from exchanging it.
    parent_eps = (parent_ebit - 2 * 129) * (1 - .21) / 375
    # AXM adjusted EBITDA already includes standalone costs. Fully converted
    # shares absorb the preferred. Do not deduct the $2B a second time.
    child_sales = (20000, 21000)[idx]
    ebitda = child_sales * (.13, .14)[idx]
    child_eps = (ebitda - (475, 425)[idx] - (170, 160)[idx]) * (1 - (.23, .22)[idx]) / 460
    distributed = RATIO * child_eps
    retained = distributed * RETAINED / (1 - RETAINED)
    return dict(parent=parent_eps, distributed=distributed, retained=retained,
                package=parent_eps + retained + distributed)


def flex_review(facts, expected, as_of, quote):
    """Conditional adjusted earnings equivalent only. Never use an ex-rights quote."""
    if not as_of or as_of < REVIEWED:
        return None
    result = dict(kind="distribution", current_basis=False, checks=[], sources=SOURCES.copy(),
                  as_of=str(REVIEWED), reason=flex_guard("FLEX", as_of, date.max),
                  next_test="Verify completion and the actual distribution ratio, then compare raw FLEX plus "
                            "distributed AXM once. The retained stake is already inside FLEX.")
    if as_of >= EXPECTED:
        return result
    rows = facts.get("financials") or []
    if ((facts.get("company") or {}).get("ticker") != "FLEX" or len(rows) < 6
            or any(row.get("source") != "edgar" for row in rows[:6])
            or [str(row.get("period_end_date")) for row in rows[:6]] != [
                "2026-09-25", "2026-06-26", "2026-03-31", "2025-12-31", "2025-09-26", "2025-06-27"]
            or [row.get("revenue") for row in rows[:6]] != [
                8491e6, 7928e6, 7477e6, 7058e6, 6804e6, 6575e6]
            or any(str(d.get("date")) > str(REVIEWED) for d in facts.get("issuer_disclosures") or [])):
        return result
    low, high = _case(0), _case(1)

    def span(key):
        return f"${low[key]:.2f}–${high[key]:.2f}"

    result.update(low=low, high=high, reason=(
        f"If the January 4 spin-off closes, regular FLEX includes one AXM right. "
        f"Estimated 2027 adjusted earnings for both interests total {span('package')} "
        "per original share. A FLEX-only target would omit AXM."))
    checks = result["checks"]
    checks.append(dict(label="Continuing FLEX", value=span("parent"),
                       detail="Hold the FY27 operating run rate flat for 2027. Apply 8–11% growth to "
                              "$21.3B RMS + ITS sales, then the November 5.7–5.9% adjusted margin. "
                              "Assume $258M interest, 21% tax and 375M diluted shares."))
    checks.append(dict(label="Distributed AXM", value=span("distributed"),
                       detail="Use CY27 sales of $20–21B and 13–14% adjusted EBITDA. Subtract $425–475M "
                              "depreciation and $160–170M interest and other costs. Assume 22–23% tax "
                              "and 460M shares with preferred conversion."))
    checks.append(dict(label="AXM retained inside FLEX", value=span("retained"),
                       detail="Flex keeps 12% and distributes 88%. Assume it holds that stake through 2027 "
                              "without debt-exchange savings. This is an earnings equivalent, not cash paid out."))
    if (expected and date(2026, 12, 18) < expected <= as_of and (as_of - expected).days <= 7
            and getattr(quote, "date", None) == expected and getattr(quote, "ticker", None) == "FLEX"
            and (number(getattr(quote, "close", None)) or 0) > 0):
        result.update(quote=quote.close, price_date=str(expected), multiple_low=quote.close/high["package"],
                      multiple_high=quote.close/low["package"])
        checks.append(dict(label="Implied package multiple",
                           value=f"{result['multiple_low']:.1f}–{result['multiple_high']:.1f}×",
                           detail=f"{expected} regular FLEX close ${quote.close:.2f} divided by modeled 2027 "
                                  "adjusted earnings. Assumes completion and both forecasts. No target multiple."))
    return result
