"""Tests for Geoapify daily plan generation (restaurants & malls), walking/car routing,
hotel coordinate anchoring + hotel_name fallback, and the two plan endpoints:
  - POST /chat/plan/test  (full 3-part testing output)
  - POST /plan            (clean frontend-only output)
"""

from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

import services.chat_service as chat_module
import services.hotel_recommendations as hotel_api
from core.config import Settings
from main import create_app
from services.famous_sights import CATEGORIES as FAMOUS_CATEGORIES
from services.place_recommendations import GeoapifyPlanService, MALL_CATEGORY, RESTAURANT_CATEGORY
from tests.fakes import trip


def make_feature(place_id, name, lat, lon, address, *, cuisine=None, hours=None, website=None):
    props = {
        "place_id": place_id,
        "name": name,
        "lat": lat,
        "lon": lon,
        "formatted": address,
        "opening_hours": hours,
        "website": website,
    }
    if cuisine:
        props["catering"] = {"cuisine": cuisine}
    return {"type": "Feature", "properties": props}


class FakeGeoapifyTransport:
    """In-memory mock for Geoapify Geocoding, Places (restaurants/malls), and Routing (walk/drive)."""

    def __init__(self, *, fail_places: bool = False):
        self.calls: list[tuple[str, dict]] = []
        self.fail_places = fail_places

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = f"{request.url.scheme}://{request.url.host}{request.url.path}"
        params = dict(request.url.params)
        self.calls.append((url, params))

        if url.endswith("/v1/geocode/search"):
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "lat": 40.7644,
                            "lon": -73.9745,
                            "formatted": params.get("text", "New York"),
                        }
                    ]
                },
            )

        if url.endswith("/v2/places"):
            if self.fail_places:
                return httpx.Response(503, text="service unavailable")
            cat = params.get("categories")
            if cat in FAMOUS_CATEGORIES:
                return httpx.Response(200, json={"features": []})
            if cat == RESTAURANT_CATEGORY:
                return httpx.Response(
                    200,
                    json={
                        "type": "FeatureCollection",
                        "features": [
                            make_feature("r1", "Balthazar", 40.7226, -73.9982, "80 Spring St, NY", cuisine="french", hours="08:00-23:00"),
                            make_feature("r2", "Joe's Pizza", 40.7306, -74.0021, "7 Carmine St, NY", cuisine="pizza"),
                            make_feature("r3", "Carbone", 40.7279, -74.0002, "181 Thompson St, NY", cuisine="italian"),
                            make_feature("r4", "Katz's Deli", 40.7222, -73.9874, "205 E Houston St, NY", cuisine="deli"),
                            {"type": "Feature", "properties": {"place_id": "unnamed", "lat": 40.72, "lon": -73.99}},
                        ],
                    },
                )
            if cat == MALL_CATEGORY:
                return httpx.Response(
                    200,
                    json={
                        "type": "FeatureCollection",
                        "features": [
                            make_feature("m1", "The Shops at Hudson Yards", 40.7536, -74.0014, "20 Hudson Yards, NY", hours="10:00-20:00"),
                            make_feature("m2", "Westfield World Trade Center", 40.7115, -74.0114, "185 Greenwich St, NY"),
                            make_feature("m3", "Manhattan Mall", 40.7489, -73.9889, "100 W 33rd St, NY"),
                            make_feature("m4", "Brookfield Place", 40.7130, -74.0155, "230 Vesey St, NY"),
                        ],
                    },
                )
            return httpx.Response(400, text=f"unexpected category {cat}")

        if url.endswith("/v1/routing"):
            waypoints = params["waypoints"].split("|")
            leg_count = len(waypoints) - 1
            mode = params["mode"]
            if mode == "walk":
                legs = [{"distance": 900 + i * 100, "time": 720 + i * 60} for i in range(leg_count)]
            else:
                legs = [{"distance": 1200 + i * 150, "time": 240 + i * 60} for i in range(leg_count)]
            return httpx.Response(
                200,
                json={"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"legs": legs}}]},
            )

        return httpx.Response(404)


@pytest.fixture(autouse=True)
def fresh_directories():
    hotel_api._city_index.cache_clear()
    chat_module._supported_hotel_currencies.cache_clear()
    yield
    hotel_api._city_index.cache_clear()
    chat_module._supported_hotel_currencies.cache_clear()


def make_plan_client(chat_service, *, fail_places: bool = False):
    fake_geo = FakeGeoapifyTransport(fail_places=fail_places)
    async_http = httpx.AsyncClient(transport=httpx.MockTransport(fake_geo.handler))
    plan_service = GeoapifyPlanService(api_key="test-key", client=async_http)
    settings = Settings(ENABLE_TEST_ENDPOINTS=True)
    app = create_app(chat_service=chat_service, plan_service=plan_service, settings=settings)
    return TestClient(app), fake_geo


class FakeLiteAPIWithLocation:
    def __init__(self, *, include_coords: bool = True):
        self.include_coords = include_coords

    def __call__(self, path, body=None):
        if path == "/data/currencies":
            return {"data": [{"code": "USD"}]}
        if path.startswith("/data/cities"):
            return {"data": [{"city": "New York"}]}
        if path == "/hotels/rates":
            return {
                "data": [
                    {
                        "hotelId": "h_ny_1",
                        "roomTypes": [
                            {
                                "offerId": "o1",
                                "offerRetailRate": {"amount": Decimal("900"), "currency": "USD"},
                                "rates": [
                                    {
                                        "rateId": "rate-1",
                                        "occupancyNumber": 1,
                                        "adultCount": 2,
                                        "childCount": 0,
                                        "childrenAges": [],
                                        "retailRate": {
                                            "total": [{"amount": Decimal("900"), "currency": "USD"}],
                                            "taxesAndFees": None,
                                        },
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        hotel_id = parse_qs(urlparse(path).query)["hotelId"][0]
        data = {
            "id": hotel_id,
            "name": "The Plaza Hotel",
            "starRating": 5,
            "rating": Decimal("9.1"),
            "address": "768 5th Ave, New York, NY",
        }
        if self.include_coords:
            data["location"] = {"latitude": 40.7644, "longitude": -73.9745}
        return {"data": data}


NY_MSG = (
    "I am Egyptian. 2 days in New York from June 10, 4000 USD total with 2000 USD for accommodation, "
    "2 people, 1 room with 2 adults"
)
NY_EXTRACTION = trip(
    country="United States",
    region="New York",
    start_date="2027-06-10",
    num_days=2,
    budget_amount=4000,
    accommodation_budget_amount=2000,
    budget_currency="USD",
    party_size=2,
    rooms=[{"count": 1, "adults": 2}],
    guest_nationality="Egyptian",
)


# --- Frontend clean endpoint: POST /plan -----------------------------------------


def test_frontend_plan_uses_coordinates_directly_and_stays_clean(chat_service):
    client, fake_geo = make_plan_client(chat_service)
    with client:
        response = client.post(
            "/plan",
            json={
                "city": "New York",
                "country": "United States",
                "num_days": 2,
                "start_date": "2027-06-10",
                "hotel_id": "h_ny_1",
                "hotel_name": "The Plaza Hotel",
                "latitude": 40.7644,
                "longitude": -73.9745,
            },
        )
    assert response.status_code == 200, response.text
    body = response.json()

    # No geocode call should happen when exact coordinates are given
    assert not any(url.endswith("/v1/geocode/search") for url, _ in fake_geo.calls)

    # Places fetched must ONLY be restaurants and malls
    place_cats = [params["categories"] for url, params in fake_geo.calls if url.endswith("/v2/places")]
    assert set(place_cats) == {RESTAURANT_CATEGORY, MALL_CATEGORY, *FAMOUS_CATEGORIES}

    # Clean JSON: no testing/debug keys leaked
    assert "coordinate_source" not in body
    assert "available_counts" not in body
    assert "places_scope" not in body
    assert "trip_spec" not in body
    assert "hotels" not in body

    assert body["anchor_hotel"]["latitude"] == 40.7644
    assert body["anchor_hotel"]["longitude"] == -73.9745
    assert len(body["days"]) == 2
    assert body["days"][0]["date"] == "2027-06-10"
    assert body["days"][1]["date"] == "2027-06-11"

    # Every slot has only restaurant/mall + BOTH walking and car times
    day1_slots = body["days"][0]["slots"]
    assert len(day1_slots) == 4
    assert [s["type"] for s in day1_slots] == ["mall", "restaurant", "mall", "restaurant"]
    first_leg = day1_slots[0]["travel_from_previous"]
    assert first_leg["from_place"] == "Hotel: The Plaza Hotel"
    assert first_leg["walk_distance_meters"] == 900
    assert first_leg["walk_time_minutes"] == 12
    assert first_leg["drive_distance_meters"] == 1200
    assert first_leg["drive_time_minutes"] == 4

    # Cheapest-path placeholder + Phase-2 placeholders exist
    cp = body["days"][0]["cheapest_path"]
    assert cp["enabled"] is False
    assert cp["modes"] == ["public_transport", "metro", "walk"]
    assert cp["max_walking_meters"] == 5000
    assert body["budget_direction"]["enabled"] is False
    assert body["activity_preferences"]["enabled"] is False


def test_frontend_plan_falls_back_to_hotel_name_when_coordinates_missing(chat_service):
    client, fake_geo = make_plan_client(chat_service)
    with client:
        response = client.post(
            "/plan",
            json={
                "city": "New York",
                "country": "United States",
                "num_days": 1,
                "hotel_name": "The Plaza Hotel",
            },
        )
    assert response.status_code == 200, response.text
    body = response.json()

    geocode_calls = [params for url, params in fake_geo.calls if url.endswith("/v1/geocode/search")]
    assert len(geocode_calls) == 1
    assert "The Plaza Hotel" in geocode_calls[0]["text"]
    assert body["anchor_hotel"]["name"] == "The Plaza Hotel"
    assert body["anchor_hotel"]["latitude"] == 40.7644


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"city": "New York", "country": "United States", "num_days": 2},
        {"city": "New York", "country": "United States", "num_days": 2, "latitude": 40.7},
    ],
)
def test_frontend_plan_requires_coordinates_or_hotel_name(chat_service, bad_payload):
    client, _ = make_plan_client(chat_service)
    with client:
        assert client.post("/plan", json=bad_payload).status_code == 422


# --- Testing endpoint: POST /chat/plan/test --------------------------------------


def test_chat_plan_test_returns_all_three_stages_using_hotel_coordinates(
    chat_service, fake_llm, monkeypatch
):
    fake_llm.answers[NY_MSG] = NY_EXTRACTION
    monkeypatch.setattr(hotel_api, "call_liteapi", FakeLiteAPIWithLocation(include_coords=True))

    client, fake_geo = make_plan_client(chat_service)
    with client:
        collecting = client.post(
            "/chat/plan/test",
            json={"session_id": "session_plan_1", "message": NY_MSG},
        ).json()
        assert collecting["status"] == "collecting"
        assert collecting["plan_status"] == "collecting"
        assert collecting["trip_plan"] is None

        confirmed = client.post(
            "/chat/plan/test",
            json={"session_id": "session_plan_1", "message": "yes"},
        ).json()

    assert confirmed["status"] == "confirmed"
    # Stage 1: extracted trip_spec
    assert confirmed["trip_spec"]["region"] == "New York"
    # Stage 2: hotel recommendations with coordinates from LiteAPI
    assert len(confirmed["hotels"]) == 1
    assert confirmed["hotels"][0]["latitude"] == 40.7644
    assert confirmed["hotels"][0]["longitude"] == -73.9745
    assert confirmed["hotels"][0]["address"] == "768 5th Ave, New York, NY"
    # Stage 3: day plan anchored directly on hotel coordinates (zero geocode calls!)
    assert confirmed["plan_status"] == "ready"
    plan = confirmed["trip_plan"]
    assert plan["coordinate_source"] == "hotel_coordinates"
    assert plan["places_scope"] == ["restaurants", "malls"]
    assert plan["available_counts"] == {"restaurants": 4, "malls": 4}
    assert len(plan["days"]) == 2
    assert not any(url.endswith("/v1/geocode/search") for url, _ in fake_geo.calls)


def test_chat_plan_test_falls_back_to_hotel_name_when_liteapi_has_no_coords(
    chat_service, fake_llm, monkeypatch
):
    fake_llm.answers[NY_MSG] = NY_EXTRACTION
    monkeypatch.setattr(hotel_api, "call_liteapi", FakeLiteAPIWithLocation(include_coords=False))

    client, fake_geo = make_plan_client(chat_service)
    with client:
        client.post("/chat/plan/test", json={"session_id": "session_plan_2", "message": NY_MSG})
        confirmed = client.post(
            "/chat/plan/test", json={"session_id": "session_plan_2", "message": "yes"}
        ).json()

    assert confirmed["hotels"][0]["latitude"] is None
    assert confirmed["plan_status"] == "ready"
    assert confirmed["trip_plan"]["coordinate_source"] == "hotel_name_geocode"
    assert any(url.endswith("/v1/geocode/search") for url, _ in fake_geo.calls)


def test_chat_plan_test_degrades_gracefully_if_geoapify_fails(
    chat_service, fake_llm, monkeypatch
):
    fake_llm.answers[NY_MSG] = NY_EXTRACTION
    monkeypatch.setattr(hotel_api, "call_liteapi", FakeLiteAPIWithLocation(include_coords=True))

    client, _ = make_plan_client(chat_service, fail_places=True)
    with client:
        client.post("/chat/plan/test", json={"session_id": "session_plan_3", "message": NY_MSG})
        confirmed = client.post(
            "/chat/plan/test", json={"session_id": "session_plan_3", "message": "yes"}
        ).json()

    assert confirmed["status"] == "confirmed"
    assert len(confirmed["hotels"]) == 1
    assert confirmed["plan_status"] == "unavailable"
    assert confirmed["trip_plan"] is None
    assert confirmed["plan_message"]


def test_both_new_endpoints_appear_in_openapi_docs(chat_service):
    client, _ = make_plan_client(chat_service)
    with client:
        schema = client.get("/openapi.json").json()
    assert "/chat/plan/test" in schema["paths"]
    assert "/plan" in schema["paths"]
    assert "/chat" in schema["paths"]
