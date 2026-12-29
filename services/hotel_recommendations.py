import json
import logging
import os
import random
import time
import unicodedata
from difflib import get_close_matches
from functools import lru_cache
from http.client import HTTPException
from time import monotonic
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from core.cache import TTLCache
from core.config import get_settings

BASE_URL = "https://api.liteapi.travel/v3.0"
BOOKING_URL = "https://book.liteapi.travel/v3.0"
logger = logging.getLogger(__name__)

# error codes LiteAPI documents for POST /hotels/rates
NO_AVAILABILITY = 2001
REQUEST_REJECTED = {4000, 4002}
SUPPLIER_TIMEOUT = 4011

# rounding allowed between the offer total and the sum of its room prices
CENT = Decimal("0.01")


MAX_ATTEMPTS = 3
RETRY_DELAY = 0.3  # seconds, doubled each time
RATE_LIMIT_DELAY = 1.0  # the same, after HTTP 429

# LiteAPI's own default; `limit` caps the hotels it looks at, not the ones available
HOTELS_SEARCHED = 200
# one details request each, so only the most promising affordable hotels get one
MAX_DETAIL_LOOKUPS = 40
DETAIL_WORKERS = 4  # LiteAPI answers 429 when asked too fast

# names, stars and addresses hardly change; prices are never cached here
_details_cache = TTLCache(ttl=24 * 3600, max_size=2000)


class HotelSearchError(RuntimeError):
    """The provider failed, so there is nothing to recommend."""

    def __init__(
        self,
        kind: str,
        message: str,
        *,
        retryable: bool = False,
        code=None,
        http_status: int | None = None,
        rate_limited: bool = False,
    ) -> None:
        super().__init__(message)
        self.rate_limited = rate_limited
        self.kind = kind
        self.retryable = retryable
        self.code = code
        self.http_status = http_status


def _error_kind(code, http_status: int | None = None) -> str:
    if code == SUPPLIER_TIMEOUT or http_status == 408:
        return "timeout"
    if code in REQUEST_REJECTED:
        return "rejected"
    return "provider"


def _error_body(exc: HTTPError) -> dict:
    try:
        error = json.loads(exc.read()).get("error")
    except (OSError, ValueError, AttributeError):
        return {}
    return error if isinstance(error, dict) else {}


def liteapi_key() -> str | None:
    # os.environ first, so a key exported by a script still wins over .env
    return os.environ.get("LITEAPI_KEY") or get_settings().liteapi_key


def call_liteapi(path, body=None):
    api_key = liteapi_key()

    if not api_key:
        raise HotelSearchError(
            "provider",
            "LITEAPI_KEY is missing. Set it in your .env file."
        )

    for attempt in range(MAX_ATTEMPTS):
        try:
            return _request_liteapi(path, body, api_key)

        except HotelSearchError as exc:
            # a search changes nothing at LiteAPI, so it is safe to send again
            if not exc.retryable or attempt == MAX_ATTEMPTS - 1:
                raise

            logger.info("retrying LiteAPI %s: %s", path, exc)
            delay = RATE_LIMIT_DELAY if exc.rate_limited else RETRY_DELAY
            time.sleep(delay * 2 ** attempt * random.uniform(0.5, 1.5))


def call_booking_api(path, body=None, *, method=None, timeout=30):
    """One call to the booking host. Never repeated here: a second one could book twice."""
    api_key = liteapi_key()

    if not api_key:
        raise HotelSearchError("provider", "LITEAPI_KEY is missing. Set it in your .env file.")

    return _request_liteapi(
        path, body, api_key, base_url=BOOKING_URL, method=method, timeout=timeout
    )


