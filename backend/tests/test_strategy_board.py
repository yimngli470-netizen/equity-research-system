"""Live portfolio coverage must not change the registered paper comparison."""
import json

import pytest

from app.assessments import strategy_board as board
from app.models.portfolio import PortfolioPosition
from app.models.stock import Stock


def account(*equities):
    rows = [dict(session=day, equity=value, cash=value, gross_fraction=0.)
            for day, value in zip(["2026-12-17", "2026-12-18", "2026-12-21"], equities)]
    return dict(history=rows, positions={}, events=[], last_session=rows[-1]["session"])


def test_common_close_and_inherited_gain():
    books = {"010": account(100, 105, 126), "014": account(100, 95, 95)}
    periods = board.phase_results(books, "2026-12-18")
    assert periods[0]["returns"] == pytest.approx({"010": .05, "014": -.05})
    assert periods[1]["returns"] == pytest.approx({"010": .20, "014": 0})
    assert periods[0]["end"] == periods[1]["start"]
    assert board.phase_results({"010": account(100)}, None)[0]["returns"]["010"] is None


def test_unverified_phase_is_not_labeled_as_34(tmp_path, monkeypatch):
    monkeypatch.setattr(board, "ROOT", tmp_path)
    original = {"rules": {"universe": {"OLD": "XLK"}}}
    assert board.technical_coverage(original, [{"review": "2026-12-18"}], {}) is None
    with pytest.raises(ValueError):
        board.technical_coverage(original, [{"review": "2026-12-21"}], {})
    path = tmp_path / "technical-034"
    path.mkdir()
    (path / "manifest.json").write_text(json.dumps({"phase": "technical-034", "additions": {}}))
    with pytest.raises(ValueError):
        board.technical_coverage(original, [{"review": "2026-12-18"}], {})


@pytest.mark.asyncio
async def test_membership_changes_do_not_change_the_screen(db, client, monkeypatch):
    import app.api.reading as api
    for ticker in ("AAA", "BBB", "NEW"):
        db.add(Stock(ticker=ticker, name=ticker))
        # Both shares-only and weight-enabled portfolio schemas use ticker membership.
        by_weight = ticker == "BBB" and hasattr(PortfolioPosition, "estimated_weight")
        position = {"estimated_weight": .1} if by_weight else {"shares": 1}
        db.add(PortfolioPosition(ticker=ticker, **position))
    await db.commit()
    monkeypatch.setattr(api, "study_board", lambda: {"coverage": {"original": ["AAA"], "registered": ["AAA", "BBB"]}})
    result = (await client.get("/api/track-record/strategies")).json()["coverage"]
    assert (result["holdings"], result["original_covered"], result["covered"]) == (3, 1, 2)
    assert result["missing"] == ["NEW"] and result["registered"] == ["AAA", "BBB"]


def test_market_status_shows_only_final_verified_exclusions(tmp_path, monkeypatch):
    import hashlib
    monkeypatch.setattr(board, "ROOT", tmp_path)
    phase = tmp_path / "technical-034"
    phase.mkdir()
    policy = dict(parent=board.EXPANSION, first="2026-12-21", minimum_percent_each=90,
                  spacing_seconds=300, attempts=3)
    (phase / "data-policy.json").write_text(json.dumps(policy))
    monkeypatch.setattr(board, "DATA_POLICY", board.digest(policy))
    assert board.market_status(phase, "2026-12-18")["latest"] is None

    def receipt(day, recorded, final):
        folder = tmp_path / "forward-010" / ("days" if recorded else "attempts") / day
        folder.mkdir(parents=True)
        value = dict(amendment=board.DATA_POLICY, review=day, status=final["status"],
                     attempts=[dict(status="unavailable"), final])
        raw = json.dumps(value).encode()
        (folder / "market.json").write_bytes(raw)
        hashes = {"market.json": hashlib.sha256(raw).hexdigest()}
        if recorded:
            (folder / "seal.json").write_text(json.dumps(dict(hashes=hashes)))
        else:
            (phase / "unavailable").mkdir()
            (phase / "unavailable" / (day + ".json")).write_text(json.dumps(hashes))
        return folder

    receipt("2026-12-21", True, dict(status="partial", stocks=33, context=13, missing=["ASML"]))
    view = board.market_status(phase, "2026-12-21")["latest"]
    assert view["missing"] == ["ASML"] and view["stocks"] == 33 and view["attempts"] == 2
    failed = receipt("2026-12-22", False, dict(status="blocked", required_missing=["SPY"]))
    view = board.market_status(phase, "2026-12-21")["latest"]
    assert view["review"] == "2026-12-22" and view["required_missing"] == ["SPY"]
    (failed / "market.json").write_text("{}")
    with pytest.raises(ValueError):
        board.market_status(phase, "2026-12-21")
