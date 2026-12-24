"""Evidence known at the cutoff. Phase A deliberately cannot certify a distribution."""
from datetime import date

NOTICE = ("https://investors.flex.com/news/news-details/2026/"
          "FLEX-BOARD-OF-DIRECTORS-APPROVES-SPIN-OFF-OF-AXIOM/default.aspx")
ANNOUNCED = date(2026, 12, 11)
EXPECTED_EX = date(2027, 1, 4)


def flex_terms(day: date) -> dict:
    """A planned security change stays pending until later evidence is reviewed."""
    # Only a publication day is known. Leave intraday replays of that day unclassified.
    if day <= ANNOUNCED:
        return {"status": "unavailable", "reason": "No dated separation terms confirmed at cutoff."}
    return {
        "status": "announced" if day < EXPECTED_EX else "needs_confirmation",
        "source": NOTICE, "announced": str(ANNOUNCED), "record_date": "2026-12-21",
        "expected_ex_date": str(EXPECTED_EX), "child": "AXM", "child_per_entitled_share": 1,
        "distributed_fraction": .88, "retained_fraction": .12,
        "expected_when_issued": {"from": "2026-12-28", "through": "2026-12-31",
                                 "ex_parent": "FLEXV", "child": "AXMVV"},
        "basis": "Pre-distribution regular-way FLEX conveys the entitlement with the share."
                 " Do not infer ownership from record date, or add AXM to an adjusted series.",
    }


def flex_check(as_of: date, start: date, end: date) -> dict:
    """Only raw regular-way comparisons wholly before the planned ex-date are supported."""
    if end < start or start > as_of:
        raise ValueError("Invalid FLEX comparison window")
    terms = flex_terms(as_of)
    if terms["status"] == "unavailable":
        return terms
    if end >= EXPECTED_EX:
        return {"status": "unavailable", "reason": "Verify event completion, entitlement, both"
                " securities and raw price basis before comparing across or after separation."}
    return {"status": "ready", "basis": "regular-way FLEX, raw quotes only"}
