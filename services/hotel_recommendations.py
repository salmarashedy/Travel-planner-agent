import json
import logging
import os
from decimal import Decimal
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://api.liteapi.travel/v3.0"
logger = logging.getLogger(__name__)


def call_liteapi(path, body=None):
    api_key = os.environ.get("LITEAPI_KEY")
    if not api_key:
        raise RuntimeError("LITEAPI_KEY is missing.")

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
    except TimeoutError as exc:
        raise RuntimeError(f"LiteAPI timed out on {path}") from exc


def find_hotels(search_request, *, required_stars, min_guest_score, budget):
    rates_response = call_liteapi("/hotels/rates", search_request)

    error = rates_response.get("error") or {}
    if error.get("code") == 2001:
        return []

    hotel_rates_list = rates_response.get("data")
    if not isinstance(hotel_rates_list, list):
        raise RuntimeError("LiteAPI did not return a hotel rates list.")

    hotels = []
    failed_lookups = 0
    currency = search_request["currency"]

    for hotel_rates in hotel_rates_list:
        room_types = hotel_rates.get("roomTypes") or []
        if not room_types:
            continue

        rates = room_types[0].get("rates") or []
        if not rates:
            continue

        totals = (rates[0].get("retailRate") or {}).get("total") or []
        quoted_total = next(
            (
                total for total in totals
                if total.get("currency") == currency
                and total.get("amount") is not None
            ),
            None,
        )
        if quoted_total is None:
            continue

        hotel_id = hotel_rates["hotelId"]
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

        hotels.append({
            "hotel_id": hotel_id,
            "name": details["name"],
            "stars": details.get("starRating"),
            "guest_score": details.get("rating"),
            "stay_total": Decimal(str(quoted_total["amount"])),
            "currency": currency,
        })

    if failed_lookups and not hotels:
        raise RuntimeError("LiteAPI hotel details lookups failed.")

    return recommend_hotels(hotels, required_stars, min_guest_score, budget)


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