"""Booking with LiteAPI's servers replaced; answers follow docs.nuitee.com and its Node SDK."""

import io
import json
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

import services.hotel_recommendations as hotel_api
from core.config import Settings, get_settings
from core.security import RateLimiter
from main import create_app
from schemas.booking import Stay
from services.booking_service import GIVE_UP_AFTER
from services.booking_store import QUOTE_TTL, open_booking_store
from services.hotel_recommendations import HotelSearchOutcome, find_hotels
from tests.test_hotel_offers import details, fee, liteapi, offer, rate, search_request  # noqa: F401

STEVE = {"first_name": "Steve", "last_name": "Doe"}
HOLDER = {**STEVE, "email": "steve@example.com"}


def prebook(*rates, price=None, **extra):
    return {"data": {
        "prebookId": "pre-1",
        "hotelId": "h1",
        "currency": "USD",
        "checkin": "2027-06-10",
        "checkout": "2027-06-13",
        "price": price,
        "cancellationChanged": False,
        "boardChanged": False,
        "roomTypes": [{"rates": [r]} for r in rates],
        **extra,
    }, "sandbox": True}


class FakeServer:
    """Stands in for LiteAPI at the network level, so URLs, methods and bodies are checked."""

    def __init__(self):
        self.prebook = prebook(rate(1, 300, fees=[fee(20, False)]), rate(2, 300))
        self.book = None  # None books normally
        self.cancel = None
        self.lookup = None
        self.booked = {}
        self.sent = []

    def __call__(self, request, timeout):
        url = urlparse(request.full_url)
        method = request.get_method()
        body = json.loads(request.data) if request.data else None
        self.sent.append((method, url.netloc, url.path, body))
        answer = self._answer(method, url, body)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(json.dumps(answer, default=float).encode())

    def _answer(self, method, url, body):
        if url.path == "/v3.0/data/hotel":
            return {"data": {"name": "Grand Test"}}
        assert url.netloc == "book.liteapi.travel"
        if (method, url.path) == ("POST", "/v3.0/rates/prebook"):
            return self.prebook
        if (method, url.path) == ("POST", "/v3.0/rates/book"):
            return self.book or {"data": self.add(body["clientReference"])}
        if (method, url.path) == ("GET", "/v3.0/bookings"):
            reference = parse_qs(url.query)["clientReference"][0]
            return self.lookup or {
                "data": [b for b in self.booked.values() if b["clientReference"] == reference]
            }
        if method == "PUT":
            booking = self.booked[url.path.rsplit("/", 1)[1]]
            if self.cancel is None:
                booking.update(status="CANCELLED_WITH_CHARGES")
                return {"data": {**booking, "cancellation_fee": 50, "refund_amount": 550}}
            return self.cancel
        if method == "GET" and url.path.startswith("/v3.0/bookings/"):
            return {"data": self.booked[url.path.rsplit("/", 1)[1]]}
        raise AssertionError(f"unexpected call: {method} {url.geturl()}")

    def add(self, reference, status="CONFIRMED"):
        booking = {"bookingId": f"b{len(self.booked) + 1}", "status": status,
                   "clientReference": reference, "hotelConfirmationCode": "HC1"}
        self.booked[booking["bookingId"]] = booking
        return booking

    def count(self, method, path):
        return sum((m, p) == (method, path) for m, _, p, _ in self.sent)


def failure(status, code=None):
    body = json.dumps({"error": {"code": code}}).encode()
    return HTTPError("https://book.liteapi.travel", status, "no", {}, io.BytesIO(body))


@pytest.fixture
def server(monkeypatch):
    fake = FakeServer()
    monkeypatch.setenv("LITEAPI_KEY", "sand_test")
    monkeypatch.setattr(hotel_api, "urlopen", fake)
    return fake


@pytest.fixture
def web(chat_service, server):
    with TestClient(create_app(chat_service, settings=Settings(BOOKING_LIMIT_PER_MINUTE=100))) as c:
        yield c


