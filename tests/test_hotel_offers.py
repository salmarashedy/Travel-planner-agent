"""Hotel search with LiteAPI mocked out; shapes follow the documented
POST /v3.0/hotels/rates response (data[].roomTypes[] offers, one rate per
requested occupancy, linked by occupancyNumber)."""

import io
import json
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

import pytest

import services.chat_service as chat_service
import services.hotel_recommendations as hotel_api
from agents.reply import QUESTIONS, ROOMS_QUESTION
from services.chat_service import ROOMS_NEEDED_REPLY, SEARCH_FAILED_REPLIES
from services.hotel_recommendations import (
    HotelSearchError,
    call_liteapi,
    evaluate_offer,
    find_hotels,
    room_occupancies,
)
from schemas.trip import RoomOccupancy
from tests.fakes import trip

USD = "USD"
DOUBLE = {"adults": 2, "children": []}
THREE_DOUBLES = [DOUBLE, DOUBLE, DOUBLE]
NULL = object()
MISSING = object()


def rate(number, amount, *, currency=USD, adults=2, children=(), fees=NULL):
    value = Decimal(str(amount)) if isinstance(amount, (int, float)) else amount
    retail = {"total": [{"amount": value, "currency": currency}]}

    if fees is not MISSING:
        retail["taxesAndFees"] = None if fees is NULL else fees

    return {
        "rateId": f"rate-{number}",
        "occupancyNumber": number,
        "adultCount": adults,
        "childCount": len(children),
        "childrenAges": list(children),
        "retailRate": retail,
    }


def offer(*rates, total="sum", currency=USD):
    body = {
        "offerId": "offer",
        "rates": list(rates)
    }

    if total == "sum":
        total = sum(
            r["retailRate"]["total"][0]["amount"]
            for r in rates
        )

    if total is not None:
        body["offerRetailRate"] = {
            "amount": Decimal(str(total)),
            "currency": currency
        }

    return body


def fee(amount, included, currency=USD):
    return {
        "included": included,
        "description": "city tax",
        "amount": Decimal(str(amount)),
        "currency": currency
    }


def search_request(occupancies=THREE_DOUBLES):
    return {
        "occupancies": occupancies,
        "currency": USD,
        "cityName": "New York",
        "countryCode": "US",
    }


class FakeLiteAPI:
    def __init__(self, rates_response, details=None):
        self.rates_response = rates_response
        self.details = details or {}
        self.calls = []
        self.city_calls = []
        self.currency_calls = []

    def __call__(self, path, body=None):
        parsed = urlparse(path)
        query = parse_qs(parsed.query)

        if parsed.path == "/data/currencies":
            self.currency_calls.append((path, body))

            currencies = (
                "USD", "EUR", "GBP", "EGP",
                "JPY", "AED", "INR", "TWD",
                "TRY", "CHF", "SAR", "CAD",
                "AUD", "CNY", "KRW", "THB",
            )

            return {
                "data": [
                    {"code": code}
                    for code in currencies
                ]
            }

        if parsed.path == "/data/cities":
            self.city_calls.append((path, body))

            cities = {
                "US": ["New York", "Chicago", "Los Angeles"],
                "EG": ["Cairo", "Alexandria", "Giza"],
                "IT": ["Rome", "Milan", "Venice"],
                "FR": ["Paris", "Lyon", "Nice"],
                "JP": ["Tokyo", "Osaka", "Kyoto"],
                "GB": ["London", "Manchester"],
                "AE": ["Dubai", "Abu Dhabi"],
                "TR": ["Istanbul", "Ankara"],
                "TW": ["Taipei", "Taichung"],
                "IN": ["Mumbai", "Delhi"],
                "DE": ["Berlin", "Munich"],
                "SA": ["Riyadh", "Jeddah"],
            }

            code = query["countryCode"][0]

            return {
                "data": [
                    {"city": city}
                    for city in cities[code]
                ]
            }

        self.calls.append((path, body))

        if path == "/hotels/rates":
            if isinstance(self.rates_response, Exception):
                raise self.rates_response

            return self.rates_response

        if parsed.path != "/data/hotel":
            raise AssertionError(
                f"Unexpected API request: {path}"
            )

        hotel_id = query["hotelId"][0]

        return {"data": self.details[hotel_id]}

    @property
    def rates_body(self):
        return next(
            body
            for path, body in self.calls
            if path == "/hotels/rates"
        )


