import json
import logging
import os
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://api.liteapi.travel/v3.0"
logger = logging.getLogger(__name__)

# error codes LiteAPI documents for POST /hotels/rates
NO_AVAILABILITY = 2001
REQUEST_REJECTED = {4000, 4002}  # bad request; 4002 covers invalid occupancies
SUPPLIER_TIMEOUT = 4011

# rounding allowed between the offer total and the sum of its room prices, per room
CENT = Decimal("0.01")


class HotelSearchError(RuntimeError):
    """The provider failed, so there is nothing to recommend.

    kind is "timeout", "rejected" (the provider refused the search, for example a
    room setup it can't handle) or "provider" (anything else).
    """

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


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


def call_liteapi(path, body=None):
    api_key = os.environ.get("LITEAPI_KEY")
    if not api_key:
        raise HotelSearchError("provider", "LITEAPI_KEY is missing.")

    headers = {
        "Accept": "application/json",
        "X-API-Key": api_key,
    }
    if body is not None:
        headers["Content-Type"] = "application/json"

    request = Request(
        BASE_URL + path,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers=headers,
    )

    try:
        with urlopen(request, timeout=30) as response:
            return json.load(response, parse_float=Decimal)
    except HTTPError as exc:
        error = _error_body(exc)
        raise HotelSearchError(
            _error_kind(error.get("code"), exc.code),
            f"LiteAPI answered HTTP {exc.code} (code {error.get('code')}) on {path}",
        ) from exc
    except TimeoutError as exc:
        raise HotelSearchError("timeout", f"LiteAPI timed out on {path}") from exc
    except URLError as exc:
        kind = "timeout" if isinstance(exc.reason, TimeoutError) else "provider"
        raise HotelSearchError(kind, f"Could not reach LiteAPI on {path}") from exc
    except ValueError as exc:
        raise HotelSearchError("provider", f"LiteAPI sent unreadable JSON on {path}") from exc


def room_occupancies(rooms) -> list[dict]:
    # LiteAPI takes one occupancy per room: adults, and children as a list of ages
    return [{"adults": room.adults, "children": list(room.children_ages)} for room in rooms]


@dataclass
class OfferCheck:
    status: str  # "complete", "missing_room" or "unverified"
    total: Decimal | None = None
    reason: str = ""


@dataclass
class HotelSearchOutcome:
    hotels: list[dict] = field(default_factory=list)  # verified, filtered and ranked
    verified: int = 0    # hotels with a complete, verified price for every room
    unverified: int = 0  # hotels with offers for every room whose price can't be verified
    partial: int = 0     # hotels whose offers leave out some of the requested rooms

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
    return amount if amount.is_finite() and amount >= 0 else None


def _money(entry, currency: str) -> Decimal | None:
    # an {"amount": ..., "currency": ...} entry, only if it is in the requested currency
    if not isinstance(entry, dict) or entry.get("currency") != currency:
        return None
    return _amount(entry.get("amount"))


def _pay_at_hotel(retail: dict, currency: str) -> Decimal | None:
    """Mandatory charges left out of retailRate.total, or None if they can't be checked.

    LiteAPI: the total includes taxes and fees marked included=true; included=false
    ones are paid at the property; taxesAndFees is null when everything is included.
    """
    if "taxesAndFees" not in retail:
        return None
    items = retail["taxesAndFees"]
    if items is None:
        return Decimal(0)
    if not isinstance(items, list):
        return None
    extra = Decimal(0)
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("included"), bool):
            return None
        if item["included"]:
            continue  # already in the total; adding it again would count it twice
        amount = _money(item, currency)
        if amount is None:
            return None
        extra += amount
    return extra


def _rate_fits(rate: dict, room: dict) -> bool:
    # when the rate says who it is for, it must be the room we asked for
    adults, children, ages = rate.get("adultCount"), rate.get("childCount"), rate.get("childrenAges")
    if adults is not None and adults != room["adults"]:
        return False
    if children is not None and children != len(room["children"]):
        return False
    if ages and (not isinstance(ages, list) or sorted(map(str, ages)) != sorted(map(str, room["children"]))):
        return False
    return True