def _request_liteapi(
    path, body, api_key: str, *, base_url=BASE_URL, method=None, timeout=30
):
    headers = {
        "Accept": "application/json",
        "X-API-Key": api_key,
    }

    if body is not None:
        headers["Content-Type"] = "application/json"

    request = Request(
        base_url + path,
        data=json.dumps(body).encode("utf-8")
        if body is not None else None,
        headers=headers,
        method=method,
    )

    try:
        with urlopen(request, timeout=timeout) as response:
            return json.load(response, parse_float=Decimal)

    except HTTPError as exc:
        error = _error_body(exc)
        raise HotelSearchError(
            _error_kind(error.get("code"), exc.code),
            f"LiteAPI answered HTTP {exc.code} "
            f"(code {error.get('code')}) on {path}",
            retryable=exc.code in (429, 500, 502, 503),
            code=error.get("code"),
            http_status=exc.code,
            rate_limited=exc.code == 429,
        ) from exc

    except TimeoutError as exc:
        # already waited long enough; don't make the traveller wait again
        raise HotelSearchError(
            "timeout",
            f"LiteAPI timed out on {path}"
        ) from exc

    except URLError as exc:
        timed_out = isinstance(exc.reason, TimeoutError)
        raise HotelSearchError(
            "timeout" if timed_out else "provider",
            f"Could not reach LiteAPI on {path}",
            retryable=not timed_out,
        ) from exc

    except (HTTPException, ConnectionError) as exc:
        raise HotelSearchError(
            "provider",
            f"LiteAPI closed the connection on {path}"
        ) from exc

    except ValueError as exc:
        raise HotelSearchError(
            "provider",
            f"LiteAPI sent unreadable JSON on {path}"
        ) from exc


class CitySelectionError(HotelSearchError):
    """Only locally written prompts may be displayed to the traveller."""

    def __init__(self, prompt: str):
        super().__init__("city", prompt)


def _city_key(value: str) -> str:
    text = unicodedata.normalize("NFC", value).casefold()

    text = text.translate(
        str.maketrans({
            "’": "'",
            "‐": "-",
            "‑": "-"
        })
    )

    return " ".join(text.split())


def _latin_key(value: str) -> str:
    # Keep marks in non-Latin scripts
    result = []
    latin = False

    for char in unicodedata.normalize("NFD", value):
        if unicodedata.combining(char):
            if latin:
                continue
        else:
            latin = unicodedata.name(
                char, ""
            ).startswith("LATIN ")

        result.append(char)

    return "".join(result)


@lru_cache(maxsize=32)
def _city_index(code: str, day: int):
    # Refresh cached city data daily
    response = call_liteapi(
        "/data/cities?" + urlencode({
            "countryCode": code
        })
    )

    if not isinstance(response, dict) or response.get("error"):
        error = (
            response.get("error")
            if isinstance(response, dict)
            else None
        )

        kind = (
            "timeout"
            if isinstance(error, dict)
            and error.get("code") == SUPPLIER_TIMEOUT
            else "provider"
        )

        raise HotelSearchError(
            kind,
            "City list request failed."
        )

    rows = response.get("data")

    if not isinstance(rows, list) or not rows:
        raise HotelSearchError(
            "provider",
            "No city directory available."
        )

    exact = {}
    folded = {}

    for row in rows:
        name = (
            row.get("city")
            if isinstance(row, dict)
            else None
        )

        if not isinstance(name, str) or not name.strip():
            raise HotelSearchError(
                "provider",
                "Incomplete city directory."
            )

        name = name.strip()
        key = _city_key(name)

        exact.setdefault(key, name)
        folded.setdefault(
            _latin_key(key), {}
        )[key] = exact[key]

    return exact, folded