def details(name, stars=4, rating="8.5"):
    return {
        "name": name,
        "starRating": stars,
        "rating": Decimal(rating)
    }


@pytest.fixture
def liteapi(monkeypatch):
    hotel_api._city_index.cache_clear()
    chat_service._supported_hotel_currencies.cache_clear()

    def install(rates_response, hotel_details=None):
        fake = FakeLiteAPI(rates_response, hotel_details)

        monkeypatch.setattr(
            hotel_api,
            "call_liteapi",
            fake
        )

        return fake

    yield install

    hotel_api._city_index.cache_clear()
    chat_service._supported_hotel_currencies.cache_clear()


# --- Request construction -----------------------------------------------------


def test_occupancies_use_liteapis_documented_shape():
    rooms = [
        RoomOccupancy(adults=2),
        RoomOccupancy(adults=1, children_ages=[5, 9])
    ]

    assert room_occupancies(rooms) == [
        {"adults": 2, "children": []},
        {"adults": 1, "children": [5, 9]},
    ]


# --- One offer ---------------------------------------------------------------


def test_one_adult_in_one_room():
    check = evaluate_offer(
        offer(rate(1, 210, adults=1)),
        [{"adults": 1, "children": []}],
        USD
    )

    assert (check.status, check.total) == (
        "complete",
        Decimal("210")
    )


def test_two_adults_in_one_room():
    check = evaluate_offer(
        offer(rate(1, 300)),
        [DOUBLE],
        USD
    )

    assert (check.status, check.total) == (
        "complete",
        Decimal("300")
    )


def test_three_rooms_use_the_offer_total():
    check = evaluate_offer(
        offer(rate(1, 300), rate(2, 300), rate(3, 310)),
        THREE_DOUBLES,
        USD
    )

    assert (check.status, check.total) == (
        "complete",
        Decimal("910")
    )


def test_family_room_matches_the_childrens_ages():
    room = {
        "adults": 2,
        "children": [5, 9]
    }

    good = evaluate_offer(
        offer(rate(1, 400, children=(9, 5))),
        [room],
        USD
    )

    assert good.status == "complete"

    wrong = evaluate_offer(
        offer(rate(1, 400, children=(5, 12))),
        [room],
        USD
    )

    assert wrong.status == "missing_room"


def test_rooms_are_added_up_when_there_is_no_offer_total():
    check = evaluate_offer(
        offer(
            rate(1, 300),
            rate(2, 300),
            rate(3, 300),
            total=None
        ),
        THREE_DOUBLES,
        USD
    )

    assert (check.status, check.total) == (
        "complete",
        Decimal("900")
    )


def test_offer_missing_a_requested_room():
    check = evaluate_offer(
        offer(rate(1, 300), rate(2, 300)),
        THREE_DOUBLES,
        USD
    )

    assert check.status == "missing_room"
    assert check.total is None


def test_rate_for_other_guests_does_not_cover_the_room():
    check = evaluate_offer(
        offer(
            rate(1, 300),
            rate(2, 300),
            rate(3, 150, adults=1)
        ),
        THREE_DOUBLES,
        USD
    )

    assert check.status == "missing_room"


