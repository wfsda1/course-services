import functools
from typing import final

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    title: str = "Course service title"
    description: str = "Course service description"
    summary: str = "Course service summary"
    version: str = "0.1.0"


class ExternalCheckerSettings(BaseSettings):
    base_url: str | None = None
    timeout_seconds: float = 2.0
    max_retries: int = 2
    retry_backoff_seconds: float = 0.1
    max_retry_after_seconds: float = 5.0
    max_concurrency: int = 2
    cb_failure_threshold: int = 3
    cb_recovery_seconds: float = 10.0
    simulated_delay_seconds: float = 0.05


class WebhookSettings(BaseSettings):
    secret: str = Field(default="", min_length=1, validate_default=True)
    max_age_seconds: int = 300


class DatabaseSettings(BaseSettings):
    url: str = "sqlite+aiosqlite:///./course_service.db"
    echo: bool = False


@final
class Settings(BaseSettings):
    app: AppSettings = AppSettings()
    checker: ExternalCheckerSettings = ExternalCheckerSettings()
    webhook: WebhookSettings = Field(default_factory=WebhookSettings)
    database: DatabaseSettings = DatabaseSettings()

    model_config = SettingsConfigDict(
        extra="allow",
        env_file=".env",
        env_nested_delimiter="__",
        env_file_encoding="utf-8",
    )


@functools.lru_cache
def get_settings() -> Settings:
    return Settings()
