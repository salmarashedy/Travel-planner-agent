"""One group of tests per concern from the project review."""

import io
import logging
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from urllib.error import HTTPError

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

import services.hotel_recommendations as hotel_api
from agents.graph import build_graph
from agents.grounding import Message, bare_amount
from agents.merge import merge
from core.cache import TTLCache
from core.config import Settings, get_settings
from core.logging import RedactingFormatter, configure_logging
from core.security import CLIENT_COOKIE, RateLimiter, RateLimitError
from main import create_app
from schemas.plan import ActivityPreferencesPlaceholder, PlanPlace
from schemas.trip import Extraction, TripSpec
from services.chat_service import ChatService
from services.hotel_recommendations import HotelSearchError, find_hotels
from services.famous_sights import CATEGORIES as FAMOUS_CATEGORIES
from services.place_recommendations import (
    MALL_CATEGORY,
    RESTAURANT_CATEGORY,
    GeoapifyPlanService,
    PlanServiceError,
    is_open,
)
from services.session_store import SessionStore, open_sqlite_store, sqlite_path
from tests.conftest import TODAY
from tests.fakes import CHAT, FakeLLM, trip
from tests.test_hotel_offers import (  # noqa: F401 - liteapi and ny_chat are fixtures
    DOUBLE,
    NY_UPDATES,
    NY_WITH_GUEST,
    details,
    liteapi,
    ny_chat,
    offer,
    rate,
    search_request,
    send,
    three_room_hotels,
)

# --- 1. API keys stay out of the logs ------------------------------------------------


async def test_geoapify_key_is_not_logged(caplog):
    configure_logging("DEBUG")
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"results": []}))
    )
    with caplog.at_level(logging.DEBUG):
        await GeoapifyPlanService(api_key="s3cret-key", client=client)._geocode_text("Rome")
    assert "s3cret-key" not in caplog.text


@pytest.mark.parametrize(
    "text", ["GET https://x.test/a?apiKey=s3cret&b=1", "{'X-API-Key': 's3cret'}", "api_key: s3cret"]
)
def test_keys_are_hidden_in_any_log_line(text):
    record = logging.LogRecord("x", logging.ERROR, "", 0, text, None, None)
    line = RedactingFormatter("%(message)s").format(record)
    assert "s3cret" not in line and "***" in line


async def test_connection_errors_do_not_reveal_the_key():
    def refuse(request):
        raise httpx.ConnectError(f"failed: {request.url}")

    service = GeoapifyPlanService(
        api_key="s3cret", client=httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    )
    with pytest.raises(PlanServiceError) as error:
        await service._geocode_text("Rome")
    assert "s3cret" not in error.value.message


# --- 2. LITEAPI_KEY is read from .env -------------------------------------------------