@pytest.mark.parametrize(
    "bad_offer",
    [
        offer(
            rate(1, 300),
            rate(2, 300),
            rate(3, 300, currency="EUR")
        ),
        offer(
            rate(1, 300),
            rate(2, 300),
            rate(3, 300),
            currency="EUR"
        ),
        offer(
            rate(1, 300),
            rate(2, 300),
            rate(3, 300, currency=None)
        ),
    ],
)
def test_unverifiable_currency_is_not_priced(bad_offer):
    check = evaluate_offer(
        bad_offer,
        THREE_DOUBLES,
        USD
    )

    assert check.status == "unverified"
    assert check.total is None


def test_unknown_mandatory_charges_are_not_priced():
    check = evaluate_offer(
        offer(rate(1, 300, fees=MISSING)),
        [DOUBLE],
        USD
    )

    assert check.status == "unverified"


@pytest.mark.parametrize(
    "fees",
    [
        [
            {
                "included": False,
                "description": "resort fee",
                "amount": None,
                "currency": USD
            }
        ],
        [fee(40, False, currency="EUR")],
        [
            {
                "description": "city tax",
                "amount": Decimal("40"),
                "currency": USD
            }
        ],
    ],
)
def test_incomplete_mandatory_charges_are_not_priced(fees):
    check = evaluate_offer(
        offer(rate(1, 300, fees=fees)),
        [DOUBLE],
        USD
    )

    assert check.status == "unverified"


def test_charges_paid_at_the_hotel_are_added_once():
    fees = [
        fee(25, True),
        fee(40, False)
    ]

    check = evaluate_offer(
        offer(
            rate(1, 300, fees=fees),
            rate(2, 300, fees=[fee(50, False)])
        ),
        [DOUBLE, DOUBLE],
        USD
    )

    assert (check.status, check.total) == (
        "complete",
        Decimal("690")
    )


@pytest.mark.parametrize(
    "bad_offer",
    [
        offer(
            rate(1, 300),
            rate(2, 300),
            total=500
        ),
        offer(
            rate(1, 300),
            rate(1, 300)
        ),
        offer(
            rate(1, 300),
            rate(2, 300),
            rate(3, 300)
        ),
        offer(
            rate(1, 0),
            rate(2, 300)
        ),
        offer(
            rate(1, "abc"),
            rate(2, 300),
            total=None
        ),
    ],
)
def test_unreliable_totals_are_not_priced(bad_offer):
    assert evaluate_offer(
        bad_offer,
        [DOUBLE, DOUBLE],
        USD
    ).status == "unverified"


# --- The whole search ---------------------------------------------------------


def test_six_adults_in_three_rooms_are_ranked_by_score_then_price(liteapi):
    liteapi(
        {
            "data": [
                {
                    "hotelId": "cheap",
                    "roomTypes": [
                        offer(
                            rate(1, 200),
                            rate(2, 200),
                            rate(3, 200)
                        )
                    ]
                },
                {
                    "hotelId": "dear",
                    "roomTypes": [
                        offer(
                            rate(1, 300),
                            rate(2, 300),
                            rate(3, 300)
                        )
                    ]
                },
                {
                    "hotelId": "best",
                    "roomTypes": [
                        offer(
                            rate(1, 350),
                            rate(2, 350),
                            rate(3, 350)
                        )
                    ]
                },
            ]
        },
        {
            "cheap": details("Cheap", rating="8.0"),
            "dear": details("Dear", rating="8.0"),
            "best": details("Best", rating="9.1"),
        },
    )

    outcome = find_hotels(
        search_request(),
        required_stars=None,
        min_guest_score=None,
        budget=Decimal("2000")
    )

    assert [h["hotel_id"] for h in outcome.hotels] == [
        "best",
        "cheap",
        "dear"
    ]

    assert [h["stay_total"] for h in outcome.hotels] == [
        Decimal(1050),
        Decimal(600),
        Decimal(900)
    ]

    assert outcome.verified == 3