def resolve_city(country_code: str, city: str) -> str:
    code = (
        country_code.strip().upper()
        if isinstance(country_code, str)
        else ""
    )

    if len(code) != 2 or not code.isascii() or not code.isalpha():
        raise CitySelectionError(
            "Which country would you like to stay in?"
        )

    key = _city_key(city) if isinstance(city, str) else ""

    if not key or len(key) > 200:
        raise CitySelectionError(
            "Which city would you like to stay in?"
        )

    exact, folded = _city_index(
        code,
        int(monotonic() // 86400)
    )

    if key in exact:
        return exact[key]

    simple = _latin_key(key)
    matches = folded.get(simple, {})

    if len(matches) == 1:
        return next(iter(matches.values()))

    # "New York City" is listed as "New York"
    if not matches and simple.endswith(" city"):
        matches = folded.get(simple.removesuffix(" city"), {})

        if len(matches) == 1:
            return next(iter(matches.values()))

    if matches:
        choices = list(matches.values())[:3]

    else:
        nearby = get_close_matches(
            simple,
            folded,
            n=3,
            cutoff=0.72
        )

        choices = [
            name
            for k in nearby
            for name in folded[k].values()
        ][:3]

    prompt = (
        f"I couldn't match that city to a single "
        f"hotel destination in {code}."
    )

    if choices:
        prompt += (
            " Did you mean "
            + " or ".join(choices)
            + "?"
        )

    else:
        prompt += (
            " Please check the spelling "
            "or enter another city."
        )

    raise CitySelectionError(prompt)


def room_occupancies(rooms) -> list[dict]:
    # LiteAPI takes one occupancy per room
    return [
        {
            "adults": room.adults,
            "children": list(room.children_ages)
        }
        for room in rooms
    ]


@dataclass
class OfferCheck:
    status: str
    total: Decimal | None = None
    reason: str = ""


@dataclass
class HotelSearchOutcome:
    hotels: list[dict] = field(default_factory=list)
    verified: int = 0
    unverified: int = 0
    partial: int = 0
    missing_details: int = 0  # affordable, but the details request failed

    @property
    def no_availability(self) -> bool:
        return not self.verified and not self.unverified


def _amount(value) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None

    try:
        amount = Decimal(str(value))

    except (InvalidOperation, ValueError):
        return None

    return (
        amount
        if amount.is_finite() and amount >= 0
        else None
    )


def _money(entry, currency: str) -> Decimal | None:
    if (
        not isinstance(entry, dict)
        or entry.get("currency") != currency
    ):
        return None

    return _amount(entry.get("amount"))


def _pay_at_hotel(
    retail: dict,
    currency: str
) -> Decimal | None:
    """Calculate mandatory charges paid at the hotel."""

    if "taxesAndFees" not in retail:
        return None

    items = retail["taxesAndFees"]

    if items is None:
        return Decimal(0)

    if not isinstance(items, list):
        return None

    extra = Decimal(0)

    for item in items:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("included"), bool)
        ):
            return None

        if item["included"]:
            continue

        amount = _money(item, currency)

        if amount is None:
            return None

        extra += amount

    return extra


def _rate_fits(rate: dict, room: dict) -> bool:
    adults = rate.get("adultCount")
    children = rate.get("childCount")
    ages = rate.get("childrenAges")

    if adults is not None and adults != room["adults"]:
        return False

    if (
        children is not None
        and children != len(room["children"])
    ):
        return False

    if ages and (
        not isinstance(ages, list)
        or sorted(map(str, ages))
        != sorted(map(str, room["children"]))
    ):
        return False

    return True


def evaluate_offer(
    offer,
    occupancies: list[dict],
    currency: str
) -> OfferCheck:
    """Calculate the complete offer price for all requested rooms."""

    rates = (
        offer.get("rates")
        if isinstance(offer, dict)
        else None
    )

    if not isinstance(rates, list) or not rates:
        return OfferCheck(
            "missing_room",
            reason="no rates"
        )

    by_room: dict[int, dict] = {}

    for rate in rates:
        number = (
            rate.get("occupancyNumber")
            if isinstance(rate, dict)
            else None
        )

        if (
            not isinstance(number, int)
            or isinstance(number, bool)
            or number in by_room
        ):
            return OfferCheck(
                "unverified",
                reason="rates are not tied to single rooms"
            )

        by_room[number] = rate

    wanted = set(range(1, len(occupancies) + 1))

    if not wanted <= by_room.keys():
        return OfferCheck(
            "missing_room",
            reason=f"no rate for rooms {sorted(wanted - by_room.keys())}"
        )

    if by_room.keys() - wanted:
        return OfferCheck(
            "unverified",
            reason="rates for rooms that were not requested"
        )

    for number, room in enumerate(occupancies, start=1):
        if not _rate_fits(by_room[number], room):
            return OfferCheck(
                "missing_room",
                reason=f"room {number} is for other guests"
            )

    rooms_total = Decimal(0)
    at_hotel = Decimal(0)

    for number, rate in sorted(by_room.items()):
        retail = rate.get("retailRate")

        totals = (
            retail.get("total")
            if isinstance(retail, dict)
            else None
        )

        if not isinstance(totals, list) or len(totals) != 1:
            return OfferCheck(
                "unverified",
                reason=f"room {number} has no single total"
            )

        amount = _money(totals[0], currency)

        if amount is None or amount == 0:
            return OfferCheck(
                "unverified",
                reason=f"room {number} price or currency unknown"
            )

        extra = _pay_at_hotel(retail, currency)

        if extra is None:
            return OfferCheck(
                "unverified",
                reason=f"room {number} charges at the hotel unknown"
            )

        rooms_total += amount
        at_hotel += extra

    total = rooms_total

    if offer.get("offerRetailRate") is not None:
        total = _money(
            offer["offerRetailRate"],
            currency
        )

        if total is None:
            return OfferCheck(
                "unverified",
                reason="offer total or currency unknown"
            )

        if abs(total - rooms_total) > CENT * len(by_room):
            return OfferCheck(
                "unverified",
                reason="offer total disagrees with its rooms"
            )

    return OfferCheck(
        "complete",
        total=total + at_hotel
    )


