"""Public issuer-only tests for the contingent two-business Flex package."""
from datetime import date
from decimal import Decimal as D

import pytest

from app.valuation_model.pilot.issuers import flex_independent as flex


def test_historical_ties_and_one_entitlement_per_parent_share():
    parent, child = flex._bases()
    assert (parent["sales"]+4710, parent["ebit"]+374) == (16419, 806)
    assert (child["sales"], child["ebit"]) == (5185, 358)
    assert parent["wc"]+1115 == 20174-3083-15049
    assert child["wc"] == 1063
    model = flex.build()
    assert model["ticker"] == "FLEX"
    base = model["cases"]["base"]
    p, a = base["legs"]
    assert p["cash"]+a["cash"]+750+350 == 3083+160-88
    assert p["debt"] == 5232
    assert a["debt"] == 2400+2000+32
    assert p["other"] == a["other"] == 0  # no retained block added inside the legs
    assert base["ratio"] == 1 and base["retained"] == D(".12")
    assert abs(a["shares"]*(1-base["retained"])-p["shares"]) < D("1e-18")
    assert p["annual_service"] == 5232*D(".049")*D(".76")
    assert a["annual_service"] == 136*D(".77")+120
    assert sum(leg["rows"][0]["revenue"] for leg in base["legs"]) == 9020
    assert 16419+sum(q["revenue"] for leg in base["legs"] for q in leg["rows"][:2]) == 35400
    assert sum(q["other"] for leg in base["legs"] for q in leg["rows"]) == 100


def test_business_lines_and_steady_state_funding():
    result = flex.build()
    for case in [*result["cases"].values(), *result["stresses"].values()]:
        for i, leg in enumerate(case["legs"]):
            rows = leg["rows"]
            assert len(rows) == 19
            assert [rows[n]["end"] for n in (0, 11, 18)] == ["2026-12-31", "2029-09-30", "2036-09-30"]
            assert all(r["capex"] > 0 for r in rows)
            for row in rows[:12]:
                line = row["metrics"]
                left, right = (("ITS $m", "RMS $m"), ("Cloud and cooling $m", "Power incl EPC $m"))[i]
                assert line[left]+line[right] == row["revenue"]
                assert line["Stock pay in costs $m"] == row["revenue"]*(D(".0055"), D(".007"))[i]
            for row in rows[12:]:
                net = row["capex"]-row["da"]+row["wc"]
                assert abs(net-row["metrics"]["Reinvestment $m"]) < D("1e-12")
            last = rows[-1]
            assert abs(last["ebit"]/last["revenue"]-leg["margin"]) < D("1e-15")
            assert abs(last["metrics"]["Reinvestment $m"] -
                       (last["ebit"]-last["tax"])*leg["growth"]/leg["roic"]) < D("1e-12")


def test_loss_and_funding_stresses_are_separate():
    result = flex.build()
    p, a = result["cases"]["base"]["legs"]
    loss, wc, block, claim, early, *_ = result["stresses"].values()
    assert loss["legs"][0] == p
    for i, (original, smaller) in enumerate(zip(a["rows"], loss["legs"][1]["rows"], strict=True)):
        if not i:
            assert smaller == original
        else:
            assert smaller["revenue"] < original["revenue"]
    for i in range(1, 5):
        assert loss["legs"][1]["rows"][i]["revenue"] == a["rows"][i]["revenue"]*D(".77")
    assert wc["legs"][1]["rows"][1]["wc"] > a["rows"][1]["wc"]
    assert block["retained_haircut"] == D(".2") and block["legs"] == [p, a]
    assert claim["legs"][1]["debt"] == a["debt"]+500
    assert claim["legs"][1]["shares"] == a["shares"]
    assert early["legs"][1]["rows"][12]["capex"] > a["rows"][12]["capex"]
    assert early["legs"][1]["rows"][-1] == a["rows"][-1]


def test_changed_event_terms_or_elapsed_ex_date_require_confirmation(monkeypatch):
    assert flex.flex_check(flex.DAY, flex.DAY, date(2027, 1, 4))["status"] == "unavailable"
    original = flex.flex_terms
    monkeypatch.setattr(flex, "flex_terms", lambda day: original(day) | {"child_per_entitled_share": 2})
    with pytest.raises(ValueError, match="distribution"):
        flex.build()
    monkeypatch.setattr(flex, "flex_terms", original)
    monkeypatch.setattr(flex, "DAY", date(2027, 1, 4))
    with pytest.raises(ValueError, match="distribution"):
        flex.build()

def test_axm_calendar_outlook_and_working_capital_call():
    data = flex.build()
    p, a = data["cases"]["base"]["legs"]
    guide = data["stresses"]["Axiom CY27 operating guide midpoints"]
    delay = data["stresses"]["Axiom guide plus ten extra working capital days"]
    assert guide["legs"][0] == delay["legs"][0] == p
    assert sum(q["revenue"] for q in a["rows"][1:5]) == D("15703.5")
    child = guide["legs"][1]
    assert child["shares"] == a["shares"] and child["debt"] == a["debt"]
    rows = child["rows"][1:5]
    assert rows[0]["revenue"] == a["rows"][1]["revenue"]
    assert sum(q["metrics"]["Cloud and cooling $m"] for q in rows) == 14350
    assert sum(q["metrics"]["Power incl EPC $m"] for q in rows) == 6150
    assert sum(q["capex"] for q in rows) == 1230
    assert sum(q["da"] for q in rows) == 450+118
    assert sum(q["ebit"] for q in rows) == D("2020")
    delayed = delay["legs"][1]["rows"][1:5]
    assert sum(q["wc"] for q in delayed) > sum(q["wc"] for q in rows)
    assert sum(q["ebit"] for q in rows) == sum(q["ebit"] for q in delayed)
