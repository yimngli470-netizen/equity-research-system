"""Synthetic reports exercise the two frozen layouts without shipping analyst data."""
from decimal import Decimal as D, localcontext

import pytest

from app.accountability.contracts import canonical, digest
from app.valuation_model.pilot import now_analysts as analysts
from app.valuation_model.pilot.study import json_safe


def _report(author, markdown, driver, near, rows, weighted):
    cases = [dict(name=n, price_usd=p, probability_pct=w) for n, p, w in rows]
    return dict(author=author, model=author, report_id="test-"+author,
                as_of="2026-12-21", verdict="Hold", body=dict(
                    quote_date="2026-12-18", quote_usd=30, required_return_pct=10,
                    report_markdown=markdown, targets=[dict(date="2029-12-21", usd=weighted)],
                    outlook_12m=dict(target_usd=near, date="2027-12-21", driver=driver, stance="Buy"),
                    scenario_calculation=dict(basis="weighted", status="calculated",
                                              cases=cases, weighted_usd=weighted)))


@pytest.fixture
def reports(monkeypatch):
    astra = _report("astra", """divide by 2 billion diluted shares
seven more years of approximately 4%, 10% or 14% cash growth followed by 2% perpetual nominal growth
| Outcome | Probability | FY2029 revenue | Economic cash margin | Exit multiple | Net cash | USD/share |
|---|---|---|---|---|---|---|
| Low | 20% | $10bn | 10% | 10× | $2bn | $6 |
| Durable expansion | 50% | $20bn | 22% | 18× | $5bn | $42 |
| High | 30% | $30bn | 25% | 20× | $8bn | $79 |""",
                    "$14 billion of revenue, a 15% cash margin after stock compensation, "
                    "a 15× multiple and $4 billion of net cash across 2 billion shares",
                    18, [("Low", 6, 20), ("Durable expansion", 42, 50), ("High", 79, 30)], 45.9)
    opus = _report("opus", """share count roughly flat at ~1.5bn
| Case | 2029 subscription rev | FCF margin | After-SBC FCF/sh | Exit multiple | Price |
|---|---|---|---|---|---|
| High | ~$32bn | 33% | ~$5.00 | 20x | **$100** |
| Base — sample | ~$20bn (12% CAGR) | 30% | ~$3.25 | 13x | **$43** |
| Low | ~$17bn | 25% | ~$2.00 | 8x | **$16** |
| Stress | ~$15bn | 20% | ~$1.00 | 5x | **$5** |""",
                   "~10x multiple on a rolled-forward FY2028 EPS near $2.5",
                   24, [("High", 100, 10), ("Base — sample", 43, 50), ("Low", 16, 30), ("Stress", 5, 10)], 36.8)
    data = dict(opus=opus, astra=astra)
    monkeypatch.setattr(analysts, "_REPORTS", {k: digest(v) for k, v in data.items()})
    return data


def test_replay_separates_pricing_from_weights_and_discount(reports):
    before = digest(reports)
    results = analysts.reconstruct(reports)
    assert digest(reports) == before
    with localcontext() as context:
        context.prec = 8
        assert canonical(json_safe(analysts.reconstruct(reports))) == canonical(json_safe(results))
    astra = results["astra"]
    assert astra["month_12"]["rebuilt"] == D("17.75")
    assert astra["base"]["inputs"]["sales"] == 20_000_000_000
    assert astra["base"]["cash"] == 4_400_000_000
    assert astra["base"]["dcf_multiple"] == D("19.75")
    assert astra["month_36"]["published"] == D("45.9")
    assert astra["month_36"]["rebuilt"] == D("45.95")
    opus = results["opus"]
    assert opus["month_12"]["residual"] == -1
    assert opus["base"]["cash"] == 4_875_000_000
    assert opus["base"]["inputs"]["subscriptions"] == 20_000_000_000
    assert opus["base"]["rebuilt"] == D("42.25")
    assert opus["month_36"]["published"] == D("36.8")
    assert opus["month_36"]["residual"] == D(".375")
    for row in results.values():
        assert row["limitations"]
        for month, years in (("month_12", 1), ("month_36", 3), ("base", 3)):
            v = row[month]
            assert v["residual"] == v["published"]-v["rebuilt"]
            assert round(v["present"]*D("1.1")**years, 12) == v["published"]
            assert round(v["rebuilt_present"]*D("1.1")**years, 12) == v["rebuilt"]


def test_reject_missing_swapped_or_modified_assessments(reports):
    for bad in ({}, dict(reports, opus=reports["astra"]), dict(reports, astra=None)):
        with pytest.raises(ValueError, match="frozen NOW"):
            analysts.reconstruct(bad)
    reports["opus"]["body"]["report_markdown"] += " revised"
    with pytest.raises(ValueError, match="frozen NOW"):
        analysts.reconstruct(reports)


@pytest.mark.parametrize("change", ["horizon", "price", "weight", "label", "target", "unit", "driver"])
def test_reject_inconsistent_terms_even_with_valid_identity(reports, change):
    body = reports["astra"]["body"]
    if change == "horizon":
        body["targets"][0]["date"] = "2028-12-21"
    elif change == "price":
        body["report_markdown"] = body["report_markdown"].replace("$79", "$80")
    elif change == "weight":
        body["scenario_calculation"]["cases"][0]["probability_pct"] = 21
    elif change == "label":
        body["scenario_calculation"]["cases"][1]["name"] = "Wrong"
    elif change == "target":
        body["targets"][0]["usd"] = 42
    elif change == "unit":
        body["report_markdown"] = body["report_markdown"].replace("$20bn", "$20mm")
    else:
        body["outlook_12m"]["driver"] = "No inputs"
    analysts._REPORTS["astra"] = digest(reports["astra"])
    with pytest.raises(ValueError):
        analysts.reconstruct(reports)
