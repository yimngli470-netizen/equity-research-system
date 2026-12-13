"""Publication boundary, present vs future earnings, and saved valuation diagnostics."""
from datetime import date
from types import SimpleNamespace

import pytest

from app.decision.engine import investment_view
from app.decision.presentation import house_view
from app.forecast.model import ScenarioPath, aggregate, compile_scenario
from app.forecast.near_term import VERSION, bands, quarter_bridge
from app.reconciliation.audit import Audit
from app.reconciliation.coverage import coverage
from app.reconciliation.forecast import compiled
from app.valuation_model.review import check_review

NOW = date(2026, 5, 1)
TEXT = "Q2 FY2026 guidance GAAP Non-GAAP Diluted earnings per share $1.95 to $2.05 $3.15 to $3.25"
DOC = dict(source="issuer", source_id="G1", date="2026-04-22", passages={"P2": TEXT})
PRIOR = "Q1 FY2026"


def decision(target, leaning="bull"):
    signal, _, reason = investment_view("BUY", [], {"leaning": leaning, "conviction": .9}, "high", target)
    return house_view(signal, leaning, reason)


@pytest.mark.parametrize("leaning", ["bull", "strong_bull"])
def test_buy_needs_approved_reconciling_upside(leaning):
    ready = {"status": "ready", "reconciliation": {"measures": {"weighted_target": 120}}}
    target = dict(method=ready, price_at=100, price_target=120, upside=.2)
    assert decision(target, leaning)["entry"] == "Eligible"
    for bad in (None, {}, dict(target, method={"status": "ready"}),
                dict(target, method=dict(ready, status="review_required")),
                dict(target, price_target=122), dict(target, price_at=0),
                dict(target, upside=.1), dict(target, price_at=float("nan"))):
        assert decision(bad, leaning) == dict(review="valuation", entry="Deferred",
                                                label="Needs review", ownership="Positive")
    for price in (120, 150):
        wait = decision(dict(target, price_at=price, upside=120/price - 1), leaning)
        assert wait["entry"] == "Wait" and wait["label"] == "Hold"


def test_current_view_rechecks_an_earlier_entry_without_changing_history():
    from app.decision.current import current_view
    reason = "Investment view (1–3 years). Cash flows support growth."
    target = dict(as_of=str(NOW), price_target=120, price_at=100, upside=.2,
                  method={"status":"ready", "reconciliation":{"measures":{"weighted_target":120}}})
    assert current_view("BUY", "bull", reason, NOW, target)["entry"] == "Eligible"
    for missing in (None, dict(target, as_of="2026-04-01"), dict(target, method={"status":"unavailable"})):
        assert current_view("BUY", "bull", reason, NOW, missing)["review"] == "valuation"
    assert house_view("BUY", "bull", reason)["entry"] == "Eligible"


def test_period_basis_and_freshness():
    found = bands(PRIOR, [DOC], NOW)
    assert found["eps"]["high"] == 2.05
    assert not bands("Q2 FY2026", [DOC], NOW)
    assert not bands(PRIOR, [DOC], date(2026, 4, 20))
    for s in ("Q2 FY2026 guidance Non-GAAP diluted EPS $4 to $5",
              "Q2 FY2026 guidance adjusted EPS $4 to $5",
              "Q2 FY2026 results. Full-year guidance GAAP EPS $4 to $5",
              "Q2 FY2026 guidance for revenue. GAAP net income and adjusted diluted EPS $4 to $5",
              "Q2 FY2026 GAAP diluted EPS $4 to $5",
              "Q2 FY2026 guidance CAD GAAP EPS $4 to $5",
              "Q2 FY2026 guidance GAAP diluted EPS $4 to $5. Previous guidance $3 to $4."):
        assert not bands(PRIOR, [dict(DOC, passages={"P2": s})], NOW)
    new = dict(DOC, passages={"P1": "Q2 FY2026 outlook GAAP EPS $2.40 to $2.60"})
    assert not bands(PRIOR, [DOC, new], NOW)
    assert bands(PRIOR, [DOC, dict(new, date="2026-04-24")], NOW)["eps"]["low"] == 2.4
    stop = dict(DOC, date="2026-04-25", passages={"P7":"The company withdraws earnings guidance."})
    assert not bands(PRIOR, [DOC, stop], NOW)