def _coordinate(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _hotel_coordinates(details: dict) -> tuple[float | None, float | None]:
    location = details.get("location") if isinstance(details.get("location"), dict) else {}
    lat = _coordinate(location.get("latitude", details.get("latitude")))
    lon = _coordinate(location.get("longitude", details.get("longitude")))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None, None
    return lat, lon


def find_hotels(
    search_request,
    *,
    required_stars,
    min_guest_score,
    budget
) -> HotelSearchOutcome:

    if "cityName" in search_request:
        city = resolve_city(
            search_request.get("countryCode"),
            search_request["cityName"]
        )

        search_request = {
            **search_request,
            "cityName": city,
            "countryCode": (
                search_request["countryCode"].strip().upper()
            )
        }

    # Keep the caller's request unchanged.
    search_request = dict(search_request)

    # Apply the requested star rating directly through LiteAPI.
    if required_stars is not None:
        search_request["starRating"] = [required_stars]

    rates_response = call_liteapi(
        "/hotels/rates",
        search_request
    )

    if not isinstance(rates_response, dict):
        raise HotelSearchError(
            "provider",
            "LiteAPI sent an unexpected rates response."
        )

    # LiteAPI can answer HTTP 200 with an error object
    error = rates_response.get("error")

    if error:
        code = (
            error.get("code")
            if isinstance(error, dict)
            else None
        )

        if code == NO_AVAILABILITY:
            return HotelSearchOutcome()

        raise HotelSearchError(
            _error_kind(code),
            f"LiteAPI rates error (code {code})"
        )

    hotel_rates_list = rates_response.get("data")

    if not isinstance(hotel_rates_list, list):
        raise HotelSearchError(
            "provider",
            "LiteAPI did not return a hotel rates list."
        )

    occupancies = search_request["occupancies"]
    currency = search_request["currency"]

    outcome = HotelSearchOutcome()
    priced = []

    for hotel_rates in hotel_rates_list:
        if not isinstance(hotel_rates, dict):
            continue

        hotel_id = hotel_rates.get("hotelId")
        offers = hotel_rates.get("roomTypes")

        if (
            not isinstance(hotel_id, str)
            or not isinstance(offers, list)
            or not offers
        ):
            continue

        checks = [
            evaluate_offer(
                offer,
                occupancies,
                currency
            )
            for offer in offers
        ]

        complete = [
            (check.total, offer.get("offerId"))
            for check, offer in zip(checks, offers)
            if check.status == "complete"
        ]

        if complete:
            outcome.verified += 1
            total, offer_id = min(complete, key=lambda item: item[0])
            # the price shown and the offer that gets booked must belong together
            priced.append(
                (hotel_id, total, offer_id if isinstance(offer_id, str) and offer_id else None)
            )

        elif any(
            check.status == "unverified"
            for check in checks
        ):
            outcome.unverified += 1

            logger.info(
                "left out hotel %s, group price not verifiable: %s",
                hotel_id,
                "; ".join(
                    sorted({
                        c.reason
                        for c in checks
                        if c.status == "unverified"
                    })
                ),
            )

        else:
            outcome.partial += 1

    # check the price first: it needs no extra request
    affordable = [item for item in priced if item[1] <= budget]
    ratings = _listed_ratings(rates_response)
    affordable.sort(key=lambda item: (-ratings.get(item[0], Decimal(0)), item[1]))

    if len(affordable) > MAX_DETAIL_LOOKUPS:
        logger.info(
            "checking details for %d of %d affordable hotels",
            MAX_DETAIL_LOOKUPS,
            len(affordable),
        )
        affordable = affordable[:MAX_DETAIL_LOOKUPS]

    hotels = []

    if affordable:
        with ThreadPoolExecutor(max_workers=DETAIL_WORKERS) as pool:
            found = pool.map(lambda item: _hotel_record(*item, currency), affordable)
            hotels = [hotel for hotel in found if hotel is not None]

        outcome.missing_details = len(affordable) - len(hotels)

        if not hotels:
            raise HotelSearchError(
                "provider",
                "LiteAPI hotel details lookups failed."
            )

    outcome.hotels = recommend_hotels(
        hotels,
        required_stars,
        min_guest_score,
        budget
    )

    return outcome


def _listed_ratings(rates_response: dict) -> dict[str, Decimal]:
    """Guest ratings that came with the rates; only used to decide who to look up first."""
    listed = rates_response.get("hotels")
    ratings = {}

    for hotel in listed if isinstance(listed, list) else []:
        if isinstance(hotel, dict) and isinstance(hotel.get("id"), str):
            ratings[hotel["id"]] = _amount(hotel.get("rating")) or Decimal(0)

    return ratings


def _stars(value) -> float | None:
    stars = _amount(value)
    return float(stars) if stars is not None and 0 < stars <= 5 else None


def hotel_details(hotel_id: str) -> dict:
    cached = _details_cache.get(hotel_id)

    if cached is not None:
        return cached

    query = urlencode({"hotelId": hotel_id})
    response = call_liteapi(f"/data/hotel?{query}")
    details = response.get("data") if isinstance(response, dict) else None

    if not isinstance(details, dict):
        raise HotelSearchError("provider", "LiteAPI sent no hotel details.")

    _details_cache.set(hotel_id, details)
    return details


def _hotel_record(
    hotel_id: str, stay_total: Decimal, offer_id: str | None, currency: str
) -> dict | None:
    """One hotel ready to show, or None so a bad record never costs the other hotels."""
    try:
        details = hotel_details(hotel_id)

    except (OSError, RuntimeError, ValueError):
        logger.warning("Could not fetch details for hotel %s", hotel_id, exc_info=True)
        return None

    name = details.get("name")

    if not isinstance(name, str) or not name.strip():
        logger.warning("left out hotel %s: it has no name", hotel_id)
        return None

    address = details.get("address")
    latitude, longitude = _hotel_coordinates(details)

    return {
        "hotel_id": hotel_id,
        "name": name.strip(),
        "stars": _stars(details.get("starRating")),
        "guest_score": _amount(details.get("rating")),
        "stay_total": stay_total,
        "currency": currency,
        "address": address if isinstance(address, str) else None,
        "latitude": latitude,
        "longitude": longitude,
        "offer_id": offer_id,
    }


def recommend_hotels(
    hotels,
    required_stars,
    min_guest_score,
    budget
):
    matches = []

    for hotel in hotels:
        if (
            required_stars is not None
            and hotel["stars"] != required_stars
        ):
            continue

        score = hotel["guest_score"]

        if min_guest_score is not None and (
            score is None or score < min_guest_score
        ):
            continue

        price = hotel["stay_total"]

        if price is None or price > budget:
            continue

        matches.append(hotel)

    return sorted(
        matches,
        key=lambda hotel: (
            hotel["guest_score"] is None,
            -(hotel["guest_score"] or 0),
            hotel["stay_total"],
        ),
    )
