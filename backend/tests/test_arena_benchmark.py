"""The optional House scoreboard cannot change a manager's record or expose signals."""
from copy import deepcopy
from unittest.mock import patch

import pytest

from app.assessments import arena
from app.timing import api
from app.timing.benchmark import comparison


def inputs():
    dates = ["2026-12-17", "2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"]
    data = dict(phase="running", dates=dates, head="arena",
                books=dict(astra=dict(curve=[0., .25, .5, .125, 1.]),
                           opus=dict(curve=[0., 0., -.05, .02, -.5])),
                managers={"astra":{"current":{"equity":10}}})
    timing = dict(verified=True, head="house", first=dates[2], through=dates[3], policy=dict(cash=100000),
                  curve=[dict(day=dates[2], A=102000, B=100000), dict(day=dates[3], A=99000, B=100000)],
                  events=[dict(event="fill", book="A", day=dates[2])],
                  statuses={"PRIVATE":"buy"}, waiting={"PRIVATE":{}})
    return data, timing


def test_rebase_without_earlier_gains_or_later_prices():
    data, house = inputs()
    original = deepcopy((data, house))
    with patch.object(api, "projection", return_value=house), patch.object(arena, "view", return_value=data):
        result = api.arena_house()
    assert result["status"] == "ready"
    assert result["dates"] == data["dates"][1:4]
    scores = result["books"]
    assert set(scores) == {"astra", "opus", "house", "timed"}
    assert scores["astra"]["curve"] == pytest.approx([0., .2, -.1])
    assert scores["astra"]["drawdown"] == pytest.approx(.25)
    assert scores["house"]["returns"] == pytest.approx(-.01)
    assert scores["timed"]["cash_only"] and scores["timed"]["returns"] == 0
    assert (data, house) == original
    assert "PRIVATE" not in str(result)


def test_missing_or_mismatched_closes_never_score_as_flat():
    data, house = inputs()
    house["curve"].pop(0)
    with pytest.raises(ValueError, match="Missing common"):
        comparison(data, house)
    data, house = inputs()
    data["dates"].pop(2)
    with pytest.raises(ValueError, match="Missing common"):
        comparison(data, house)
    data, house = inputs()
    house["curve"][0]["A"] = float("nan")
    with pytest.raises(ValueError):
        comparison(data, house)
    data, house = inputs()
    data["books"]["astra"]["curve"].pop()
    with pytest.raises(ValueError):
        comparison(data, house)


def test_one_blocked_manager_is_omitted_and_house_can_be_ahead():
    data, house = inputs()
    data["portfolios"] = {"opus":{"blocked":True}}
    data["dates"] = data["dates"][:3]
    for item in data["books"].values():
        item["curve"] = item["curve"][:3]
    result = comparison(data, house)
    assert result["dates"] == ["2026-12-18", "2026-12-21"]
    assert set(result["books"]) == {"house", "timed", "astra"}
    assert result["books"]["house"]["returns"] == pytest.approx(.02)


def test_benchmark_outages_do_not_reach_the_manager_feed():
    with patch.object(arena, "view") as feed:
        with patch.object(api, "projection", side_effect=ValueError("private")):
            assert api.arena_house() == {"status":"unavailable"}
        for status in ("unregistered", "in_progress"):
            with patch.object(api, "projection", return_value=dict(verified=False, status=status)):
                assert api.arena_house() == {"status":status}
        feed.assert_not_called()