def test_bridge_isolated_to_first_quarter_and_replayed():
    documents = bands(PRIOR, [DOC], NOW)
    raw = dict(net_factor=.8, share_change_qoq=0, revenue_yoy_path=[0.]*12, operating_margin_path=[.25]*12)
    path = ScenarioPath.from_llm(raw, {})
    history = [dict(end=d, shares=100, revenue=1200, period=PRIOR) for d in
               ("2025-06-30", "2025-09-30", "2025-12-31", "2026-03-31")]
    inputs = dict(drivers=history, medians={}, fingerprint={"quarter_policy": VERSION})
    def case(name):
        bridge = quarter_bridge(name, path, raw, 1200, 100, documents)
        qs = compile_scenario(path, [1200]*4, date(2026,3,31), 100, next_quarter_factor=bridge["factor"])
        return dict(quarters=qs, **aggregate(qs), quarter_bridge=bridge, net_factor=.8, share_change_qoq=0)
    projections = {n:case(n) for n in ("bear", "base", "bull")}
    base = projections["base"]
    assert base["quarter_bridge"]["basis"] == "issuer_gaap_midpoint"
    assert base["quarters"][0]["eps"] == 2
    assert base["quarters"][1:] == projections["bull"]["quarters"][1:]
    assert projections["bear"]["quarters"][0]["eps"] == 2.4
    f = SimpleNamespace(as_of=NOW, projections=projections, base_next_q_eps=2, base_ntm_eps=9.2,
        base_ntm_revenue=4800, assumptions=dict(scenarios={n:raw for n in projections}, quarter_guidance=documents))
    audit = Audit()
    compiled(audit, f, inputs)
    assert not audit.findings
    base["quarter_bridge"]["factor"] = .5
    base["quarters"][1]["eps"] = 2
    compiled(audit, f, inputs)
    assert {"quarter_bridge", "projection_math"} <= {i["code"] for i in audit.findings}


def test_near_term_assumption_and_explicit_disagreement_require_evidence():
    path = ScenarioPath.from_llm({"operating_margin_path": [.25]*12, "net_factor": .8}, {})
    guidance = bands(PRIOR, [DOC], NOW)
    with pytest.raises(ValueError):
        quarter_bridge("base", path, {"next_quarter_net_factor": .75}, 1200, 100, guidance)
    raw = dict(next_quarter_net_factor=.75, next_quarter_basis="Tax reversal",
               guidance_departures=dict(eps=dict(source_id="G1", passage_id="P2", reason="New tax credit.")))
    bridge = quarter_bridge("base", path, raw, 1200, 100, guidance)
    assert bridge["eps"] == 2.25 and bridge["normalized_factor"] == .8
    raw["guidance_departures"]["eps"]["passage_id"] = "P3"
    assert quarter_bridge("base", path, raw, 1200, 100, guidance)["eps"] == 2
    cases = {n: dict(reason="OK", target=p, implied_forward_pe=12) for n,p in
             (("base",120),("bear",90),("bull",150))}
    packet = {"cases":cases, "next_quarter":bridge}
    judge = dict(scenario_review=dict(status="accepted", cases=cases, reconciliation="Supportable."),
                 scenario_probabilities=dict(bear=.2, base=.6, bull=.2))
    assert "intentional departure" in check_review(judge, packet)
    judge["scenario_review"]["guidance_exceptions"] = {"eps":"Credit became effective after guidance."}
    assert check_review(judge, packet) is None
    bridge["unresolved"] = ["revenue"]
    assert "revenue" in check_review(judge, packet)


def test_coverage_distinguishes_a_challenged_range_from_no_forecast():
    facts = {"financials":[{"period_end_date":"2026-03-31"}],
             "issuer_disclosures":[{"kind":"earnings_release","period_end":"2026-06-30"}]}
    assert coverage(facts, {"method":{"status":"unavailable"}}, {})["category"] == "stale statements"
    value = dict(price_at=200, method=dict(status="review_required", issues=["Judge challenged the range."]),
                 scenarios={n:dict(blended=p, w_dcf=1) for n,p in (("base",120),("bear",90),("bull",150))})
    result = coverage(facts, value, {"scenario_review":{"status":"challenged"}})
    assert result["category"] == "challenged" and result["dcf_only"]
    assert result["maximum_upside"] == -.25