def evaluate_offer(offer, occupancies: list[dict], currency: str) -> OfferCheck:
    """Price one offer (a LiteAPI roomType) for the whole group, or say why it can't be.

    An offer has one rate per requested room, matched by occupancyNumber (1, 2, 3...).
    """
    rates = offer.get("rates") if isinstance(offer, dict) else None
    if not isinstance(rates, list) or not rates:
        return OfferCheck("missing_room", reason="no rates")

    by_room: dict[int, dict] = {}
    for rate in rates:
        number = rate.get("occupancyNumber") if isinstance(rate, dict) else None
        if not isinstance(number, int) or isinstance(number, bool) or number in by_room:
            return OfferCheck("unverified", reason="rates are not tied to single rooms")
        by_room[number] = rate

    wanted = set(range(1, len(occupancies) + 1))
    if not wanted <= by_room.keys():
        return OfferCheck("missing_room", reason=f"no rate for rooms {sorted(wanted - by_room.keys())}")
    if by_room.keys() - wanted:
        return OfferCheck("unverified", reason="rates for rooms that were not requested")
    for number, room in enumerate(occupancies, start=1):
        if not _rate_fits(by_room[number], room):
            return OfferCheck("missing_room", reason=f"room {number} is for other guests")

    rooms_total = Decimal(0)
    at_hotel = Decimal(0)
    for number, rate in sorted(by_room.items()):
        retail = rate.get("retailRate")
        totals = retail.get("total") if isinstance(retail, dict) else None
        if not isinstance(totals, list) or len(totals) != 1:
            return OfferCheck("unverified", reason=f"room {number} has no single total")
        amount = _money(totals[0], currency)
        if amount is None or amount == 0:
            return OfferCheck("unverified", reason=f"room {number} price or currency unknown")
        extra = _pay_at_hotel(retail, currency)
        if extra is None:
            return OfferCheck("unverified", reason=f"room {number} charges at the hotel unknown")
        rooms_total += amount
        at_hotel += extra

    total = rooms_total
    if offer.get("offerRetailRate") is not None:
        # the provider's own total for the whole offer is preferred, but it must
        # agree with its rooms (the docs say they add up), or neither is reliable
        total = _money(offer["offerRetailRate"], currency)
        if total is None:
            return OfferCheck("unverified", reason="offer total or currency unknown")
        if abs(total - rooms_total) > CENT * len(by_room):
            return OfferCheck("unverified", reason="offer total disagrees with its rooms")

    return OfferCheck("complete", total=total + at_hotel)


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
    if lat is None or lon is None:
        return None, None
    return lat, lon


def find_hotels(search_request, *, required_stars, min_guest_score, budget) -> HotelSearchOutcome:
    rates_response = call_liteapi("/hotels/rates", search_request)
    if not isinstance(rates_response, dict):
        raise HotelSearchError("provider", "LiteAPI sent an unexpected rates response.")

    # LiteAPI can answer HTTP 200 with an error object instead of data
    error = rates_response.get("error")
    if error:
        code = error.get("code") if isinstance(error, dict) else None
        if code == NO_AVAILABILITY:
            return HotelSearchOutcome()
        raise HotelSearchError(_error_kind(code), f"LiteAPI rates error (code {code})")

    hotel_rates_list = rates_response.get("data")
    if not isinstance(hotel_rates_list, list):
        raise HotelSearchError("provider", "LiteAPI did not return a hotel rates list.")

    occupancies = search_request["occupancies"]
    currency = search_request["currency"]
    outcome = HotelSearchOutcome()
    priced = []

    for hotel_rates in hotel_rates_list:
        if not isinstance(hotel_rates, dict):
            continue
        hotel_id = hotel_rates.get("hotelId")
        offers = hotel_rates.get("roomTypes")
        if not isinstance(hotel_id, str) or not isinstance(offers, list) or not offers:
            continue

        checks = [evaluate_offer(offer, occupancies, currency) for offer in offers]
        totals = [check.total for check in checks if check.status == "complete"]
        if totals:
            outcome.verified += 1
            priced.append((hotel_id, min(totals)))
        elif any(check.status == "unverified" for check in checks):
            outcome.unverified += 1
            logger.info(
                "left out hotel %s, group price not verifiable: %s",
                hotel_id,
                "; ".join(sorted({c.reason for c in checks if c.status == "unverified"})),
            )
        else:
            outcome.partial += 1

    hotels = []
    failed_lookups = 0
    for hotel_id, stay_total in priced:
        query = urlencode({"hotelId": hotel_id})

        try:
            details = call_liteapi(f"/data/hotel?{query}")["data"]
        except (OSError, RuntimeError):
            failed_lookups += 1
            logger.warning(
                "Could not fetch details for hotel %s",
                hotel_id,
                exc_info=True,
            )
            continue

        latitude, longitude = _hotel_coordinates(details)
        hotels.append({
            "hotel_id": hotel_id,
            "name": details["name"],
            "stars": details.get("starRating"),
            "guest_score": details.get("rating"),
            "stay_total": stay_total,
            "currency": currency,
            "address": details.get("address"),
            "latitude": latitude,
            "longitude": longitude,
        })

    if failed_lookups and not hotels:
        raise HotelSearchError("provider", "LiteAPI hotel details lookups failed.")

    outcome.hotels = recommend_hotels(hotels, required_stars, min_guest_score, budget)
    return outcome


def recommend_hotels(hotels, required_stars, min_guest_score, budget):
    matches = []

    for hotel in hotels:
        if required_stars is not None and hotel["stars"] != required_stars:
            continue

        score = hotel["guest_score"]
        if min_guest_score is not None and (score is None or score < min_guest_score):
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
