from datetime import date

import pytest
from fastapi.testclient import TestClient

from agents.graph import build_graph
import services.chat_service as chat_module
import services.hotel_recommendations as hotel_api
import services.place_recommendations as places_api
from core.config import Settings, get_settings
from main import create_app
from services.chat_service import ChatService
from tests.fakes import CHAT, FakeLLM

TODAY = date(2026, 11, 21)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    # a developer's own .env must never reach the tests, or they could call paid APIs
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for name in ("LITEAPI_KEY", "GEOAPIFY_API_KEY", "API_ACCESS_KEY", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    hotel_api._details_cache.clear()
    monkeypatch.setattr(hotel_api, "RETRY_DELAY", 0)
    monkeypatch.setattr(hotel_api, "RATE_LIMIT_DELAY", 0)
    monkeypatch.setattr(chat_module, "EMPTY_SEARCH_DELAY", 0)
    monkeypatch.setattr(places_api, "RETRY_DELAY", 0)
    yield
    get_settings.cache_clear()


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM(dict(CHAT))


@pytest.fixture
def chat_service(fake_llm) -> ChatService:
    return ChatService(build_graph(fake_llm, today=lambda: TODAY))


@pytest.fixture
def client(chat_service) -> TestClient:
    with TestClient(create_app(chat_service=chat_service)) as test_client:
        yield test_client