def test_hotel_uses_its_cheapest_complete_offer(liteapi):
    liteapi(
        {
            "data": [
                {
                    "hotelId": "h1",
                    "roomTypes": [
                        offer(
                            rate(1, 100),
                            rate(2, 100)
                        ),
                        offer(
                            rate(1, 400),
                            rate(2, 400),
                            rate(3, 400)
                        ),
                        offer(
                            rate(1, 300),
                            rate(2, 300),
                            rate(3, 300)
                        ),
                    ]
                }
            ]
        },
        {"h1": details("One")},
    )

    outcome = find_hotels(
        search_request(),
        required_stars=None,
        min_guest_score=None,
        budget=Decimal("5000")
    )

    assert outcome.hotels[0]["stay_total"] == Decimal(900)


def test_complete_offer_over_the_budget_is_left_out(liteapi):
    fake = liteapi(
        {
            "data": [
                {
                    "hotelId": "h1",
                    "roomTypes": [
                        offer(
                            rate(1, 300, fees=[fee(50, False)]),
                            rate(2, 300),
                            rate(3, 300)
                        ),
                    ]
                }
            ]
        },
        {"h1": details("One")},
    )

    outcome = find_hotels(
        search_request(),
        required_stars=None,
        min_guest_score=None,
        budget=Decimal("920")
    )

    assert outcome.hotels == []
    assert outcome.verified == 1

    assert fake.city_calls == [
        ("/data/cities?countryCode=US", None)
    ]

    assert fake.calls[0] == (
        "/hotels/rates",
        search_request()
    )


def test_hotels_with_only_partial_offers_count_as_no_availability(liteapi):
    liteapi(
        {
            "data": [
                {
                    "hotelId": "h1",
                    "roomTypes": [
                        offer(rate(1, 300), rate(2, 300))
                    ]
                }
            ]
        }
    )

    outcome = find_hotels(
        search_request(),
        required_stars=None,
        min_guest_score=None,
        budget=Decimal("5000")
    )

    assert outcome.no_availability
    assert outcome.partial == 1
    assert outcome.hotels == []


def test_unverifiable_hotels_are_counted_not_shown(liteapi):
    fake = liteapi(
        {
            "data": [
                {
                    "hotelId": "h1",
                    "roomTypes": [
                        offer(
                            rate(1, 300),
                            rate(2, 300),
                            rate(3, 300, currency="EUR")
                        ),
                    ]
                }
            ]
        }
    )

    outcome = find_hotels(
        search_request(),
        required_stars=None,
        min_guest_score=None,
        budget=Decimal("5000")
    )

    assert outcome.hotels == []
    assert outcome.unverified == 1
    assert not outcome.no_availability
    assert len(fake.calls) == 1


def test_no_availability_code(liteapi):
    liteapi(
        {
            "error": {
                "code": 2001,
                "message": "no availability found"
            }
        }
    )

    outcome = find_hotels(
        search_request(),
        required_stars=None,
        min_guest_score=None,
        budget=Decimal("5000")
    )

    assert outcome.no_availability
    assert outcome.hotels == []


@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (
            {"error": {"code": 4002, "message": "invalid occupancies"}},
            "rejected"
        ),
        (
            {"error": {"code": 4011, "message": "suppliers communication error"}},
            "timeout"
        ),
        (
            {"error": {"code": 500, "message": "boom"}},
            "provider"
        ),
        ({"data": None}, "provider"),
        (["not", "an", "object"], "provider"),
    ],
)
def test_provider_errors_are_typed(liteapi, response, kind):
    liteapi(response)

    with pytest.raises(HotelSearchError) as error:
        find_hotels(
            search_request(),
            required_stars=None,
            min_guest_score=None,
            budget=Decimal("5000")
        )

    assert error.value.kind == kind


# --- The HTTP call ------------------------------------------------------------


@pytest.fixture
def fake_key(monkeypatch):
    monkeypatch.setenv("LITEAPI_KEY", "test-key-not-real")


def raise_from_urlopen(monkeypatch, exc):
    def urlopen(request, timeout):
        raise exc

    monkeypatch.setattr(hotel_api, "urlopen", urlopen)


