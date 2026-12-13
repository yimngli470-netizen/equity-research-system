"""Separate the judge's thesis from the policy's entry decision. Keep issued ratings intact."""

EPS_DEFERRAL = (
    "Investment view (1–3 years). Hold existing shares and defer new exposure. "
    "A material adjusted EPS comparison lacks verified same-basis issuer evidence."
)
FINANCIAL_DEFERRAL = (
    "Investment view (1–3 years). Defer action pending financial reconciliation. "
    "The forecast or valuation could not be reproduced."
)
VALUATION_DEFERRAL = (
    "Investment view (1–3 years). The ownership thesis is positive. Defer entry until a "
    "current, reviewed valuation supports the purchase price."
)
METHOD_DEFERRAL = (
    "Investment view (1–3 years). The valuation methods disagree materially. "
    "Use the range as a reference and defer entry until the underlying assumption is resolved."
)
DEFERRALS = {METHOD_DEFERRAL: "method_disagreement", EPS_DEFERRAL: "adjusted_eps", FINANCIAL_DEFERRAL: "financial_reconciliation",
             VALUATION_DEFERRAL: "valuation"}
OWNERSHIP = {"strong_bull": "Positive", "bull": "Positive", "neutral": "Neutral",
             "bear": "Negative", "strong_bear": "Negative"}
ENTRY = {"BUY": "Eligible", "STRONG_BUY": "Eligible", "HOLD": "Wait",
         "REDUCE": "Avoid", "SELL": "Avoid", "STRONG_SELL": "Avoid"}


def house_view(signal, leaning, reasoning):
    """Only interpret the 1–3 year policy. Earlier versions did not split these questions.

    The daily archive records the policy's exact deferral reason. Never attach today's
    judge or evidence to an earlier call or match incidental references to EPS in prose.
    """
    if signal not in ENTRY or not (reasoning or "").startswith("Investment view (1–3 years). "):
        return None
    review = DEFERRALS.get(reasoning) if signal == "HOLD" else None
    return {
        "ownership": OWNERSHIP.get(leaning),
        "entry": "Deferred" if review else ENTRY[signal],
        "review": review,
        "label": "Needs review" if review else signal.replace("_", " ").title(),
    }
