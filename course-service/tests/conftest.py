from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.core.config import Settings, get_settings
from src.infrastructure.in_memory import default_store
from src.web.app import create_app
from src.web.lifespans import lifespan_app
from src.web.routers import all_routers

ADMIN_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiIwIiwicm9sZSI6ImFkbWluIiwiZXhwIjoxODkzNDU2MDAwfQ."
    "jWyrSqjdr8OYzDDrWzv3uIQBwb1Uvq4EhTNy_LVRWhg"
)
PROFESSOR_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiIxIiwicm9sZSI6InByb2Zlc3NvciIsImV4cCI6MTg5MzQ1NjAwMH0."
    "-opOiqbXHhPHoHw3fDEjpmsnfS5uiy0nbKYAB9gO8No"
)
STUDENT_TOKEN = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJzdWIiOiIxMCIsInJvbGUiOiJzdHVkZW50IiwiZXhwIjoxODkzNDU2MDAwfQ."
    "p8UBI2LDWAvuueHBk9kO77q2dDBEkx2DFtmumbd2UEE"
)


@pytest.fixture(autouse=True)
def clean_storage() -> Iterator[None]:
    default_store.reset()
    yield
    default_store.reset()


@pytest.fixture
def settings() -> Settings:
    return get_settings()


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings, all_routers, lifespan=lifespan_app)


@pytest.fixture
def app_client(app: FastAPI) -> TestClient:
    return TestClient(app)
