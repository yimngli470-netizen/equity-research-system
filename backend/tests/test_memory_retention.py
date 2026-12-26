from datetime import date, timedelta
from copy import deepcopy

import pytest

from app.valuation_model import memory_cash as cash


AT, DUE = date(2026, 12, 26), date(2027, 12, 26)
DECLARED = dict(date="2026-12-17", source=cash.SEC + "ex99.htm",
                excerpt="declared a quarterly dividend of $0.15 per share")


def ledger():
    # One dollar a day after buybacks. Both end quarters are partial.
    starts = [AT + timedelta(days=i * 90 - 10) for i in range(6)]
    return dict(target_shares=10, price_at_horizon=100, cash_flows=[
        dict(start=str(a), end=str(b), phase="explicit", value=90, reported_fcf=95, repurchase_cash=5)
        for a, b in zip(starts, starts[1:])])


def test_only_cash_between_dates_after_buybacks_and_dividends():
    model = ledger()
    result = cash.retention(model, AT, DUE, DECLARED)
    assert result["after_buybacks"] == 365
    assert result["assumed_annual_dividend"] == .6
    assert result["price"] == 135.90
    assert model == ledger()


@pytest.mark.parametrize("issue", ["partial", "overlap", "unsupported", "stale", "unfunded", "debt"])
def test_mismatched_or_unfunded_cash_is_not_added(issue):
    model, declaration = ledger(), deepcopy(DECLARED)
    if issue == "partial":
        model["cash_flows"].pop()
    elif issue == "overlap":
        model["cash_flows"][1]["start"] = str(AT)
    elif issue == "unsupported":
        declaration["source"] = "not an issuer release"
    elif issue == "stale":
        declaration["date"] = "2025-01-01"
    elif issue == "unfunded":
        model["target_shares"] = 1_000_000
    else:
        model["financing"] = {"borrowed": 100}
    with pytest.raises(ValueError):
        cash.retention(model, AT, DUE, declaration)