def get_quote(web):
    answer = web.post("/bookings/quote", json={"offer_id": "offer-1"})
    assert answer.status_code == 200, answer.text
    return answer.json()


def book(web, quote, **changes):
    return web.post("/bookings", json={
        "quote_id": quote["quote_id"], "accepted_total": quote["total"],
        "holder": HOLDER, "guests": [STEVE, {"first_name": " Ana ", "last_name": "Doe"}], **changes,
    })


def test_the_search_keeps_the_offer_whose_price_it_shows(liteapi):  # noqa: F811
    cheap = {**offer(rate(1, 200)), "offerId": "cheap"}
    dear = {**offer(rate(1, 300)), "offerId": "dear"}
    liteapi({"data": [{"hotelId": "h1", "roomTypes": [dear, cheap]}]}, {"h1": details("One")})
    hotel, = find_hotels(
        search_request([{"adults": 2, "children": []}]),
        required_stars=None, min_guest_score=None, budget=Decimal(1000),
    ).hotels
    assert (hotel["stay_total"], hotel["offer_id"]) == (Decimal(200), "cheap")


def test_quote_book_view_and_cancel(web, server):
    quote = get_quote(web)
    assert server.sent[0][3] == {"offerId": "offer-1", "usePaymentSdk": False}
    assert (quote["hotel_name"], quote["checkin"], quote["test_mode"]) == ("Grand Test", "2027-06-10", True)
    assert [Decimal(quote[k]) for k in ("total", "pay_now", "pay_at_hotel")] == [620, 600, 20]
    assert [room["number"] for room in quote["rooms"]] == [1, 2]
    assert web.get("/bookings").json() == []  # a quote is not a booking

    answer = book(web, quote)
    booking = answer.json()
    assert (answer.status_code, booking["status"]) == (200, "confirmed")
    assert (booking["provider_booking_id"], booking["hotel_confirmation_code"]) == ("b1", "HC1")
    sent = server.sent[-1][3]
    assert sent["payment"] == {"method": "ACC_CREDIT_CARD"}
    assert (sent["prebookId"], sent["clientReference"]) == ("pre-1", quote["quote_id"])
    assert sent["holder"] == {"firstName": "Steve", "lastName": "Doe", "email": "steve@example.com"}
    assert [(g["occupancyNumber"], g["firstName"]) for g in sent["guests"]] == [(1, "Steve"), (2, "Ana")]

    path = "/bookings/" + booking["booking_id"]
    assert web.get(path).json() == booking
    assert web.get("/bookings").json() == [booking]

    cancelled = web.post(path + "/cancel").json()
    assert (cancelled["status"], cancelled["cancellation_fee"]) == ("cancelled", "50")
    assert web.post(path + "/cancel").json() == cancelled
    assert server.count("PUT", "/v3.0/bookings/b1") == 1


@pytest.mark.parametrize("key", [None, "prod_live-key", "anything"])
def test_only_a_sandbox_key_can_book(web, server, monkeypatch, key):
    quote = get_quote(web)
    server.sent.clear()
    monkeypatch.setenv("LITEAPI_KEY", key) if key else monkeypatch.delenv("LITEAPI_KEY")
    get_settings.cache_clear()
    assert web.post("/bookings/quote", json={"offer_id": "o"}).status_code == 503
    assert book(web, quote).status_code == 503
    assert server.sent == []


@pytest.mark.parametrize("sandbox", [False, None])
def test_a_prebook_not_marked_as_a_test_is_refused(web, server, sandbox):
    server.prebook["sandbox"] = sandbox
    assert web.post("/bookings/quote", json={"offer_id": "o"}).status_code == 503


def test_booking_twice_makes_one_booking(web, server):
    quote = get_quote(web)
    assert book(web, quote).json() == book(web, quote).json()
    assert server.count("POST", "/v3.0/rates/book") == 1


def test_a_changed_price_must_be_accepted(web, server):
    quote = get_quote(web)
    answer = book(web, quote, accepted_total="600")
    assert answer.status_code == 409 and "620" in answer.json()["detail"]
    assert server.count("POST", "/v3.0/rates/book") == 0


