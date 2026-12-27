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


class RedisSettings(BaseSettings):
    url: str | None = None
    socket_timeout_seconds: float = 1.0
    connect_timeout_seconds: float = 1.0


class CacheSettings(BaseSettings):
    enabled: bool = True
    course_ttl_seconds: int = 300
    list_ttl_seconds: int = 60


class RateLimitSettings(BaseSettings):
    enabled: bool = True
    requests: int = 60
    window_seconds: int = 60


class TaskSettings(BaseSettings):
    broker_url: str | None = None
    max_retries: int = 3
    retry_delay_seconds: float = 1.0


@final
class Settings(BaseSettings):
    app: AppSettings = AppSettings()
    checker: ExternalCheckerSettings = ExternalCheckerSettings()
    webhook: WebhookSettings = Field(default_factory=WebhookSettings)
    database: DatabaseSettings = DatabaseSettings()
    redis: RedisSettings = RedisSettings()
    cache: CacheSettings = CacheSettings()
    rate_limit: RateLimitSettings = RateLimitSettings()
    tasks: TaskSettings = TaskSettings()

    model_config = SettingsConfigDict(
        extra="allow",
        env_file=".env",
        env_nested_delimiter="__",
        env_file_encoding="utf-8",
    )


@functools.lru_cache
def get_settings() -> Settings:
    return Settings()
