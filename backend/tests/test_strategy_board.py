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
