"""Pacific release boundary, model-aware caches and worker replay. No provider calls."""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from app import config
from app.agents.debate import DebateAgent
from app.agents.news_agent import NewsAgent
from app.agents.transcript_summarizer import _call_summarizer
from app.assessments import history, worker
from app.forecast import assumptions, engine as forecast
from app.models.stock import Stock

AFTER = datetime(2026, 12, 24, 8, tzinfo=timezone.utc)
BEFORE = AFTER - timedelta(microseconds=1)


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(config.settings, "opus_override", None)
    monkeypatch.setattr(config.settings, "sonnet_override", None)
    monkeypatch.setattr(config, "_now", lambda: BEFORE)

    def advance():
        monkeypatch.setattr(config, "_now", lambda: AFTER)

    return advance


def test_live_models_and_explicit_overrides(clock, monkeypatch):
    client = Mock()
    client.messages.create.return_value.content = [Mock(text="{}")]
    monkeypatch.setattr(assumptions, "make_llm_client", lambda: client)
    for opus, sonnet in [("claude-opus-5", "claude-sonnet-5"), ("claude-opus-5-6", "claude-sonnet-5-6")]:
        assumptions._call_llm("test", "test")
        assert client.messages.create.call_args.kwargs["model"] == opus
        _call_summarizer(client, "test", "ABC", 2026, 3)
        assert client.messages.create.call_args.kwargs["model"] == sonnet
        clock()
    monkeypatch.setenv("OPUS_MODEL", "claude-opus-5")
    monkeypatch.setenv("SONNET_MODEL", "custom-sonnet")
    pinned = config.Settings(_env_file=None)
    assert (pinned.opus_model, pinned.sonnet_model) == ("claude-opus-5", "custom-sonnet")
    assert config.Settings(opus_model="custom-opus").opus_model == "custom-opus"
    with pytest.raises(ValueError, match="timezone-aware"):
        config.settings.claude_model("opus", AFTER.replace(tzinfo=None))


async def test_in_flight_company_keeps_assigned_release_across_midnight(clock):
    async with config.pin_claude_models():
        clock()
        # The House worker dispatches calls through asyncio.to_thread.
        assert await asyncio.to_thread(lambda: config.settings.opus_model) == "claude-opus-5"
        assert config.settings.sonnet_model == "claude-sonnet-5"
    assert config.settings.opus_model == "claude-opus-5-6"
    assert config.settings.sonnet_model == "claude-sonnet-5-6"


async def test_changed_models_miss_forecast_agent_and_debate_caches(db, clock):
    db.add(Stock(ticker="ABC", name="ABC"))
    await db.commit()
    news, debate = object.__new__(NewsAgent), object.__new__(DebateAgent)
    old_forecast = await forecast._fingerprint(db, "ABC")
    old_news = await news._full_fingerprint(db, "ABC")
    old_pair = await debate._full_fingerprint(db, "ABC")
    await news._save_report(db, "ABC", {"summary": "Prior"}, old_news)
    for side in ("bull", "bear"):
        await debate._save_report_as(db, "ABC", side, {"summary": side}, old_pair)
    assert await news._get_cached(db, "ABC")
    assert await debate._cached_pair(db, "ABC")
    assert await news._get_smart_cached(db, "ABC", old_news)
    assert await debate._smart_cached_pair(db, "ABC", old_pair)
    clock()
    assert await forecast._fingerprint(db, "ABC") == {**old_forecast, "claude_model": config.OPUS_56}
    new_news = await news._full_fingerprint(db, "ABC")
    new_pair = await debate._full_fingerprint(db, "ABC")
    assert new_news == {**old_news, "claude_model": config.SONNET_56}
    assert new_pair == {**old_pair, "claude_model": config.OPUS_56}
    assert await news._get_cached(db, "ABC") is None
    assert await debate._cached_pair(db, "ABC") is None
    assert await news._get_smart_cached(db, "ABC", new_news) is None
    assert await debate._smart_cached_pair(db, "ABC", new_pair) is None


async def test_worker_replays_registration_time_even_when_exchange_date_is_identical(db, engine, clock, monkeypatch):
    db.add(Stock(ticker="ABC", name="ABC"))
    await db.commit()
    monkeypatch.setattr(history, "utcnow", lambda: BEFORE)
    first = await history.begin_run(db, "ABC", uuid4())
    monkeypatch.setattr(history, "utcnow", lambda: AFTER)
    second = await history.begin_run(db, "ABC", uuid4(), origin="batch_pipeline")
    await db.commit()
    assert first.as_of == second.as_of
    clock()
    jobs = {}

    async def collect(job):
        jobs[job["run_id"]] = job["model"]
        return True

    monkeypatch.setattr(worker, "async_session", async_sessionmaker(engine, expire_on_commit=False))
    monkeypatch.setattr(worker, "collect_and_save", collect)
    assert await worker.process_next("opus", limit=2)
    assert jobs == {first.id: "claude-opus-5", second.id: "claude-opus-5-6"}
