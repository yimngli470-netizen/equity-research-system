"""Synthetic replay and public issuer regression. No production credentials."""
from copy import deepcopy
from decimal import Decimal as D
from html.parser import HTMLParser
from pathlib import Path

import pytest

from app.accountability.contracts import digest
from app.valuation_model.pilot import portfolio_review, portfolio_comparison as comparison, receipts
from app.valuation_model.pilot.issuers.tsla_independent import build
from app.valuation_model.pilot.portfolio_fundamental import (
    AS_OF, TICKERS, calculate, evaluate, operating, price,
)
from app.valuation_model.pilot.tsla_replay import replay


@pytest.mark.parametrize("ticker", TICKERS)
def test_cash_roll_and_independent_sensitivities(ticker):
    model = calculate(ticker)
    assert model["ticker"] == ticker and not {"quote", "forecast", "reports"}.intersection(model)
    cases = model["cases"]
    base = cases["base"]
    assert cases["bear"]["values"]["today"]["price"] < base["values"]["today"]["price"]
    assert cases["bull"]["values"]["today"]["price"] > base["values"]["today"]["price"]
    grid = model["grid"]
    assert grid[1]["price"] > grid[4]["price"] > grid[7]["price"]
    assert grid[3]["price"] < grid[4]["price"] == base["values"]["today"]["price"] < grid[5]["price"]
    for case in cases.values():
        for leg, pv in zip(case["legs"], case["values"]["today"]["parts"], strict=True):
            t = leg["terms"]
            assert t["growth"] < min(t["rate"], t["roic"])
            assert abs(leg["terminal"]*(t["rate"]-t["growth"])-leg["next_fcff"]) < D(".000001")
            assert abs(pv["equity"]-pv["explicit"]-pv["terminal"]-pv["claims"]) < D(".000001")
            assert pv["claims"].quantize(D(".01")) == (pv["cash"]-t["debt"]+t["other"]).quantize(D(".01"))
            assert len(leg["rows"]) >= 12
            cash = t["cash"]
            for r in leg["rows"]:
                assert abs(cash-r["opening"]) < D(".000001")
                assert abs(r["fcff"]-(r["ebit"]-r["tax"]-r["net_investment"])) < D(".000001")
                cash += r["fcff"]-r["service"]
            assert abs(cash-leg["rows"][-1]["closing"]) < D(".000001")
    objective = base["values"]["today"]["price"]*D("1.10")
    rev = comparison._reverse(model, objective)
    cp = deepcopy(base)
    cp["legs"][0]["terms"]["margin"] = rev["required"]
    assert abs(price(cp, AS_OF)["price"]-objective) < D(".00001")


def test_reject_bad_calendar_claims_and_terms():
    raw = build()["cases"]["base"]["legs"][0]
    for key, wrong in (("rate", ".03"), ("shares", 0), ("roic", ".02"), ("facility", -1)):
        with pytest.raises(ValueError):
            operating(raw | {key: wrong})
    for bad in (raw["rows"][1:], raw["rows"][:11], list(reversed(raw["rows"]))):
        with pytest.raises(ValueError):
            operating(raw | {"rows": bad})
    with pytest.raises(ValueError, match="Unknown"):
        calculate("NOW")


def test_tesla_fleet_unit_economics_and_guidance():
    raw = build()
    b = raw["cases"]["base"]
    rows = b["legs"][0]["rows"]
    assert rows[0]["capex"]+13014 > 20000
    assert rows[1]["metrics"]["External vehicles, last quarter"] == 358023*D("1.06")
    core = raw["stresses"]["Core only, retain development"]["legs"][0]["rows"]
    assert core[0]["capex"] == rows[0]["capex"]
    for x, y in zip(rows[:41], core[:41], strict=True):
        metrics = x["metrics"]
        assert y["metrics"]["Network capex $m"] == 0
        assert metrics["Vehicle sales $m"] == y["metrics"]["Vehicle sales $m"]
        assert x["revenue"]-y["revenue"] == metrics["Network revenue $m"]
        assert x["ebit"]-y["ebit"] == metrics["Network EBIT $m"]
        assert x["capex"]-y["capex"] == metrics["Network capex $m"]
    assert rows[12]["metrics"]["Active fleet at end, thousands"] == 60
    assert not evaluate(raw["stresses"]["Scaled network at 30,000 paid miles"], "TSLA")["funded"]
    reverse = comparison._reverse(calculate("TSLA"), D("300"))
    assert reverse["implied_odds"] > 1