@pytest.mark.parametrize(
    "exc",
    [
        TimeoutError("timed out"),
        URLError(TimeoutError("timed out"))
    ]
)
def test_timeouts_are_reported_as_timeouts(monkeypatch, fake_key, exc):
    raise_from_urlopen(monkeypatch, exc)

    with pytest.raises(HotelSearchError) as error:
        call_liteapi("/hotels/rates", {})

    assert error.value.kind == "timeout"


def test_http_400_with_occupancy_error_is_rejected(monkeypatch, fake_key):
    body = io.BytesIO(
        json.dumps({
            "error": {
                "code": 4002,
                "message": "bad occupancies"
            }
        }).encode()
    )

    raise_from_urlopen(
        monkeypatch,
        HTTPError("url", 400, "Bad Request", {}, body)
    )

    with pytest.raises(HotelSearchError) as error:
        call_liteapi("/hotels/rates", {})

    assert error.value.kind == "rejected"
    assert "test-key" not in str(error.value)


def test_missing_key_is_a_provider_error(monkeypatch):
    monkeypatch.delenv("LITEAPI_KEY", raising=False)

    with pytest.raises(HotelSearchError) as error:
        call_liteapi("/hotels/rates", {})

    assert error.value.kind == "provider"


# --- Through /chat ------------------------------------------------------------


NY_TRIP = (
    "4 days in New York from June 10, 6 adults, "
    "3000 USD total with 1500 USD for the hotel"
)

NY_WITH_GUEST = f"I am Egyptian. {NY_TRIP}"

NY_UPDATES = dict(
    region="New York",
    country="United States",
    start_date="2027-06-10",
    num_days=4,
    party_size=6,
    budget_amount=3000,
    accommodation_budget_amount=1500,
    budget_currency="USD"
)


def send(client, message, session="session_hotels"):
    response = client.post(
        "/chat",
        json={
            "session_id": session,
            "message": message
        }
    )

    assert response.status_code == 200, response.text

    return response.json()


@pytest.fixture
def ny_chat(client, fake_llm):
    fake_llm.answers.update({
        NY_TRIP: trip(**NY_UPDATES),
        NY_WITH_GUEST: trip(**NY_UPDATES, guest_nationality="Egyptian"),
        "3 rooms, 2 adults each": trip(
            rooms=[{"count": 3, "adults": 2}]
        ),
    })

    return client


def three_room_hotels():
    return (
        {
            "data": [
                {
                    "hotelId": "h1",
                    "roomTypes": [
                        offer(
                            rate(1, 300),
                            rate(2, 300),
                            rate(3, 300)
                        )
                    ]
                }
            ]
        },
        {"h1": details("Hotel One")},
    )


def test_confirmed_trip_without_rooms_asks_before_searching(ny_chat, liteapi):
    fake = liteapi(*three_room_hotels())

    send(ny_chat, NY_WITH_GUEST)
    body = send(ny_chat, "yes")

    assert body["status"] == "confirmed"
    assert body["reply"] == ROOMS_NEEDED_REPLY
    assert ROOMS_QUESTION in body["reply"]
    assert body["hotels"] == []
    assert fake.calls == []
    assert fake.city_calls == []
    assert fake.currency_calls == []


def test_six_adults_in_three_rooms_through_chat(ny_chat, liteapi):
    fake = liteapi(*three_room_hotels())

    send(ny_chat, NY_WITH_GUEST)

    body = send(ny_chat, "3 rooms, 2 adults each")

    assert "3 rooms, 2 adults each" in body["reply"]

    body = send(ny_chat, "yes")

    assert fake.rates_body["occupancies"] == [
        {"adults": 2, "children": []}
    ] * 3

    assert (
        fake.rates_body["checkin"],
        fake.rates_body["checkout"]
    ) == (
        "2027-06-10",
        "2027-06-13"
    )

    assert body["status"] == "confirmed"

    assert body["reply"].startswith(
        "Trip confirmed. I found 1 matching hotel offer(s)."
    )

    assert "3 rooms, 2 adults each" in body["reply"]

    assert [set(h) for h in body["hotels"]] == [
        {
            "hotel_id",
            "name",
            "stars",
            "guest_score",
            "stay_total",
            "currency",
            "address",
            "latitude",
            "longitude",
            "offer_id",
        }
    ]

    assert Decimal(
        body["hotels"][0]["stay_total"]
    ) == Decimal(900)

    assert body["trip_spec"]["rooms"] == [
        {"adults": 2, "children_ages": []}
    ] * 3


