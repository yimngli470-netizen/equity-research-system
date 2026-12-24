"""Synthetic narrative layouts, with no archived forecasts or reports."""
from copy import deepcopy
from decimal import Decimal as D

import pytest

from app.valuation_model.pilot.amzn_replay import replay


def _source(name, probability, price):
    return dict(name=name, probability_pct=probability, price_usd=price)


@pytest.fixture
def astra():
    return dict(
        scenario_calculation=dict(basis="discretionary", cases=[
            _source("Small", 10, 4), _source("Medium", 60, 40), _source("Large", 30, 96)]),
        report_markdown="""| Small | 10% | $8B / 15% | $15B / 2% | 8× | -$3B | $4 |
| Medium | 60% | $20B / 30% | $40B / 5% | 10× | +$0B | $40 |
| Large | 30% | $30B / 40% | $50B / 6% | 12× | +$12B | $96 |
All scenarios use 2 billion diluted shares.""",
        outlook_12m=dict(driver="I value $6 billion of operating income at 10×, add $9 billion of investments, "
                         "subtract $2 billion of net debt and divide by 2 billion shares", target_usd=34))


@pytest.fixture
def opus():
    return dict(
        scenario_calculation=dict(basis="weighted", cases=[
            _source("Bull — fast", 15, 80), _source("Base — normal", 50, 50),
            _source("Digestion — slow", 30, 30), _source("Bust — weak", 5, 10)]),
        report_markdown="""Projected net income ≈ $11bn, **core EPS ≈ $5** on ~2.5bn shares. At 9x (ordinary rate) that is ~$45, plus ~$6 of after-tax Anthropic value.
- **Bull (15%, $80):** EPS ~$8 at 9x plus extras (~$9/sh after tax).
- **Base (50%, $50):** terms above.
- **Digestion (30%, $30):** EPS ~$3 at 8x, ANT back to ~$27.
- **Bust (5%, $10):** EPS ~$1 at 6x, ANT ~$8.""",
        outlook_12m=dict(driver="At ~8x my FY2041 core EPS of ~$4 (~$32) plus ~$4/share", target_usd=35))


def test_astra_rebuild_and_signed_financial_claims(astra):
    result = replay("astra", astra)
    assert result["central"] == 1
    assert result["near"] == D("33.5")
    assert result["inputs"] == dict(aws_sales=20000, aws_ebit=6000, other_sales=40000,
                                    other_ebit=2000, multiple=10, net=0, shares=2000)
    assert [r["rebuilt"] for r in result["rows"]] == [D("4.5"), 40, 96]
    assert sum(r["weight"]*r["published"] for r in result["rows"]) == D("53.2")


def test_opus_preserves_partial_scenarios_and_earnings_disagreement(opus):
    before = deepcopy(opus)
    result = replay("opus", opus)
    assert opus == before
    assert result["near"] == 36
    assert result["inputs"] == dict(eps=5, multiple=9, stake=6, net_income=11000, shares=2500)
    assert result["rows"][1]["published"] == 50
    assert [r["rebuilt"] for r in result["rows"]] == [81, 51, None, None]
    assert "$4.40 EPS" in result["notes"][1]
    assert "$24.00 core" in result["rows"][2]["formula"]


@pytest.mark.parametrize("field,value", [("probability_pct", 17), ("price_usd", 89)])
def test_reject_discrepancy_with_saved_scenarios(astra, opus, field, value):
    for author, body in (("astra", astra), ("opus", opus)):
        body["scenario_calculation"]["cases"][0][field] = value
        with pytest.raises(ValueError):
            replay(author, body)


def test_reject_broken_formula_or_units(astra, opus):
    astra["report_markdown"] = astra["report_markdown"].replace("$15B", "$15M")
    opus["outlook_12m"]["driver"] = "Unspecified"
    for author, body in (("astra", astra), ("opus", opus)):
        with pytest.raises(ValueError):
            replay(author, body)
