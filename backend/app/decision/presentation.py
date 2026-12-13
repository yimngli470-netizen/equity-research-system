"""Separate the judge's thesis from the policy's entry decision. Keep issued ratings intact."""

EPS_DEFERRAL = (
    "Investment view (1–3 years). Hold existing shares and defer new exposure. "
    "A material adjusted EPS comparison lacks verified same-basis issuer evidence."
)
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
    review = signal == "HOLD" and reasoning == EPS_DEFERRAL
    return {
        "ownership": OWNERSHIP.get(leaning),
        "entry": "Deferred" if review else ENTRY[signal],
        "review": "adjusted_eps" if review else None,
        "label": "Needs review" if review else signal.replace("_", " ").title(),
    }
