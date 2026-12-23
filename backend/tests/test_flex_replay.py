"""Synthetic terms for the two archived FLEX report layouts."""
from decimal import Decimal as D

import pytest

from app.valuation_model.pilot.flex_replay import replay


ASTRA = """$1 billion of convertible preferred stock
| Assumption | Bear | Base | Bull |
|---|---|---|---|
| Probability | 10% | 70% | 20% |
| Continuing Flex revenue | $8B | $9B | $10B |
| Normalized EBIT margin | 3% | 5% | 7% |
| EV / EBIT | 6x | 7x | 8x |
| Axiom revenue | $12B | $16B | $18B |
| Normalized EBITDA margin | 6% | 10% | 11% |
| EV / EBITDA | 5x | 8x | 10x |
| **FLEX share price** | **$1** | **$10** | **$14** |
| **AXM share price** | **$3** | **$14** | **$19** |
| **Combined value per current share** | **$4** | **$24** | **$33** |

$1.1 billion opening net debt, proceeds from monetizing the 20% stake go across 400 million shares
$1.2 billion opening net debt and cash. Approximately 500 million initial common shares follow from the 80% distribution. I model an additional 100 million shares on preferred conversion
continuing Flex retains $0.2/0.5/1 billion and monetizes its stake against $1/5/12 billion.
Axiom's cumulative cash retention is −$0.1/1/2 billion."""

OPUS = """| Scenario | P | Axiom CY29 rev / EBITDA margin / multiple | AXM | FLEX stub | Package |
|---|---|---|---|---|---|
| **Bust** — weakness | 10% | $4B / 4% / 4x | $3 | $4 (4x $1.00) | **$7** |
| **Bear** — drift | 20% | $6B / 6% / 5x | $5 | $8 (5x $1.55) | **$13** |
| **Base** — growth | 60% | $8B / 10% / 8x | $9 | $14 (7x $2.00) | **$23** |
| **Bull** — upside | 10% | $10B / 12% / 9x | $11 | $16 | **$27** |

Decomposition of the $17: ~$10 for the FLEX stub itself, ~$7 for the one AXM share received."""


def test_retained_proceeds_and_preference_are_not_duplicated():
    result = replay("astra", {"report_markdown": ASTRA})
    inputs = result["inputs"]
    assert result["near"] is None and result["central"] == 1
    assert (inputs["parent"], inputs["child"]) == (10, 14)
    assert inputs["parent_ebit"] == 450 and inputs["child_ebitda"] == 1600
    assert (inputs["parent_multiple"], inputs["child_multiple"]) == (7, 8)
    assert inputs["retained_proceeds"] == 1000
    assert inputs["parent_rebuilt"] == D(450*7-1100+500+1000)/400
    assert inputs["conversion"]
    assert inputs["child_rebuilt"] == D(1600*8-1200+1000)/600
    low = result["rows"][0]["inputs"]
    assert not low["conversion"]
    assert low["child_rebuilt"] == D(720*5-1200-100-1000)/500


def test_partially_identified_opus_package_and_discretionary_adjustment():
    result = replay("opus", {"report_markdown": OPUS})
    assert result["near"] is None and result["central"] == 2
    assert result["inputs"]["parent"] == 14 and result["inputs"]["child"] == 9
    assert result["inputs"]["child_ebitda"] == 800
    assert result["rows"][1]["rebuilt"] == D("12.75")
    assert result["rows"][1]["published"] == 13
    assert "stated FLEX" in result["rows"][-1]["formula"]
    assert "$19.80" in result["notes"][0] and "$17" in result["notes"][0]


@pytest.mark.parametrize("author, text", [
    ("unknown", OPUS),
    ("astra", ASTRA.replace("−$0.1/1/2", "unknown")),
    ("astra", ASTRA.replace("20% stake", "15% stake")),
    ("astra", ASTRA.replace("$12B", "$12M")),
    ("opus", OPUS.replace("60%", "65%")),
    ("opus", OPUS.replace("$17:", "$16:")),
    ("opus", OPUS.replace("**Base**", "**Another**")),
])
def test_incomplete_or_incompatible_reports_are_withheld(author, text):
    with pytest.raises(ValueError):
        replay(author, {"report_markdown": text})