def test_what_liteapi_charges_decides_the_price(web, server):
    server.prebook["data"]["price"] = 650
    assert Decimal(get_quote(web)["total"]) == 670


def test_an_uncheckable_price_is_not_offered(web, server):
    server.prebook = prebook(rate(1, 300, currency="EUR"))
    assert web.post("/bookings/quote", json={"offer_id": "o"}).status_code == 502


def test_terms_are_passed_on(web, server):
    rates = [rate(1, 300), rate(2, 300)]
    rates[0]["cancellationPolicies"] = {"refundableTag": "RFN", "cancelPolicyInfos": [
        {"cancelTime": "2027-06-01 00:00:00", "amount": 0, "currency": "USD"},
        {"cancelTime": "2027-06-08 00:00:00", "amount": 90, "currency": "USD", "type": "amount",
         "timezone": "GMT"}]}
    rates[1]["cancellationPolicies"] = {"refundableTag": "NRFN"}
    server.prebook = prebook(*rates, cancellationChanged=True)
    quote = get_quote(web)
    assert quote["terms_changed"] is True and quote["refundable"] is False
    assert quote["cancellation_rules"] == [{
        "room": 1, "after": "2027-06-08 00:00:00", "timezone": "GMT",
        "amount": "90", "currency": "USD", "type": "amount"}]


@pytest.mark.parametrize("changes", [
    {"guests": [STEVE]},
    {"guests": []},
    {"guests": [STEVE, {"first_name": " ", "last_name": "x"}]},
    {"holder": {**STEVE, "email": "nobody"}},
    {"holder": {**STEVE, "email": "a@b.co\n"}, "guests": [STEVE, {"first_name": "a\nb", "last_name": "x"}]},
    {"accepted_total": "NaN"},
])
def test_bad_details_are_refused_before_booking(web, server, changes):
    assert book(web, get_quote(web), **changes).status_code == 422
    assert server.count("POST", "/v3.0/rates/book") == 0


def test_other_browsers_cannot_see_or_use_a_booking(web, server):
    quote = get_quote(web)
    path = "/bookings/" + book(web, quote).json()["booking_id"]
    unused = get_quote(web)
    web.cookies.clear()
    assert book(web, unused).status_code == 404
    assert web.get(path).status_code == 404
    assert web.post(path + "/cancel").status_code == 404
    assert web.get("/bookings").json() == []


@pytest.mark.parametrize("lost", [
    URLError(TimeoutError()), ConnectionResetError(), failure(500), failure(409), failure(400, 4005)])
def test_a_lost_answer_is_looked_up_not_repeated(web, server, lost):
    quote = get_quote(web)
    server.book = lost
    server.add(quote["quote_id"])  # it was booked all the same
    booking = book(web, quote).json()
    assert (booking["status"], booking["provider_booking_id"]) == ("confirmed", "b1")
    assert server.count("POST", "/v3.0/rates/book") == 1


def test_an_unclear_booking_stays_pending_until_it_is_known(web, server, monkeypatch):
    quote = get_quote(web)
    server.book = URLError(TimeoutError())
    # a filter that LiteAPI ignores must not show someone else's booking
    server.lookup = {"data": [{"bookingId": "x", "status": "CONFIRMED", "clientReference": "other"}]}
    answer = book(web, quote)
    assert (answer.status_code, answer.json()["status"]) == (202, "pending")
    path = "/bookings/" + quote["quote_id"]
    assert web.post(path + "/cancel").status_code == 409
    assert book(web, quote).status_code == 202
    assert server.count("POST", "/v3.0/rates/book") == 1

    store = web.app.state.booking_service.store
    now = store.clock()
    monkeypatch.setattr(store, "clock", lambda: now + GIVE_UP_AFTER + 1)
    server.lookup = failure(500)  # not knowing is not the same as not booked
    assert web.get(path).json()["status"] == "pending"
    server.lookup = None
    assert web.get(path).json()["status"] == "failed"
    assert book(web, quote).status_code == 410