def test_distribution_retains_one_stake():
    c = calculate("FLEX")["cases"]["base"]
    for v in c["values"].values():
        x, y = v["parts"]
        assert abs(v["ex_parent"]-x["price"]-v["retained_value"]) < D(".0001")
        assert abs(v["price"]-v["ex_parent"]-v["distributed"]) < D(".0001")
        assert abs(v["price"]-(x["equity"]+y["equity"])/x["shares"]) < D(".0001")
    with pytest.raises(ValueError):
        price(c | {"ratio": 2}, AS_OF)


def _baseline():
    text = """We use 4 billion diluted shares.
| Slow | 20% | $100B × 4% | Break-even combined | 20× | $20 |
| Middle | 60% | $120B × 10% | 200,000 active cars × $10,000 = $2B | 30× | $105 |
| High | 20% | $200B × 10% | 1.5M cars × $20,000, plus $2B from Optimus | 40× | $520 |
A judgmental 50% probability. I assume 2 SpaceX shares per Tesla share.
Combining $1.5 trillion and $0.7 trillion weighted standalone assuming 12 billion pre-deal shares."""
    report = dict(report_id="fixture", model="example", as_of="2026-12-07", body=dict(
        targets=[dict(date="2029-12-07", usd=196)], report_markdown=text))
    issuer = dict(ticker="TSLA", quote=dict(close=250, ticker="TSLA", date=str(AS_OF), currency="USD"),
                  reports={"astra": report})
    return dict(issuers={"TSLA": issuer}, as_of=str(AS_OF), mode="reconstructed")


class Sections(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        assert tag not in ("script", "form", "iframe")
        if tag == "section":
            self.ids.append(dict(attrs)["id"])
        if tag == "a":
            self.links.append(dict(attrs)["href"])


def test_full_private_review_standalone_and_changed_source(monkeypatch, tmp_path):
    solo = portfolio_review.run(tmp_path, report=True)
    parser = Sections()
    parser.feed(Path(solo["review"]).read_text())
    assert tuple(parser.ids) == TICKERS
    for href in parser.links:
        if not href.startswith(("https://", "#")):
            assert (tmp_path/href).is_file()
    b = _baseline()
    n = b["issuers"]["TSLA"]
    r = n["reports"]["astra"]
    with pytest.raises(ValueError, match="changed"):
        comparison.compare(calculate("TSLA"), b)
    monkeypatch.setitem(comparison.PINNED["TSLA"], "astra", digest(r))
    sid = receipts.seal(tmp_path, "baseline", b)
    ids = portfolio_review.run(tmp_path, ["TSLA"], sid, report=True)
    assert ids == portfolio_review.run(tmp_path, ["TSLA"], sid, report=True)
    assert ids["TSLA"]["independent"] == solo["TSLA"]["independent"]
    comp = receipts.read(tmp_path, ids["TSLA"]["comparison"], kind="analyst-replay")
    a = comp["reports"]["astra"]
    assert D(a["weighted"]) == 171 and D(a["inputs"]["merger"]) == 220
    assert D(a["inputs"]["combined"]) == D("195.5")
    assert a["purchase_threshold"] is None
    assert D(a["independent"]) != D(solo["TSLA"]["values"]["base"])
    assert sum(D(x["change"]) for x in a["bridge"]).quantize(D(".01")) == (
        D(a["target"])-D(a["independent"])).quantize(D(".01"))
    assert "No eligible Opus" in Path(ids["review"]).read_text()
    n["quote"]["close"] = 500
    n["forecast"] = {"noise": "must not change valuation"}
    different = portfolio_review.run(tmp_path, ["TSLA"], receipts.seal(tmp_path, "baseline", b))
    assert ids["TSLA"]["independent"] == different["TSLA"]["independent"]
    assert ids["TSLA"]["comparison"] != different["TSLA"]["comparison"]
    n["quote"]["date"] = "2026-12-22"
    with pytest.raises(ValueError, match="matching"):
        comparison.compare(calculate("TSLA"), b)
    with pytest.raises(ValueError):
        replay("opus", r["body"])
