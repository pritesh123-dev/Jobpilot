"""Runtime configuration, loaded from environment / .env."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", env_prefix="JOBPILOT_", extra="ignore"
    )

    # --- storage ---
    data_dir: Path = ROOT / "data"
    db_url: str = ""

    # --- config files ---
    profile_path: Path = ROOT / "config" / "profile.yaml"
    sources_path: Path = ROOT / "config" / "sources.yaml"

    # --- LLM ---
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    model: str = "claude-opus-5"
    score_effort: str = "low"
    tailor_effort: str = "medium"
    llm_enabled: bool = True

    # --- pipeline thresholds ---
    auto_apply_threshold: int = 80
    review_threshold: int = 60
    max_applications_per_day: int = 25
    max_applications_per_company_per_week: int = 2

    # --- scheduling (cron-ish, local time) ---
    discover_interval_minutes: int = 60
    apply_interval_minutes: int = 30
    refresh_hour: int = 9  # daily profile/resume refresh
    refresh_minute: int = 15

    # --- browser ---
    headless: bool = True
    browser_state_dir: Path = ROOT / "data" / "browser"
    slow_mo_ms: int = 120
    nav_timeout_ms: int = 45_000

    # --- review UI ---
    web_host: str = "127.0.0.1"
    web_port: int = 8787

    # --- notifications ---
    notify_desktop: bool = True
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    @property
    def database_url(self) -> str:
        if self.db_url:
            return self.db_url
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite+pysqlite:///{self.data_dir / 'jobpilot.db'}"

    @property
    def artifacts_dir(self) -> Path:
        p = self.data_dir / "artifacts"
        p.mkdir(parents=True, exist_ok=True)
        return p


settings = Settings()