def test_family_room_through_chat(client, fake_llm, liteapi):
    family = (
        "I am Egyptian. "
        "4 days in New York from June 10, 3000 USD total "
        "with 1500 USD for the hotel, "
        "one room for 2 adults and our kids aged 5 and 9"
    )

    fake_llm.answers[family] = trip(
        **{**NY_UPDATES, "party_size": 4, "guest_nationality": "Egyptian"},
        rooms=[
            {
                "adults": 2,
                "children_ages": [5, 9]
            }
        ]
    )

    fake = liteapi(
        {
            "data": [
                {
                    "hotelId": "h1",
                    "roomTypes": [
                        offer(rate(1, 700, children=(5, 9)))
                    ]
                }
            ]
        },
        {"h1": details("Family Inn")},
    )

    send(client, family)
    body = send(client, "yes")

    assert fake.rates_body["occupancies"] == [
        {"adults": 2, "children": [5, 9]}
    ]

    assert len(body["hotels"]) == 1


@pytest.mark.parametrize(
    ("failure", "kind"),
    [
        (
            HotelSearchError("timeout", "LiteAPI timed out"),
            "timeout"
        ),
        (
            HotelSearchError("rejected", "code 4002"),
            "rejected"
        ),
        (
            HotelSearchError("provider", "LITEAPI_KEY is missing."),
            "provider"
        ),
    ],
)
def test_provider_failure_keeps_the_confirmed_trip(
    ny_chat, liteapi, failure, kind
):
    liteapi(failure)

    send(ny_chat, NY_WITH_GUEST)
    send(ny_chat, "3 rooms, 2 adults each")

    body = send(ny_chat, "yes")

    assert body["status"] == "confirmed"
    assert body["reply"] == SEARCH_FAILED_REPLIES[kind]
    assert body["hotels"] == []
    assert body["trip_spec"]["party_size"] == 6
    assert len(body["trip_spec"]["rooms"]) == 3


def test_no_group_availability_is_said_plainly(ny_chat, liteapi):
    liteapi(
        {
            "error": {
                "code": 2001,
                "message": "no availability found"
            }
        }
    )

    send(ny_chat, NY_WITH_GUEST)
    send(ny_chat, "3 rooms, 2 adults each")

    body = send(ny_chat, "yes")

    assert body["reply"] == (
        "Trip confirmed. I found no hotels with availability for 3 rooms, 2 adults each "
        "on these dates."
    )


def test_unverifiable_prices_are_not_called_within_budget(ny_chat, liteapi):
    liteapi(
        {
            "data": [
                {
                    "hotelId": "h1",
                    "roomTypes": [
                        offer(
                            rate(1, 100, fees=MISSING),
                            rate(2, 100),
                            rate(3, 100)
                        ),
                    ]
                }
            ]
        }
    )

    send(ny_chat, NY_WITH_GUEST)
    send(ny_chat, "3 rooms, 2 adults each")

    body = send(ny_chat, "yes")

    assert body["hotels"] == []
    assert "couldn't verify a complete price" in body["reply"]
    assert "fit" not in body["reply"]


