from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Everything comes from the environment (or .env), checked once at start-up."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    bot_token: str = ""
    database_url: str = "sqlite+aiosqlite:///data/pagewatch.db"
    log_level: str = "INFO"

    # The admin API only starts when a token is set.
    admin_token: str = ""
    api_host: str = "0.0.0.0"
    api_port: int = 8080

    # Each chat may watch this many pages; keeps one person from loading the checker.
    max_watches_per_chat: int = Field(default=20, ge=1, le=500)
    # Shortest interval a user may ask for, in minutes.
    min_interval_minutes: int = Field(default=15, ge=1)
    default_interval_minutes: int = Field(default=60, ge=1)
    # Pages fetched at the same time; the HTTP client still spaces requests per site.
    check_concurrency: int = Field(default=5, ge=1, le=50)


@lru_cache
def get_settings() -> Settings:
    return Settings()