@pytest.mark.parametrize("refusal, status, again", [
    (failure(400), 422, 200), (failure(503), 502, 200),
    (failure(410), 410, 410), (failure(409, 2001), 410, 410)])
def test_a_clear_refusal_books_nothing(web, server, refusal, status, again):
    quote = get_quote(web)
    server.book = refusal
    assert book(web, quote).status_code == status
    assert web.get("/bookings").json() == [] or again == 410
    server.book = None
    assert book(web, quote).status_code == again


@pytest.mark.parametrize("problem, status", [
    (failure(400, 2001), 410), (failure(408), 410), ({"error": {"code": 2001}}, 410),
    (failure(408, 4016), 504), (URLError(TimeoutError()), 504),
    (failure(500), 502), (ConnectionResetError(), 502), ({"data": None}, 502)])
def test_quote_problems(web, server, problem, status):
    server.prebook = problem
    assert web.post("/bookings/quote", json={"offer_id": "o"}).status_code == status


def test_a_gone_offer_is_not_shown_from_the_cache_again(web, server):
    searches = web.app.state.chat_service._searches
    searches.set("gone", HotelSearchOutcome(hotels=[{"offer_id": "o1"}]))
    searches.set("other", HotelSearchOutcome(hotels=[{"offer_id": "o2"}]))
    server.prebook = failure(410)
    web.post("/bookings/quote", json={"offer_id": "o1"})
    assert searches.get("gone") is None and searches.get("other") is not None


def test_cancelling_problems(web, server):
    booking = book(web, get_quote(web)).json()
    path = f"/bookings/{booking['booking_id']}/cancel"
    server.cancel = failure(409, 40906)
    assert "few minutes" in web.post(path).json()["detail"]
    server.cancel = failure(409, 40901)
    assert "still confirmed" in web.post(path).json()["detail"]
    server.cancel = URLError(TimeoutError())
    assert web.post(path).status_code == 502
    server.booked["b1"]["status"] = "CANCELLED"  # it went through after all
    answer = web.post(path).json()
    assert (answer["status"], answer["cancellation_fee"]) == ("cancelled", None)


def test_access_key_limit_and_long_cookie(chat_service, server):
    settings = Settings(API_ACCESS_KEY="k", BOOKING_LIMIT_PER_MINUTE=1)
    with TestClient(create_app(chat_service, settings=settings)) as client:
        assert client.get("/bookings").status_code == 401
        client.app.state.rate_limiter = RateLimiter()
        answer = client.get("/bookings", headers={"X-API-Key": "k"})
        assert "max-age=34560000" in answer.headers["set-cookie"].lower()
        assert client.get("/bookings", headers={"X-API-Key": "k"}).status_code == 429


def test_the_browser_that_chatted_keeps_its_cookie(web):
    web.post("/chat", json={"session_id": "session_1", "message": "hi"})
    before = web.cookies["travel_client"]
    web.get("/bookings")
    assert web.cookies["travel_client"] == before


async def test_bookings_survive_a_restart_and_only_one_process_wins(tmp_path):
    url = f"sqlite:///{tmp_path}/chats.db"
    stay = Stay(hotel_id="h", hotel_name="H", checkin=None, checkout="2027-06-13", rooms=[],
                total="1", pay_now="1", pay_at_hotel="0", currency="USD", refundable=None,
                cancellation_rules=[])
    async with open_booking_store(url) as one, open_booking_store(url) as two:
        await one.add_quote("q", "me", "pre", stay)
        assert [await one.claim("q"), await two.claim("q")] == [True, False]
    async with open_booking_store(url) as later:
        assert (await later.get("q", "me")).status == "pending"
        assert await later.get("q", "you") is None

        await later.add_quote("old", "me", "pre", stay)
        now = later.clock()
        later.clock = lambda: now + QUOTE_TTL + 1
        await later.add_quote("new", "me", "pre", stay)
        assert await later.get("old", "me") is None
        assert await later.get("q", "me") is not None
