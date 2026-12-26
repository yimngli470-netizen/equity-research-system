import os
from contextlib import asynccontextmanager
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import Field

from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

# Per-env, NON-secret config lives in backend/config/<app_env>.yaml (committed). Secrets
# (ANTHROPIC_API_KEY, CLAUDE_CODE_OAUTH_TOKEN) stay in .env / env vars, never in the YAML.
_CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"


OPUS_56 = "claude-opus-5-6"
SONNET_56 = "claude-sonnet-5-6"
_LEGACY = {"opus": "claude-opus-5", "sonnet": "claude-sonnet-5"}
_PACIFIC = ZoneInfo("America/Los_Angeles")
_CUTOVER = datetime(2026, 12, 24, tzinfo=_PACIFIC)
_run_started = ContextVar[datetime | None]("claude_run_started", default=None)


def _now() -> datetime:
    return datetime.now(_PACIFIC)


@asynccontextmanager
async def pin_claude_models():
    """Keep the agent calls and cache keys for one company on the same release across midnight."""
    token = _run_started.set(_run_started.get() or _now())
    try:
        yield
    finally:
        _run_started.reset(token)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://researcher:changeme_local_dev@db:5432/equity_research"
    redis_url: str = "redis://redis:6379/0"
    anthropic_api_key: str = ""
    news_api_key: str = ""
    fmp_api_key: str = ""
    env: str = "development"
    log_level: str = "INFO"
    # SQL echo — logs EVERY statement with bound params (huge lines that flood docker logs). Off by
    # default; set DB_ECHO=true only when debugging SQL.
    db_echo: bool = False
    # Optional, absolute path to the sealed December pilot baseline outside Git.
    independent_valuation_baseline: Path | None = None

    # ── Environment & LLM backend ────────────────────────────────────────────────────────────────
    # app_env selects which config/<app_env>.yaml is layered in: "dev" (local docker, DEFAULT) or
    # "prod" (servers — MUST set APP_ENV=prod). The two envs differ in how they reach Claude:
    #   llm_backend="api"         → Anthropic SDK billed to ANTHROPIC_API_KEY (prod).
    #   llm_backend="claude_code" → route every completion through the `claude` CLI using
    #                               CLAUDE_CODE_OAUTH_TOKEN, billed to your Max/Pro SUBSCRIPTION
    #                               (dev only; shares your 5-hour interactive rate limits).
    # Both are read through the single factory in app/llm/client.py — see make_llm_client().
    app_env: str = "dev"
    llm_backend: str = "claude_code"
    claude_code_oauth_token: str = ""

    # LLM model selection — TWO tiers, set in ONE place (override per-env via OPUS_MODEL / SONNET_MODEL
    # in .env, no code change). Anthropic retires dated snapshots periodically (a retired id returns
    # 404 not_found_error and every agent fails), so keep these current — see the latest ids in
    # CLAUDE.md / the claude-api skill. opus = deep analysis (agents, judge, forecast); sonnet = fast
    # tasks (news, summaries, archetype, KPI, IR repair, grading).
    opus_override: str | None = Field(None, validation_alias="opus_model")
    sonnet_override: str | None = Field(None, validation_alias="sonnet_model")

    def claude_model(self, tier: str, at: datetime | None = None) -> str:
        """Resolve at use time so the API and workers can stay running across the cutover."""
        at = at or _run_started.get() or _now()
        if at.utcoffset() is None:
            raise ValueError("Claude model selection requires a timezone-aware timestamp")
        if tier == "opus":
            return self.opus_override or (OPUS_56 if at >= _CUTOVER else _LEGACY[tier])
        if tier == "sonnet":
            return self.sonnet_override or (SONNET_56 if at >= _CUTOVER else _LEGACY[tier])
        raise ValueError(f"Unknown Claude tier {tier!r}")

    @property
    def opus_model(self) -> str:
        return self.claude_model("opus")

    @property
    def sonnet_model(self) -> str:
        return self.claude_model("sonnet")

    def claude_cache_key(self, tier: str) -> str | None:
        # Existing 5.0 fingerprints have no model field. Keep them valid only for that release.
        model = self.claude_model(tier)
        return None if model == _LEGACY[tier] else model

    # ── Daily data refresh ───────────────────────────────────────────────────────────────────────
    # The ONE scheduled job. It calls ingest_ticker(data_only=True), which skips every LLM step —
    # so it costs $0 in tokens and never touches your 5-hour subscription limit. Its only purpose
    # is to keep filings/prices current so post-earnings staleness can be DETECTED; running the
    # analysis stays a manual click (see ingestion/daily_job.py and earnings_watch.py).
    # Set DAILY_DATA_JOB=false to turn it off entirely.
    discovery_enabled: bool = True
    daily_data_job: bool = True
    daily_data_job_hour: int = 7
    daily_data_job_timezone: str = "America/New_York"

    @property
    def llm_configured(self) -> bool:
        """Whether the ACTIVE backend has the credential it needs. Use this to gate optional LLM
        steps — not `anthropic_api_key`, which is empty in dev (the subscription path uses
        CLAUDE_CODE_OAUTH_TOKEN instead, so an api-key check would wrongly skip every LLM call)."""
        if self.llm_backend == "claude_code":
            return bool(self.claude_code_oauth_token)
        return bool(self.anthropic_api_key)

    # Sync database URL for Alembic (replaces asyncpg with psycopg2)
    @property
    def database_url_sync(self) -> str:
        return self.database_url.replace("+asyncpg", "+psycopg2")

    @classmethod
    def settings_customise_sources(
        cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings
    ):
        """Layer config/<APP_ENV>.yaml in BELOW env vars (so env/.env still override). The YAML file
        is picked from the APP_ENV env var directly (read before the model is built)."""
        env_name = os.environ.get("APP_ENV", cls.model_fields["app_env"].default)
        yaml_file = _CONFIG_DIR / f"{env_name}.yaml"
        sources = [init_settings, env_settings, dotenv_settings]
        if yaml_file.is_file():
            sources.append(YamlConfigSettingsSource(settings_cls, yaml_file=yaml_file))
        sources.append(file_secret_settings)
        return tuple(sources)


settings = Settings()