def test_liteapi_key_comes_from_the_env_file(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("LITEAPI_KEY=from-dotenv\n")
    monkeypatch.setitem(Settings.model_config, "env_file", str(env))
    get_settings.cache_clear()
    sent = {}

    def urlopen(request, timeout):
        sent.update(request.headers)
        return io.BytesIO(b'{"data": []}')

    monkeypatch.setattr(hotel_api, "urlopen", urlopen)
    assert hotel_api.call_liteapi("/data/currencies") == {"data": []}
    assert sent["X-api-key"] == "from-dotenv"


# --- 3 and 8. Half stars, and one bad record ------------------------------------------


def hotel_list(*ids):
    return {"data": [
        {"hotelId": i, "roomTypes": [offer(rate(1, 300), rate(2, 300), rate(3, 300))]} for i in ids
    ]}


def search(**filters):
    options = {"required_stars": None, "min_guest_score": None, "budget": Decimal("5000")}
    return find_hotels(search_request(), **{**options, **filters})


def test_half_star_hotel_reaches_the_chat(ny_chat, liteapi):
    rates, _ = three_room_hotels()
    liteapi(rates, {"h1": details("Half Star", stars=Decimal("4.5"))})
    send(ny_chat, NY_WITH_GUEST)
    send(ny_chat, "3 rooms, 2 adults each")
    assert send(ny_chat, "yes")["hotels"][0]["stars"] == 4.5


@pytest.mark.parametrize(
    "bad",
    [
        {"starRating": 4}, {"name": None}, {"name": "  "}, None, "text",
    ],
)
def test_one_bad_record_does_not_lose_the_others(liteapi, bad):
    liteapi(hotel_list("bad", "good"), {"bad": bad, "good": details("Good")})
    assert [h["name"] for h in search().hotels] == ["Good"]


def test_odd_values_are_left_empty(liteapi):
    odd = {"name": "Odd", "starRating": "n/a", "rating": {}, "address": 5,
           "location": {"latitude": 900, "longitude": 1}}
    liteapi(hotel_list("odd"), {"odd": odd})
    hotel = search().hotels[0]
    assert (hotel["stars"], hotel["guest_score"], hotel["address"], hotel["latitude"]) == (None,) * 4


# --- 4 and 12. Accommodation budget ---------------------------------------------------


@pytest.fixture
def budget_chat(client, fake_llm):
    updates = {k: v for k, v in NY_UPDATES.items() if k != "accommodation_budget_amount"}
    fake_llm.answers["the trip"] = trip()
    message = "4 days in New York from June 10, 6 adults, 3000 USD total"
    fake_llm.answers[message] = trip(**updates)
    send(client, message)
    body = send(client, "yes")
    assert body["reply"] == "Trip confirmed. How much can you spend on accommodation?"
    return client


@pytest.mark.parametrize(
    ("message", "answer"),
    [
        ("800", trip(budget_amount=800)),  # the model takes it for the trip budget
        ("800 USD", trip(budget_amount=800, budget_currency="USD")),
        ("about 800", trip()),  # the model finds nothing
        ("800", {"message_type": "off_topic"}),
        ("800", trip(budget_amount=800, accommodation_budget_amount=800)),
        ("we can go up to 800 for that", trip(accommodation_budget_amount=800)),
    ],
)
def test_a_plain_amount_answers_the_accommodation_question(budget_chat, fake_llm, message, answer):
    fake_llm.answers[message] = answer
    spec = send(budget_chat, message)["trip_spec"]
    assert spec["accommodation_budget_amount"] == 800
    assert spec["budget_amount"] == 3000


def test_the_model_is_told_which_question_was_asked(budget_chat, fake_llm):
    fake_llm.answers["800"] = trip(budget_amount=800)
    send(budget_chat, "800")
    system = fake_llm.calls[-1][0]["content"]
    assert "How much can you spend on accommodation?" in system
    assert "searching for hotels now" not in system


def test_the_question_survives_an_off_topic_message(budget_chat, fake_llm):
    fake_llm.answers["800"] = trip(budget_amount=800)
    send(budget_chat, "what's the capital of France?")
    assert send(budget_chat, "800")["trip_spec"]["budget_amount"] == 3000


def test_the_trip_budget_can_still_be_changed(budget_chat, fake_llm):
    message = "make the trip budget 5000"
    fake_llm.answers[message] = trip(budget_amount=5000)
    spec = send(budget_chat, message)["trip_spec"]
    assert (spec["budget_amount"], spec["accommodation_budget_amount"]) == (5000, None)


def test_too_much_for_accommodation_is_questioned(budget_chat, fake_llm):
    fake_llm.answers.update({"9000": trip(budget_amount=9000), "900": trip(budget_amount=900)})
    body = send(budget_chat, "9000")
    assert body["status"] == "collecting"
    assert "9,000 USD, which is more than the whole trip budget of 3,000 USD" in body["reply"]
    body = send(budget_chat, "900")
    assert body["trip_spec"]["accommodation_budget_amount"] == 900
    assert "Is this right?" in body["reply"]


def test_per_person_accommodation_counts_for_the_group(budget_chat, fake_llm):
    fake_llm.answers["400 per person"] = trip(budget_amount=400, budget_scope="per_person")
    body = send(budget_chat, "400 per person")
    spec = TripSpec(**body["trip_spec"])
    assert spec.accommodation_total() == 2400
    assert spec.budget_scope == "total"
    assert "400 USD per person for accommodation" in body["reply"]

    fake_llm.answers["800 per person"] = trip(accommodation_budget_amount=800)
    fake_llm.answers["no, 800 per person for the hotel"] = trip(accommodation_budget_amount=800)
    body = send(budget_chat, "no, 800 per person for the hotel")
    assert "comes to 4,800 USD" in body["reply"]


def test_per_night_is_not_taken_as_the_whole_stay(budget_chat, fake_llm):
    fake_llm.answers["100 per night"] = trip(accommodation_budget_amount=100)
    body = send(budget_chat, "100 per night")
    assert body["trip_spec"]["accommodation_budget_amount"] is None
    assert "not for one night" in body["reply"]


@pytest.mark.parametrize(
    ("message", "trip_scope", "hotel_scope"),
    [
        ("3000 each for the trip and 1500 for the hotel", "per_person", "total"),
        ("3000 for the trip and 200 each for the hotel", "total", "per_person"),
    ],
)
def test_each_belongs_to_the_amount_it_follows(message, trip_scope, hotel_scope):
    hotel = 1500 if "1500" in message else 200
    found = Extraction(**trip(
        budget_amount=3000, accommodation_budget_amount=hotel, budget_scope="per_person"))
    spec = merge(TripSpec(), found, message, TODAY).spec
    assert (spec.budget_scope, spec.accommodation_budget_scope) == (trip_scope, hotel_scope)


@pytest.mark.parametrize(
    ("text", "amount"),
    [("800", 800), ("1.5k", 1500), ("max 1,200 euros", 1200), ("$800", 800), ("USD 800", 800),
     ("4 stars", None), ("7 days", None), ("June 10, 2 people", None), ("yes", None)],
)
def test_bare_amount(text, amount):
    assert bare_amount(Message(text)) == amount


# --- 5. Access and limits -------------------------------------------------------------


def test_access_key_is_required_when_set(chat_service):
    app = create_app(chat_service, settings=Settings(API_ACCESS_KEY="right"))
    body = {"session_id": "session_12345", "message": "hi"}
    with TestClient(app) as client:
        assert client.post("/chat", json=body).status_code == 401
        assert client.post("/chat", json=body, headers={"X-API-Key": "wrong"}).status_code == 401
        assert client.post("/chat", json=body, headers={"X-API-Key": "right"}).status_code == 200
        assert client.post("/plan", json={}).status_code == 401
        assert client.get("/health").status_code == 200


def test_chat_is_rate_limited(chat_service):
    app = create_app(chat_service, settings=Settings(CHAT_LIMIT_PER_MINUTE=2))
    body = {"session_id": "session_12345", "message": "hi"}
    with TestClient(app) as client:
        assert [client.post("/chat", json=body).status_code for _ in range(3)] == [200, 200, 429]
        client.cookies.clear()  # a new cookie does not reset the limit
        response = client.post("/chat", json=body)
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0


def test_limits_recover_and_are_per_client():
    now = [0.0]
    limiter = RateLimiter(clock=lambda: now[0])
    limits = [(1, 60), (2, 3600)]
    limiter.check("plan", "a", limits)
    limiter.check("plan", "b", limits)
    with pytest.raises(RateLimitError):
        limiter.check("plan", "a", limits)
    now[0] = 61
    limiter.check("plan", "a", limits)
    now[0] = 122
    with pytest.raises(RateLimitError):
        limiter.check("plan", "a", limits)


def test_a_session_id_alone_does_not_open_the_chat(chat_service):
    app = create_app(chat_service)
    with TestClient(app) as mine, TestClient(app) as other:
        send(mine, "7 days in Italy, 1500 euros, 4 stars")
        assert "httponly" in mine.post(
            "/chat", json={"session_id": "session_other", "message": "hi"},
            headers={"Cookie": f"{CLIENT_COOKIE}=forged"},
        ).headers["set-cookie"].lower()
        assert send(other, "hi")["trip_spec"]["country"] is None


def test_the_same_browser_keeps_its_chat(client):
    send(client, "7 days in Italy, 1500 euros, 4 stars")
    assert send(client, "hi")["trip_spec"]["country"] == "Italy"


# --- 6 and 7. More places, more hotels ------------------------------------------------


def test_new_york_city_is_new_york(liteapi):
    liteapi({})
    assert hotel_api.resolve_city("US", "New York City") == "New York"


def test_affordable_hotels_are_found_among_many(liteapi):
    dear = [{"hotelId": f"dear{i}", "roomTypes": [offer(rate(1, 900), rate(2, 900), rate(3, 900))]}
            for i in range(100)]
    fake = liteapi({"data": dear + hotel_list("good")["data"]}, {"good": details("Good")})
    assert [h["name"] for h in search(budget=Decimal("1000")).hotels] == ["Good"]
    # no detail requests for hotels over the budget
    assert sum(path.startswith("/data/hotel?") for path, _ in fake.calls) == 1


def test_best_rated_hotels_are_looked_up_first(liteapi, monkeypatch):
    monkeypatch.setattr(hotel_api, "MAX_DETAIL_LOOKUPS", 1)
    rates = hotel_list("plain", "best")
    rates["hotels"] = [{"id": "plain", "rating": 6}, {"id": "best", "rating": 9}]
    liteapi(rates, {"plain": details("Plain"), "best": details("Best")})
    assert [h["name"] for h in search().hotels] == ["Best"]


# --- 9. Saved chats -------------------------------------------------------------------


async def test_chats_survive_a_restart(tmp_path):
    from schemas.chat import ChatRequest

    url = f"sqlite:///{tmp_path}/chats.db"

    async def say(message):
        async with open_sqlite_store(url, ttl_seconds=60) as store:
            graph = build_graph(FakeLLM(dict(CHAT)), store.saver, today=lambda: TODAY)
            request = ChatRequest(session_id="session_12345", message=message)
            return await ChatService(graph, store).handle(request, owner="me")

    await say("7 days in Italy, 1500 euros, 4 stars")
    spec = (await say("June 10, 2 people")).trip_spec
    assert (spec.country, spec.party_size) == ("Italy", 2)


@pytest.mark.parametrize("database", [True, False])
async def test_old_chats_are_deleted(tmp_path, database):
    async def check(store):
        now = [1000.0]
        store._clock = lambda: now[0]
        graph = build_graph(FakeLLM(dict(CHAT)), store.saver, today=lambda: TODAY)
        for thread in ("old", "new"):
            await graph.ainvoke(
                {"messages": [{"role": "user", "content": "hi"}]},
                {"configurable": {"thread_id": thread}},
            )
            await store.touch(thread)
            now[0] += 50
        assert await store.purge() == 1
        config = {"configurable": {"thread_id": "old"}}
        assert (await graph.aget_state(config)).values == {}
        config = {"configurable": {"thread_id": "new"}}
        assert (await graph.aget_state(config)).values["reply"]

    if database:
        async with open_sqlite_store(f"sqlite:///{tmp_path}/chats.db", 60) as store:
            await check(store)
    else:
        await check(SessionStore(ttl_seconds=60))


async def test_a_locked_new_file_is_tried_again(tmp_path, monkeypatch):
    real_setup, tries = AsyncSqliteSaver.setup, []

    async def setup(self):
        tries.append(1)
        if len(tries) < 3:
            raise sqlite3.OperationalError("database is locked")
        await real_setup(self)

    monkeypatch.setattr(AsyncSqliteSaver, "setup", setup)
    async with open_sqlite_store(f"sqlite:///{tmp_path}/chats.db", 60) as store:
        await store.touch("a")
    assert len(tries) >= 3


def test_unsupported_database_is_refused_without_showing_the_password():
    with pytest.raises(ValueError) as error:
        create_app(settings=Settings(DATABASE_URL="postgresql://me:hunter2@db/travel"))
    assert "hunter2" not in str(error.value)
    assert sqlite_path("sqlite:////data/chats.db") == "/data/chats.db"


def test_app_with_a_database_starts_and_saves(tmp_path):
    path = tmp_path / "chats.db"
    settings = Settings(DATABASE_URL=f"sqlite:///{path}", OLLAMA_BASE_URL="http://127.0.0.1:9")
    with TestClient(create_app(settings=settings)) as client:
        assert send(client, "hello")["status"] == "collecting"
    assert path.exists()


async def test_unused_locks_are_dropped(chat_service):
    from schemas.chat import ChatRequest

    await chat_service.handle(ChatRequest(session_id="session_12345", message="hi"))
    assert len(chat_service._locks) == 0


# --- 10 and 11. Plan quality ----------------------------------------------------------


class Geo:
    """Geoapify with `count` places for every kind that is not in `empty`."""

    def __init__(self, count=30, empty=(), hours=None, failures=0, sights=()):
        self.sights = list(sights)
        self.count, self.empty, self.hours, self.failures = count, empty, hours, failures
        self.categories, self.requests = [], 0

    def __call__(self, request):
        self.requests += 1
        if self.failures:
            self.failures -= 1
            return httpx.Response(503)
        params = dict(request.url.params)
        if request.url.path.endswith("routing"):
            legs = [{"distance": 1000 * (i + 1), "time": 600}
                    for i in range(params["waypoints"].count("|"))]
            return httpx.Response(200, json={"features": [{"properties": {"legs": legs}}]})
        kind = params["categories"]
        if kind in FAMOUS_CATEGORIES and "bias" not in params:
            return httpx.Response(200, json={"features": self.sights})
        self.categories.append(kind)
        places = [] if kind in self.empty else [
            {"properties": {"place_id": f"{kind}{i}", "name": f"{kind} {i}", "lat": 1, "lon": 2,
                            "opening_hours": self.hours}}
            for i in range(min(self.count, int(params["limit"])))
        ]
        return httpx.Response(200, json={"features": places})


async def plan(geo, **options):
    service = GeoapifyPlanService("key", client=httpx.AsyncClient(transport=httpx.MockTransport(geo)))
    request = {"city": "X", "country": "Y", "num_days": 2, "latitude": 1.0, "longitude": 2.0}
    return await service.build_plan(**{**request, **options})


async def test_no_places_is_an_error_not_an_empty_plan():
    with pytest.raises(PlanServiceError) as error:
        await plan(Geo(count=0))
    assert error.value.status_code == 404


async def test_a_plan_with_gaps_says_so():
    result = await plan(Geo(count=3), num_days=5)
    assert result.status == "partial"
    assert "fill 4 of 5 days" in result.warnings[0]


async def test_a_long_trip_has_no_empty_days():
    result = await plan(Geo(count=500), num_days=60)
    assert result.status == "ready"
    assert all(len(day.slots) == 4 for day in result.days)


async def test_restaurants_repeat_when_there_are_few_but_not_on_one_day():
    result = await plan(Geo(count=6), num_days=3)
    assert all(
        len({s.place.id for s in day.slots if s.type == "restaurant"}) == 2 for day in result.days
    )
    activities = [s.place.id for day in result.days for s in day.slots if s.type != "restaurant"]
    assert len(activities) == len(set(activities)) == 6


async def test_interests_choose_the_activities():
    geo = Geo()
    result = await plan(geo, interests=["history", "nature"])
    assert MALL_CATEGORY not in geo.categories
    assert any("entertainment.museum" in c for c in geo.categories)
    outings = [s for s in result.days[0].slots if s.type == "attraction"]
    assert "museum" in outings[0].place.id and "park" in outings[1].place.id


async def test_excluded_activities_are_left_out():
    geo = Geo()
    result = await plan(
        geo, interests=["history", "shopping"],
        activity_preferences=ActivityPreferencesPlaceholder(
            excluded_categories=["malls", "Restaurant", "casino"], pace="relaxed"),
    )
    assert all(MALL_CATEGORY not in c and RESTAURANT_CATEGORY not in c for c in geo.categories)
    assert [s.time_of_day for s in result.days[0].slots] == ["afternoon"]
    assert "casino" in result.warnings[0]


async def test_the_way_back_and_the_walking_limit():
    result = await plan(
        Geo(), activity_preferences=ActivityPreferencesPlaceholder(max_walking_meters=3500))
    day = result.days[0]
    assert day.return_to_hotel.to_place == "Hotel: X Center"
    assert day.total_walk_distance_meters == 1000 + 2000 + 3000 + 4000 + 5000
    legs = [s.travel_from_previous for s in day.slots] + [day.return_to_hotel]
    assert [leg.recommended_mode for leg in legs] == ["walk", "walk", "drive", "drive", "drive"]


def test_opening_hours():
    def place(hours):
        return PlanPlace(id="1", name="A", type="mall", address="", latitude=0, longitude=0,
                         opening_hours=hours)

    monday, sunday = datetime(2027, 6, 7, 10, 30), datetime(2027, 6, 6, 10, 30)
    assert is_open(place("Mo-Sa 10:00-20:00"), monday)
    assert not is_open(place("Mo-Sa 10:00-20:00"), sunday)
    assert is_open(place("ask the owner??"), sunday)
    assert is_open(place(None), sunday)


async def test_closed_places_are_not_planned():
    with_hours = Geo(hours="Mo-Fr 10:00-22:00")
    result = await plan(with_hours, num_days=2, start_date=date(2027, 6, 4))  # Friday, Saturday
    assert [len(day.slots) for day in result.days] == [4, 0]
    assert result.status == "partial"


# --- 13. Retries, caching and repeated searches ---------------------------------------


async def test_geoapify_is_retried_and_cached():
    geo = Geo(failures=2)
    service = GeoapifyPlanService("key", client=httpx.AsyncClient(transport=httpx.MockTransport(geo)))
    request = {"city": "X", "country": "Y", "num_days": 1, "latitude": 1.0, "longitude": 2.0}
    first = await service.build_plan(**request)
    used = geo.requests
    assert await service.build_plan(**request) == first
    assert geo.requests == used


def test_liteapi_is_retried_on_server_errors_only(monkeypatch):
    monkeypatch.setenv("LITEAPI_KEY", "k")
    calls = []

    def urlopen(request, timeout):
        calls.append(request)
        if len(calls) < 3:
            raise HTTPError("url", 503, "down", {}, io.BytesIO(b""))
        return io.BytesIO(b'{"data": 1}')

    monkeypatch.setattr(hotel_api, "urlopen", urlopen)
    assert hotel_api.call_liteapi("/x") == {"data": 1}

    calls.clear()

    def rejected(request, timeout):
        calls.append(request)
        raise HTTPError("url", 400, "bad", {}, io.BytesIO(b""))

    monkeypatch.setattr(hotel_api, "urlopen", rejected)
    with pytest.raises(HotelSearchError):
        hotel_api.call_liteapi("/x")
    assert len(calls) == 1


def test_thanks_after_confirming_does_not_search_again(ny_chat, fake_llm, liteapi):
    fake_llm.answers["thanks"] = {"message_type": "greeting"}
    fake = liteapi(*three_room_hotels())
    for message in (NY_WITH_GUEST, "3 rooms, 2 adults each"):
        send(ny_chat, message)
    first = send(ny_chat, "yes")
    again = send(ny_chat, "thanks")
    assert again["hotels"] == first["hotels"] != []
    assert [path for path, _ in fake.calls].count("/hotels/rates") == 1


def confirm_ny_trip(chat):
    for message in (NY_WITH_GUEST, "3 rooms, 2 adults each"):
        send(chat, message)
    return send(chat, "yes")


def test_a_wrong_no_availability_is_checked_again(ny_chat, liteapi, monkeypatch):
    fake = liteapi(*three_room_hotels())
    good, answers = fake.rates_response, [{"error": {"code": 2001}}]

    def flaky(path, body=None):
        fake.rates_response = answers.pop() if path == "/hotels/rates" and answers else good
        return fake(path, body)

    monkeypatch.setattr(hotel_api, "call_liteapi", flaky)
    assert len(confirm_ny_trip(ny_chat)["hotels"]) == 1


def test_no_availability_is_not_remembered(ny_chat, liteapi):
    fake = liteapi(*three_room_hotels())
    good, fake.rates_response = fake.rates_response, {"error": {"code": 2001}}
    body = confirm_ny_trip(ny_chat)
    assert body["hotels"] == [] and "no hotels with availability" in body["reply"]
    fake.rates_response = good
    assert len(send(ny_chat, "yes")["hotels"]) == 1


def test_hotels_without_details_are_mentioned_and_tried_again(ny_chat, liteapi):
    fake = liteapi(hotel_list("h1", "h2"), {"h1": details("One"), "h2": None})
    body = confirm_ny_trip(ny_chat)
    assert len(body["hotels"]) == 1
    assert "1 more hotel(s) fit your budget, but I couldn't load their details." in body["reply"]
    fake.details["h2"] = details("Two")
    assert len(send(ny_chat, "yes")["hotels"]) == 2


def test_cache_expires_and_stays_small():
    now = [0.0]
    cache = TTLCache(ttl=10, max_size=2, clock=lambda: now[0])
    for key in "abc":
        cache.set(key, key)
    assert [cache.get(k) for k in "abc"] == [None, "b", "c"]
    now[0] = 11
    assert cache.get("c") is None


# --- 15. Smaller concerns -------------------------------------------------------------


def test_the_test_endpoint_is_off_by_default(client):
    assert "/chat/plan/test" not in client.get("/openapi.json").json()["paths"]
    assert client.post("/chat/plan/test", json={}).status_code == 404


def test_last_possible_date_is_refused(client):
    body = {"city": "X", "country": "Y", "num_days": 3, "hotel_name": "Z", "start_date": "9999-12-30"}
    assert client.post("/plan", json=body).status_code == 422


def test_readiness_names_what_is_missing(chat_service, monkeypatch):
    settings = Settings(LITEAPI_KEY="k", OLLAMA_BASE_URL="http://127.0.0.1:9")
    with TestClient(create_app(chat_service, settings=settings)) as client:
        response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json()["checks"] == {
        "ollama": False, "liteapi_key": True, "geoapify_key": False,
    }
