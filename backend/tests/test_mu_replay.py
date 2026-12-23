"""Synthetic inputs for the December MU replay. No original report data."""
from decimal import Decimal as D

import pytest

from app.valuation_model.pilot.mu_replay import replay


def _distribution(rows):
    return dict(basis="weighted", cases=[dict(name=name, probability_pct=weight, price_usd=price)
                                         for name, weight, price in rows])


def astra():
    return dict(report_markdown="""between a 10% required return and 2% perpetual
approximately 2.2 billion diluted shares, another $10 billion of repurchases at an average $50, leaving 2 billion diluted shares
$1 billion for dividends. $15 billion of conservatively estimated available net cash
$30 billion of manufacturing costs, $10 billion of operating expenses, a 20% tax rate and $8 billion of net reinvestment
| Model assumption | Downturn | Normalization | Sustained scarcity |
| Probability | 30% | 40% | 30% |
| Normalized forward sales | $55B | $90B | $130B |
| Annual operating free cash flow | $8B | $32B | $49B |
| Cumulative 2027–29 operating free cash flow | $60B | $90B | $130B |
| Ending available net cash | $64B | $94B | $134B |
| **December 2029 price** | **$82** | **$247** | **$373** |""",
                required_return_pct=10,
                scenario_calculation=_distribution([("Downturn", 30, 82), ("Normalization", 40, 247),
                                                      ("Sustained scarcity", 30, 373)]),
                outlook_12m=dict(driver="$30 billion of forward operating free cash flow at 7× "
                                        "plus $10 billion of available net cash across 2 billion shares"))


def opus():
    return dict(report_markdown="revenue normalises to ~$40–55bn at a ~40% gross margin, "
                "giving ~$10–15 of EPS on ~700m shares, capitalised at ~8x",
                outlook_12m=dict(driver="multiple around 6x"),
                scenario_calculation=_distribution([
                    ("FY30 EPS ~$30-40 at ~9-12x", 35, 300),
                    ("FY30 EPS ~$10-15, exit ~8-9x", 35, 115),
                    ("valued ~1.1-1.2x a ~$60/sh book", 20, 70),
                    ("~0.6-0.7x a written-down book", 10, 24),
                ]))


def test_pricing_and_cash_roll():
    out = replay("astra", astra())
    assert out["near"] == 110
    assert out["inputs"] == dict(cash_flow=32000, shares=2000, net=94000, rate=D(".10"), growth=D(".02"))
    assert [r["rebuilt"] for r in out["rows"]] == [82, 247, D("373.25")]
    assert out["rows"][2]["published"] == 373
    assert out["rows"][out["central"]]["weight"] == D(".4")


def test_opus_intervals_without_fabricated_point_estimates():
    out = replay("opus", opus())
    assert out["near"] is None
    assert all(r["rebuilt"] is None for r in out["rows"])
    base = out["rows"][out["central"]]
    assert (base["published"], base["low"], base["high"]) == (115, 80, 135)
    assert out["inputs"] == dict(eps_low=10, eps_high=15, multiple_low=8, multiple_high=9)
    assert (out["rows"][2]["low"], out["rows"][2]["high"]) == (66, 72)
    assert "undisclosed" in out["rows"][3]["formula"]


@pytest.mark.parametrize("old,new", [("$94B", "$93B"), ("$32B", "$32M"), ("2% perpetual", "10% perpetual"),
                                     ("$30 billion", "$50 billion"), ("$247", "$246")])
def test_reject_inconsistent_astra_inputs(old, new):
    body = astra()
    body["report_markdown"] = body["report_markdown"].replace(old, new)
    with pytest.raises(ValueError):
        replay("astra", body)


def test_reject_inconsistent_opus_terms():
    body = opus()
    body["report_markdown"] = body["report_markdown"].replace("10–15", "10–18")
    with pytest.raises(ValueError):
        replay("opus", body)
    body = opus()
    body["scenario_calculation"]["cases"][0]["probability_pct"] = 99
    with pytest.raises(ValueError):
        replay("opus", body)