def test_party_size_over_two_is_no_longer_refused_by_the_demo(
    ny_chat, liteapi
):
    liteapi(*three_room_hotels())

    send(ny_chat, NY_WITH_GUEST)
    send(ny_chat, "3 rooms, 2 adults each")

    body = send(ny_chat, "yes")

    assert "two adults in one room" not in body["reply"]


# --- Global currency support --------------------------------------------------


@pytest.mark.parametrize(
    "currency",
    ["USD", "EUR", "EGP", "JPY", "AED", "INR", "TWD", "CHF"]
)
def test_supported_hotel_currencies(liteapi, currency):
    fake = liteapi({"data": []})

    supported = chat_service.get_supported_hotel_currencies()

    assert currency in supported

    assert fake.currency_calls == [
        ("/data/currencies", None)
    ]


@pytest.mark.parametrize(
    "currency",
    ["TND", "IQD", "IRR", "LYD", "SDG"]
)
def test_unsupported_hotel_currencies(liteapi, currency):
    fake = liteapi({"data": []})

    supported = chat_service.get_supported_hotel_currencies()

    assert currency not in supported

    assert fake.currency_calls == [
        ("/data/currencies", None)
    ]


def test_currency_directory_is_cached(liteapi):
    fake = liteapi({"data": []})

    first = chat_service._supported_hotel_currencies(100)
    second = chat_service._supported_hotel_currencies(100)

    assert first == second
    assert len(fake.currency_calls) == 1


def test_currency_directory_refreshes(liteapi):
    fake = liteapi({"data": []})

    chat_service._supported_hotel_currencies(100)
    chat_service._supported_hotel_currencies(101)

    assert len(fake.currency_calls) == 2


def test_unsupported_currency_reply():
    supported = frozenset({"USD", "EUR", "GBP"})

    reply = chat_service.unsupported_currency_reply(
        "TND",
        "Rome",
        supported
    )

    assert "TND" in reply
    assert "Rome" in reply
    assert "USD" in reply
    assert "EUR" in reply
    assert "budget" in reply.lower()


@pytest.mark.parametrize("currency", ["TND", "IQD"])
def test_unsupported_currency_stops_hotel_search(
    ny_chat, fake_llm, liteapi, currency
):
    message = NY_WITH_GUEST.replace("USD", currency)

    fake_llm.answers[message] = trip(
        **{
            **NY_UPDATES,
            "budget_currency": currency,
            "guest_nationality": "Egyptian"
        }
    )

    fake = liteapi({"data": []})

    send(ny_chat, message)
    send(ny_chat, "3 rooms, 2 adults each")

    body = send(ny_chat, "yes")

    assert body["status"] == "collecting"
    assert body["hotels"] == []
    assert currency in body["reply"]
    assert "supported currency" in body["reply"]

    spec = body["trip_spec"]

    assert spec["country"] == "United States"
    assert spec["region"] == "New York"
    assert spec["party_size"] == 6
    assert spec["budget_currency"] == currency
    assert spec["budget_amount"] == 3000
    assert spec["accommodation_budget_amount"] == 1500
    assert len(spec["rooms"]) == 3

    assert fake.currency_calls == [
        ("/data/currencies", None)
    ]

    assert fake.city_calls == []
    assert fake.calls == []


# --- International hotel searches --------------------------------------------


