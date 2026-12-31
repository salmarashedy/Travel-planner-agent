"""The numbers for Prometheus: they count the right things and hold nothing personal."""

import json
import re
import socket
from datetime import date
from pathlib import Path
from urllib.error import URLError

import httpx
import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY, generate_latest

from agents.merge import merge
from core.config import Settings
from core.exceptions import LLMClientError
from main import create_app
from schemas.chat import ChatRequest
from schemas.trip import Extraction, TripSpec
from services.booking_service import GIVE_UP_AFTER
from services.llm_client import OllamaClient
from services.place_recommendations import (
    GEOCODE_URL,
    PLACES_URL,
    ROUTING_URL,
    GeoapifyPlanService,
    PlanServiceError,
    credits_used,
)
from tests.fakes import sign_up, trip
from tests.test_bookings import book, failure, get_quote, server, web  # noqa: F401
from tests.test_plan import make_plan_client

MONITORING = Path(__file__).parent.parent / "monitoring"


def value(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0


async def test_chat_messages_and_confirmed_trips_are_counted(chat_service):
    before = value("travel_chat_messages_total", status="collecting"), value("travel_trips_confirmed_total")
    # "yes" again must not count the same trip twice
    for message in ("7 days in Italy, 1500 euros, 4 stars", "June 10, 2 people", "yes", "yes"):
        await chat_service.handle(ChatRequest(session_id="session_12345", message=message))
    assert value("travel_chat_messages_total", status="collecting") == before[0] + 2
    assert value("travel_trips_confirmed_total") == before[1] + 1


@pytest.mark.parametrize(("answer", "result"), [
    (httpx.Response(200, json={"message": {"content": "{}"}, "prompt_eval_count": 30, "eval_count": 7}), "ok"),
    (httpx.Response(500), "error"),
    (httpx.ReadTimeout("slow"), "timeout"),
])
async def test_calls_to_the_model_are_counted(answer, result):
    def reply(request):
        if isinstance(answer, Exception):
            raise answer
        return answer

    calls = value("travel_llm_calls_total", task="read_message", result=result)
    tokens = value("travel_llm_tokens_total", kind="written")
    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        llm = OllamaClient(Settings(), client)
        try:
            await llm.chat_structured([], {"title": "Extraction"})
        except LLMClientError:
            assert result != "ok"
    assert value("travel_llm_calls_total", task="read_message", result=result) == calls + 1
    assert value("travel_llm_tokens_total", kind="written") == tokens + (7 if result == "ok" else 0)


def test_api_calls_are_counted_by_route_and_not_by_address(client):
    before = value("travel_http_requests_total", method="GET", route="/health", status="200")
    client.get("/health")
    client.get("/no-such-page")
    assert value("travel_http_requests_total", method="GET", route="/health", status="200") == before + 1
    assert b"no-such-page" not in generate_latest()


def test_nothing_personal_is_in_the_metrics(client):
    sign_up(client, email="secret-person@example.com", full_name="Secret Person")
    client.post("/chat", json={"session_id": "session_secret", "message": "7 days in Italy, 1500 euros, 4 stars"})
    text = generate_latest().decode().lower()
    assert not re.search(r"secret|italy", text)


def test_metrics_have_a_port_of_their_own(chat_service):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    app = create_app(chat_service=chat_service, settings=Settings(METRICS_PORT=port))
    with TestClient(app) as web:
        assert web.get("/metrics").status_code == 404
        assert "travel_chat_messages_total" in httpx.get(f"http://127.0.0.1:{port}/metrics").text
        # a second backend on the same port still starts
        with TestClient(create_app(chat_service=chat_service, settings=Settings(METRICS_PORT=port))) as second:
            assert second.get("/health").status_code == 200


def test_the_dashboard_and_the_alerts_only_use_metrics_that_exist():
    dashboard = (MONITORING / "grafana/dashboards/travel-planner.json").read_text("utf-8")
    json.loads(dashboard)
    used = set(re.findall(r"travel_\w+", dashboard + (MONITORING / "alerts.yml").read_text("utf-8")))
    known = {line.split()[2] for line in generate_latest().decode().splitlines() if line.startswith("# TYPE travel_")}
    assert used and {re.sub(r"_(?:bucket|sum|count)$", "", name) for name in used} <= known


async def test_messages_with_made_up_values_are_counted_once():
    before = value("travel_ai_messages_with_dropped_values_total")
    merge(TripSpec(), Extraction(**trip(num_days=7, party_size=2)), "hello there", date(2026, 11, 21))
    merge(TripSpec(), Extraction(**trip(num_days=7)), "for 7 days", date(2026, 11, 21))
    assert value("travel_ai_messages_with_dropped_values_total") == before + 1


@pytest.mark.parametrize(("problem", "result"), [(None, "ok"), (failure(410), "refused"), (failure(500), "error")])
def test_price_checks_are_counted(web, server, problem, result):  # noqa: F811
    before = value("travel_bookings_total", step="quote", result=result)
    if problem:
        server.prebook = problem
    web.post("/bookings/quote", json={"offer_id": "o"})
    assert value("travel_bookings_total", step="quote", result=result) == before + 1


def test_a_booking_that_never_happened_is_one_error(web, server, monkeypatch):  # noqa: F811
    def counts():
        return [value("travel_bookings_total", step="book", result=r) for r in ("ok", "unclear", "error")]

    before = counts()
    quote = get_quote(web)
    server.book = URLError(TimeoutError())
    book(web, quote)
    assert counts() == [before[0], before[1] + 1, before[2]]

    store = web.app.state.booking_service.store
    now = store.clock()
    monkeypatch.setattr(store, "clock", lambda: now + GIVE_UP_AFTER + 1)
    for _ in range(2):
        assert web.get("/bookings/" + quote["quote_id"]).json()["status"] == "failed"
    assert counts() == [before[0], before[1] + 1, before[2] + 1]


@pytest.mark.parametrize("fail", [False, True])
def test_itineraries_and_geoapify_are_counted(chat_service, fail):
    result = "error" if fail else "ok"
    plans = [value("travel_plans_total", result=r) for r in ("ready", "partial", "error")]
    requests = value("travel_geoapify_requests_total", api="places", result=result)
    web, _ = make_plan_client(chat_service, fail_places=fail)
    with web:
        sign_up(web)
        web.post("/plan", json={"city": "New York", "country": "United States", "num_days": 1,
                                "latitude": 40.7644, "longitude": -73.9745})
    after = [value("travel_plans_total", result=r) for r in ("ready", "partial", "error")]
    assert sum(after) == sum(plans) + 1 and (after[2] > plans[2]) == fail
    assert value("travel_geoapify_requests_total", api="places", result=result) > requests


@pytest.mark.parametrize(("answer", "result"), [
    (httpx.Response(429), "limit"), (httpx.Response(400), "refused"), (httpx.ReadTimeout("slow"), "timeout")])
async def test_geoapify_problems_are_told_apart(answer, result):
    def reply(request):
        if isinstance(answer, Exception):
            raise answer
        return answer

    before = value("travel_geoapify_requests_total", api="geocode", result=result)
    credits = value("travel_geoapify_credits_total")
    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        with pytest.raises(PlanServiceError):
            await GeoapifyPlanService(api_key="k", client=client)._geocode_text("Rome")
    assert value("travel_geoapify_requests_total", api="geocode", result=result) == before + 1
    assert value("travel_geoapify_credits_total") == credits


@pytest.mark.parametrize(("url", "params", "places", "cost"), [
    (GEOCODE_URL, {}, 0, 1),
    (PLACES_URL, {"limit": 20}, 20, 1),
    (PLACES_URL, {"limit": 500}, 500, 26),
    (ROUTING_URL, {"waypoints": "1,1|2,2|3,3"}, 0, 2),
])
def test_geoapify_credits_follow_the_price_list(url, params, places, cost):
    assert credits_used(url, params, {"features": [{}] * places}) == cost
