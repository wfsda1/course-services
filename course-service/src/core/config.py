import functools
from typing import final

from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    title: str = "Course service title"
    description: str = "Course service description"
    summary: str = "Course service summary"
    version: str = "0.1.0"


class ExternalCheckerSettings(BaseSettings):
    timeout_seconds: float = 2.0
    max_concurrency: int = 2
    simulated_delay_seconds: float = 0.05


class DatabaseSettings(BaseSettings):
    url: str = "sqlite+aiosqlite:///./course_service.db"
    echo: bool = False


@final
class Settings(BaseSettings):
    app: AppSettings = AppSettings()
    checker: ExternalCheckerSettings = ExternalCheckerSettings()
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