@pytest.mark.parametrize(
    ("country_code", "city", "currency"),
    [
        ("EG", "Cairo", "EGP"),
        ("JP", "Tokyo", "JPY"),
        ("AE", "Dubai", "AED"),
        ("IT", "Rome", "EUR"),
        ("TW", "Taipei", "TWD"),
        ("JP", "Tokyo", "EGP"),
        ("IN", "Mumbai", "INR"),
        ("TR", "Istanbul", "TRY"),
    ],
)
def test_international_hotel_search(
    liteapi, country_code, city, currency
):
    fake = liteapi(
        {
            "data": [
                {
                    "hotelId": "international1",
                    "roomTypes": [
                        offer(
                            rate(1, 500, currency=currency),
                            currency=currency
                        )
                    ]
                }
            ]
        },
        {
            "international1": details(
                "International Hotel",
                stars=4,
                rating="8.9"
            )
        }
    )

    request = {
        "countryCode": country_code,
        "cityName": city,
        "currency": currency,
        "occupancies": [DOUBLE],
        "limit": 30,
    }

    outcome = find_hotels(
        request,
        required_stars=4,
        min_guest_score=7,
        budget=Decimal("1000")
    )

    assert len(outcome.hotels) == 1
    assert outcome.verified == 1
    assert outcome.unverified == 0

    hotel = outcome.hotels[0]

    assert hotel["currency"] == currency
    assert hotel["stars"] == 4
    assert hotel["guest_score"] == Decimal("8.9")
    assert hotel["stay_total"] == Decimal("500")

    assert fake.rates_body["countryCode"] == country_code
    assert fake.rates_body["cityName"] == city
    assert fake.rates_body["currency"] == currency
    assert fake.rates_body["starRating"] == [4]

    assert "starRating" not in request


@pytest.mark.parametrize("stars", [1, 2, 3, 4, 5])
def test_dynamic_star_filter(liteapi, stars):
    fake = liteapi({"data": []})

    find_hotels(
        search_request(),
        required_stars=stars,
        min_guest_score=None,
        budget=Decimal("5000")
    )

    assert fake.rates_body["starRating"] == [stars]


def test_no_star_filter_when_not_requested(liteapi):
    fake = liteapi({"data": []})

    find_hotels(
        search_request(),
        required_stars=None,
        min_guest_score=None,
        budget=Decimal("5000")
    )

    assert "starRating" not in fake.rates_body


# --- Guest nationality integration ------------------------------------------


@pytest.mark.parametrize(
    ("nationality", "expected_code"),
    [
        ("Egyptian", "EG"),
        ("Italian", "IT"),
        ("Japanese", "JP"),
        ("Indian", "IN"),
        ("British", "GB"),
        ("Taiwanese", "TW"),
    ],
)
def test_guest_nationality_sent_to_liteapi(
    ny_chat, fake_llm, liteapi, nationality, expected_code
):
    message = f"I am {nationality}. {NY_TRIP}"
    fake_llm.answers[message] = trip(**NY_UPDATES, guest_nationality=nationality)
    fake = liteapi(*three_room_hotels())

    send(ny_chat, message)
    send(ny_chat, "3 rooms, 2 adults each")
    body = send(ny_chat, "yes")

    assert body["status"] == "confirmed"
    assert body["trip_spec"]["guest_nationality"] == expected_code
    assert fake.rates_body["guestNationality"] == expected_code
    assert fake.rates_body["countryCode"] == "US"
    assert fake.rates_body["currency"] == "USD"
    assert len(body["hotels"]) == 1


def test_missing_nationality_is_not_invented(ny_chat, fake_llm, liteapi):
    fake = liteapi(*three_room_hotels())
    fake_llm.answers["Egyptian"] = trip(guest_nationality="Egyptian")

    send(ny_chat, NY_TRIP)
    body = send(ny_chat, "3 rooms, 2 adults each")
    assert body["status"] == "collecting"
    assert QUESTIONS["guest_nationality"] in body["reply"]
    assert body["trip_spec"]["guest_nationality"] is None
    assert body["hotels"] == []
    assert not fake.calls and not fake.currency_calls and not fake.city_calls

    body = send(ny_chat, "Egyptian")
    assert body["status"] == "collecting"
    assert "Egyptian nationality" in body["reply"]
    assert body["trip_spec"]["country"] == "United States"
    assert body["trip_spec"]["budget_currency"] == "USD"
    assert len(body["trip_spec"]["rooms"]) == 3
    assert not fake.calls

    body = send(ny_chat, "yes")
    assert body["status"] == "confirmed"
    assert fake.rates_body["guestNationality"] == "EG"
    assert len(body["hotels"]) == 1
