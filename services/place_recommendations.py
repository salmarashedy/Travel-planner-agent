from __future__ import annotations

import asyncio
import logging
import os
import random
import re
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from html import unescape
from math import ceil
from time import monotonic
from typing import Any

import httpx
from opening_hours import OpeningHours

from core.cache import TTLCache
from core.config import Settings
from core.exceptions import ApplicationError
from core.metrics import GEOAPIFY, GEOAPIFY_CREDITS, PLANS, counted
from schemas.plan import (
    ActivityPreferencesPlaceholder,
    AnchorHotel,
    BudgetDirectionPlaceholder,
    CheapestPathPlaceholder,
    CoordinateSource,
    DayPlan,
    FrontendTripPlanResponse,
    PlanPlace,
    PlanSlot,
    TestingTripPlan,
    TravelLeg,
)
from services import famous_sights as sights_data
from services.famous_sights import SAME_PLACE_METERS, SightPool, distance_meters, rank_sights

logger = logging.getLogger(__name__)

GEOCODE_URL = "https://api.geoapify.com/v1/geocode/search"
PLACES_URL = "https://api.geoapify.com/v2/places"
ROUTING_URL = "https://api.geoapify.com/v1/routing"
API_NAMES = {GEOCODE_URL: "geocode", PLACES_URL: "places", ROUTING_URL: "routing"}

RESTAURANT_CATEGORY = "catering.restaurant"
MALL_CATEGORY = "commercial.shopping_mall"

# what to look for by day, per interest; food adds markets to the restaurants
# that every plan already has
INTEREST_CATEGORIES: dict[str, tuple[str, ...]] = {
    "shopping": (MALL_CATEGORY,),
    "history": ("entertainment.museum", "tourism.sights"),
    "food": ("commercial.marketplace",),
    "nature": ("leisure.park", "national_park"),
    "adventure": ("entertainment.theme_park", "entertainment.water_park", "entertainment.activity_park"),
    "beaches": ("beach",),
}
DEFAULT_INTERESTS = ("shopping",)

# other words people may use for a kind of place, in either preference list
CATEGORY_WORDS = {
    "mall": "shopping", "malls": "shopping", "museum": "history", "museums": "history",
    "park": "nature", "parks": "nature", "beach": "beaches", "market": "food", "markets": "food",
    "restaurants": "restaurant",
}
RESTAURANT = "restaurant"
FAMOUS = "famous sights"
FAMOUS_WORDS = {FAMOUS, "famous", "sights", "landmarks", "landmark", "attractions"}

MEALS = ("lunch", "dinner")
SLOT_TIMES = {
    "morning": time(10, 30),
    "lunch": time(13, 0),
    "afternoon": time(15, 30),
    "dinner": time(19, 30),
}

MAX_ATTEMPTS = 3
RETRY_DELAY = 0.3  # seconds, doubled each time
RETRY_STATUSES = {500, 502, 503, 504}
# the free plan allows about 5 requests a second
MAX_PARALLEL_REQUESTS = 4
CACHE_SECONDS = 24 * 3600
SIGHTS_CACHE_SECONDS = 7 * 24 * 3600
SIGHTS_TIMEOUT = 40.0  # seconds; Geoapify itself stops at about 20
MAX_PLACES = 300


class PlanServiceError(ApplicationError):
    """Raised when Geoapify cannot be reached or returns an invalid response."""

    def __init__(self, message: str, status_code: int = 503) -> None:
        super().__init__(message, status_code=status_code)


class RequestRefused(PlanServiceError):
    """Geoapify can't answer this request, for example because no road leads to an island."""


def _seconds_to_minutes(seconds: float | int | None) -> int | None:
    if seconds is None:
        return None
    if seconds <= 0:
        return 0
    return max(1, round(float(seconds) / 60.0))


def _to_meters(distance: float | int | None) -> int | None:
    if distance is None:
        return None
    return max(0, round(float(distance)))


def _sum_optional(values: list[int | None]) -> int | None:
    # one unknown leg makes the total unknown; a partial sum would look too short
    return None if not values or None in values else sum(values)


def _coordinate(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def is_open(place: PlanPlace, moment: datetime | None) -> bool:
    """False only when the listed hours say closed; no or unreadable hours count as open."""
    if moment is None or not place.opening_hours:
        return True
    try:
        return not OpeningHours(place.opening_hours).is_closed(moment)
    except Exception:  # the parser has its own error types; the hours are free text
        return True


def chosen_interests(
    interests: Sequence[str], preferences: ActivityPreferencesPlaceholder
) -> tuple[list[str], set[str], list[str]]:
    """What to do by day, what is excluded, and notes about what we ignored."""
    ignored: list[str] = []

    def read(words: list[str]) -> list[str]:
        known = []
        for word in words:
            text = word.strip().lower()
            text = CATEGORY_WORDS.get(text, text)
            if text in FAMOUS_WORDS:
                text = FAMOUS
            if text in INTEREST_CATEGORIES or text in (RESTAURANT, FAMOUS):
                known.append(text)
            else:
                ignored.append(word)
        return known

    excluded = set(read(preferences.excluded_categories))
    wanted = list(dict.fromkeys([*read(preferences.preferred_categories), *interests]))
    wanted = [i for i in wanted if i not in (RESTAURANT, FAMOUS)]
    kept = [i for i in wanted or DEFAULT_INTERESTS if i not in excluded]
    notes = []
    if ignored:
        notes.append(f"These activity types aren't supported and were ignored: {', '.join(ignored)}.")
    return kept, excluded, notes


class PlacePool:
    """Places still to visit, nearest first. Restaurants may repeat once all were used."""

    def __init__(
        self, places: list[PlanPlace], repeat: bool = False, visited: list[PlanPlace] | None = None
    ) -> None:
        self._visited = visited if visited is not None else []
        self._left = list(places)
        self._used: list[PlanPlace] = []
        self._repeat = repeat

    def _seen(self, place: PlanPlace) -> bool:
        """True if a famous sight of an earlier stop was this place, or a part of it."""
        return any(
            place.id == other.id
            or (
                other.famous
                and place.type == "attraction"
                and distance_meters(place, other) <= SAME_PLACE_METERS
            )
            for other in self._visited
        )

    def take(self, moment: datetime | None, today: set[str]) -> PlanPlace | None:
        for place in self._left:
            if place.id not in today and is_open(place, moment) and not self._seen(place):
                self._left.remove(place)
                self._used.append(place)
                return place
        if self._repeat:
            for place in self._used:  # longest ago first
                if place.id not in today and is_open(place, moment):
                    self._used.remove(place)
                    self._used.append(place)
                    return place
        return None


class ActivityPools:
    """One pool per interest, used in turn so that no interest crowds out the others."""

    def __init__(self, pools: list[PlacePool]) -> None:
        self._pools = pools

    def take(self, moment: datetime | None, today: set[str]) -> PlanPlace | None:
        for index, pool in enumerate(self._pools):
            place = pool.take(moment, today)
            if place is not None:
                self._pools.append(self._pools.pop(index))
                return place
        return None


def recommend_modes(legs: list[TravelLeg], max_walking_meters: int | None) -> None:
    """Walk the shortest legs until the day's walking limit is used up, and drive the rest."""
    if max_walking_meters is None:
        return
    walked = 0
    known = [leg for leg in legs if leg.walk_distance_meters is not None]
    for leg in sorted(known, key=lambda leg: leg.walk_distance_meters):
        if walked + leg.walk_distance_meters <= max_walking_meters:
            walked += leg.walk_distance_meters
            leg.recommended_mode = "walk"
        else:
            leg.recommended_mode = "drive"
    for leg in legs:
        if leg.walk_distance_meters is None:
            leg.recommended_mode = "drive"  # can't show that it fits the limit


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str | None:
    # map data holds some names in HTML, such as "9/11 Memorial &amp; Museum"
    return unescape(value).strip() or None if isinstance(value, str) else None


def _osm_tags(props: dict[str, Any]) -> dict[str, Any]:
    return _dict(_dict(props.get("datasource")).get("raw"))


def _read_place(props: dict[str, Any], place_type: str, fallback_id: str) -> PlanPlace | None:
    name = _text(props.get("name"))
    lat, lon = _coordinate(props.get("lat")), _coordinate(props.get("lon"))
    if name is None or lat is None or lon is None:
        return None
    tags = _osm_tags(props)
    return PlanPlace(
        id=str(props.get("place_id") or fallback_id),
        name=name,
        type=place_type,  # type: ignore[arg-type]
        address=_text(props.get("formatted")) or _text(props.get("address_line2")) or "",
        latitude=lat,
        longitude=lon,
        opening_hours=_text(props.get("opening_hours")) or _text(tags.get("opening_hours")),
        website=_text(props.get("website")) or _text(tags.get("website")),
        cuisine=(_text(_dict(props.get("catering")).get("cuisine")) or _text(tags.get("cuisine")))
        if place_type == "restaurant" else None,
    )


def credits_used(url: str, params: dict[str, Any], data: dict[str, Any]) -> int:
    """What an answer costs, by geoapify.com/pricing-details; the answer itself doesn't say."""
    if url == ROUTING_URL:
        return params["waypoints"].count("|")  # one for each leg
    if url == PLACES_URL and params["limit"] > 20:
        return 1 + ceil(len(data.get("features") or []) / 20)
    return 1


class GeoapifyPlanService:
    """Builds day-by-day plans anchored on hotel coordinates, with walking & driving
    travel times between every consecutive stop and back to the hotel.
    """

    def __init__(
        self,
        api_key: str | None = None,
        timeout: float = 20.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._configured_api_key = api_key
        self.timeout = timeout
        self._client = client
        self._cache = TTLCache(ttl=CACHE_SECONDS, max_size=2000)
        self._sights_cache = TTLCache(ttl=SIGHTS_CACHE_SECONDS, max_size=500)

    def _api_key(self) -> str:
        key = (self._configured_api_key or os.environ.get("GEOAPIFY_API_KEY") or "").strip()
        if not key:
            raise PlanServiceError(
                "GEOAPIFY_API_KEY is missing. Set it in your .env file to generate daily plans."
            )
        return key

    async def _get(self, url: str, query: dict[str, Any], timeout: float) -> httpx.Response:
        if self._client is not None:
            return await self._client.get(url, params=query, timeout=timeout)
        async with httpx.AsyncClient(timeout=timeout) as client:
            return await client.get(url, params=query)

    async def _get_json(
        self,
        url: str,
        params: dict[str, Any],
        *,
        timeout: float | None = None,
        keep: bool = True,
    ) -> dict[str, Any]:
        cache_key = (url, tuple(sorted(params.items())))
        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        data = await self._fetch(url, params, timeout or self.timeout)
        if keep:
            self._cache.set(cache_key, data)
        return data

    async def _fetch(self, url: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
        """Ask Geoapify, and count how it went."""
        result = "error"
        try:
            query = {**params, "apiKey": self._api_key()}
            for attempt in range(MAX_ATTEMPTS):
                last = attempt == MAX_ATTEMPTS - 1
                try:
                    response = await self._get(url, query, timeout)
                except httpx.TimeoutException as exc:
                    result = "timeout"
                    raise PlanServiceError("Geoapify took too long to answer.") from exc
                except httpx.HTTPError as exc:
                    if last:
                        # the error text can hold the URL, and with it the key
                        raise PlanServiceError(
                            f"Could not reach Geoapify ({type(exc).__name__})."
                        ) from exc
                else:
                    if response.status_code not in RETRY_STATUSES or last:
                        break
                await asyncio.sleep(RETRY_DELAY * 2**attempt * random.uniform(0.5, 1.5))

            if response.status_code == 401:
                raise PlanServiceError("Geoapify rejected GEOAPIFY_API_KEY (HTTP 401).")
            if response.status_code == 429:
                result = "limit"
                raise PlanServiceError("The Geoapify request limit was reached (HTTP 429).")
            if response.status_code == 400:
                result = "refused"
                raise RequestRefused(f"Geoapify returned HTTP 400 on {url}.")
            if response.status_code >= 400:
                raise PlanServiceError(
                    f"Geoapify returned HTTP {response.status_code} on {url}."
                )

            try:
                data = response.json()
            except ValueError as exc:
                raise PlanServiceError("Geoapify returned unreadable JSON.") from exc
            if not isinstance(data, dict):
                raise PlanServiceError("Geoapify returned an unexpected JSON payload.")
            result = "ok"
            GEOAPIFY_CREDITS.inc(credits_used(url, params, data))
            return data
        finally:
            GEOAPIFY.labels(API_NAMES[url], result).inc()

    async def _geocode_text(self, text: str) -> tuple[float, float] | None:
        data = await self._get_json(
            GEOCODE_URL,
            {"text": text, "format": "json", "limit": 1},
        )
        results = data.get("results") or []
        if not results or not isinstance(results[0], dict):
            return None
        lat, lon = _coordinate(results[0].get("lat")), _coordinate(results[0].get("lon"))
        if lat is None or lon is None:
            return None
        return lat, lon

    async def resolve_anchor(
        self,
        *,
        city: str,
        country: str,
        hotel_id: str | None = None,
        hotel_name: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> tuple[AnchorHotel, CoordinateSource]:
        """Count on hotel (latitude, longitude) first; fall back to hotel_name geocoding if missing."""
        display_name = (hotel_name or "").strip() or f"{city} Center"

        if latitude is not None and longitude is not None:
            return (
                AnchorHotel(
                    hotel_id=hotel_id,
                    name=display_name,
                    latitude=latitude,
                    longitude=longitude,
                ),
                "hotel_coordinates",
            )

        if hotel_name and hotel_name.strip():
            query = ", ".join(part for part in (hotel_name.strip(), city.strip(), country.strip()) if part)
            coords = await self._geocode_text(query)
            if coords is not None:
                return (
                    AnchorHotel(
                        hotel_id=hotel_id,
                        name=hotel_name.strip(),
                        latitude=coords[0],
                        longitude=coords[1],
                    ),
                    "hotel_name_geocode",
                )

        city_query = ", ".join(part for part in (city.strip(), country.strip()) if part)
        city_coords = await self._geocode_text(city_query)
        if city_coords is None:
            raise PlanServiceError(f"Could not find coordinates for {display_name!r} or {city_query!r}.")

        return (
            AnchorHotel(
                hotel_id=hotel_id,
                name=display_name,
                latitude=city_coords[0],
                longitude=city_coords[1],
            ),
            "city_geocode",
        )

    async def _search_category(
        self,
        *,
        latitude: float,
        longitude: float,
        radius_meters: int,
        category: str,
        place_type: str,
        limit: int,
        conditions: str = "",
    ) -> list[PlanPlace]:
        # Geoapify Places API takes lon,lat order for circle filter & proximity bias
        data = await self._get_json(
            PLACES_URL,
            {
                "categories": category,
                "filter": f"circle:{longitude},{latitude},{radius_meters}",
                "bias": f"proximity:{longitude},{latitude}",
                "limit": limit,
                # every condition must be met
                **({"conditions": conditions} if conditions else {}),
            },
        )
        features = data.get("features") or []
        seen: set[str] = set()
        places: list[PlanPlace] = []

        for feature in features:
            props = feature.get("properties") if isinstance(feature, dict) else None
            if not isinstance(props, dict) or not isinstance(props.get("name"), str):
                continue
            name = props["name"].strip()
            if not name:
                continue
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)

            place = _read_place(props, place_type, f"{place_type}_{len(places) + 1}")
            if place is not None:
                places.append(place)
        return places

    async def _search_sights(self, latitude: float, longitude: float) -> list[PlanPlace]:
        # about 1 km is close enough, and lets hotels in one area share the answer
        latitude, longitude = round(latitude, 2), round(longitude, 2)
        cached = self._sights_cache.get((latitude, longitude))
        if cached is not None:
            return cached
        answers = await asyncio.gather(
            *(self._sight_features(kind, latitude, longitude) for kind in sights_data.CATEGORIES),
            return_exceptions=True,
        )
        failed = [answer for answer in answers if isinstance(answer, BaseException)]
        for error in failed:
            if not isinstance(error, PlanServiceError):
                raise error
        if len(failed) == len(answers):
            raise failed[0]

        found = []
        for answer in answers:
            if isinstance(answer, BaseException):
                logger.warning("a search for famous sights failed: %s", answer)
                continue
            for feature in answer:
                props = _dict(_dict(feature).get("properties"))
                place = _read_place(props, "attraction", f"sight_{len(found)}")
                if place is None:
                    continue
                tags = _osm_tags(props)
                place.famous = True
                # the local name can be in a script that the traveller can't read
                place.name = _text(tags.get("name:en")) or place.name
                found.append((place, tags))
        sights = rank_sights(found, latitude, longitude)
        if not failed:
            self._sights_cache.set((latitude, longitude), sights)
        return sights

    async def _sight_features(self, kind: str, latitude: float, longitude: float) -> list[Any]:
        for radius in (sights_data.RADIUS_METERS, sights_data.SMALLER_RADIUS_METERS):
            started = monotonic()
            data = await self._get_json(
                PLACES_URL,
                {
                    "categories": kind,
                    # no bias: it would return the nearest places instead of the city's
                    "filter": f"circle:{longitude},{latitude},{radius}",
                    "limit": sights_data.SEARCH_LIMIT,
                },
                timeout=max(self.timeout, SIGHTS_TIMEOUT),
                keep=False,  # hundreds of places with all their tags; only the best are kept
            )
            features = data.get("features") or []
            if features or monotonic() - started < sights_data.CUT_OFF_SECONDS:
                return features
        raise PlanServiceError(f"Geoapify was too slow to find {kind} places.")

    async def _famous(self, anchor: AnchorHotel, notes: list[str]) -> list[PlanPlace]:
        try:
            return await self._search_sights(anchor.latitude, anchor.longitude)
        except PlanServiceError as exc:
            logger.warning("planning without famous sights: %s", exc)
            notes.append("The city's famous sights couldn't be loaded, so they may be missing.")
            return []

    async def _route_legs(
        self,
        waypoints: list[tuple[float, float]],
        mode: str,
    ) -> list[tuple[int | None, int | None]]:
        """Fetch leg-by-leg (distance_meters, time_minutes) along waypoints for one mode."""
        leg_count = len(waypoints) - 1
        if leg_count <= 0:
            return []

        # Geoapify Routing API takes lat,lon order separated by "|"
        encoded = "|".join(f"{lat},{lon}" for lat, lon in waypoints)
        try:
            data = await self._get_json(
                ROUTING_URL,
                {"waypoints": encoded, "mode": mode},
            )
        except RequestRefused:
            if leg_count == 1:
                return [(None, None)]
            # one stop that can't be reached shouldn't cost the whole day its travel times
            legs = [await self._route_legs(waypoints[i:i + 2], mode) for i in range(leg_count)]
            return [leg for [leg] in legs]
        except PlanServiceError as exc:
            logger.warning("Geoapify routing (%s) failed, leaving leg estimates empty: %s", mode, exc)
            return [(None, None)] * leg_count

        features = data.get("features") or []
        if not features or not isinstance(features[0], dict):
            return [(None, None)] * leg_count
        props = features[0].get("properties") or {}
        legs = props.get("legs") or []

        parsed: list[tuple[int | None, int | None]] = []
        for idx in range(leg_count):
            if idx < len(legs) and isinstance(legs[idx], dict):
                parsed.append(
                    (
                        _to_meters(legs[idx].get("distance")),
                        _seconds_to_minutes(legs[idx].get("time")),
                    )
                )
            else:
                parsed.append((None, None))
        return parsed

    @counted(PLANS, result=lambda plan: plan.status)
    async def build_plan(
        self,
        *,
        city: str,
        country: str,
        num_days: int,
        start_date: date | None = None,
        hotel_id: str | None = None,
        hotel_name: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
        radius_meters: int = 5000,
        interests: Sequence[str] = (),
        famous_sights: bool = True,
        budget_direction: BudgetDirectionPlaceholder | None = None,
        activity_preferences: ActivityPreferencesPlaceholder | None = None,
        diets: Sequence[str] = (),
        cuisines: Sequence[str] = (),
    ) -> TestingTripPlan:
        """`diets` puts restaurants marked for them first; `cuisines` is a favourite now and then."""
        preferences = activity_preferences or ActivityPreferencesPlaceholder()
        activities, excluded, notes = chosen_interests(interests, preferences)
        with_restaurants = RESTAURANT not in excluded
        # most famous sights are historic, so someone who avoids history won't want them
        with_famous = famous_sights and not excluded & {FAMOUS, "history"}
        if not activities and not with_restaurants and not with_famous:
            raise PlanServiceError(
                "Every activity type is excluded, so there is nothing to plan.", status_code=422
            )

        anchor, coordinate_source = await self.resolve_anchor(
            city=city,
            country=country,
            hotel_id=hotel_id,
            hotel_name=hotel_name,
            latitude=latitude,
            longitude=longitude,
        )

        # some will be closed or unnamed, so ask for more than two per day
        limit = min(MAX_PLACES, max(20, num_days * 4))
        gate = asyncio.Semaphore(MAX_PARALLEL_REQUESTS)

        async def search(category: str, place_type: str, conditions: str = "") -> list[PlanPlace]:
            async with gate:
                return await self._search_category(
                    latitude=anchor.latitude,
                    longitude=anchor.longitude,
                    radius_meters=radius_meters,
                    category=category,
                    place_type=place_type,
                    limit=limit,
                    conditions=conditions,
                )

        async def for_diet() -> list[PlanPlace]:
            if not with_restaurants or not diets:
                return []
            try:
                # Geoapify writes gluten_free
                return await search(RESTAURANT_CATEGORY, "restaurant", ",".join(diets).replace("-", "_"))
            except PlanServiceError:
                logger.warning("could not search for restaurants for this diet")
                return []

        async def no_sights() -> list[PlanPlace]:
            return []

        suitable, famous, *found = await asyncio.gather(
            for_diet(),
            self._famous(anchor, notes) if with_famous else no_sights(),
            *([search(RESTAURANT_CATEGORY, "restaurant")] if with_restaurants else []),
            *(
                search(",".join(INTEREST_CATEGORIES[i]), "mall" if i == "shopping" else "attraction")
                for i in activities
            ),
        )
        restaurants = found.pop(0) if with_restaurants else []
        if not famous and not restaurants and not any(found):
            raise PlanServiceError(
                f"No places to visit were found within {radius_meters / 1000:g} km of {anchor.name}. "
                "Try a larger radius or other activities.",
                status_code=404,
            )

        available_counts = {"restaurants": len(restaurants)}
        for interest, places in zip(activities, found):
            available_counts["malls" if interest == "shopping" else interest] = len(places)

        if famous:
            available_counts["famous_sights"] = len(famous)

        visited: list[PlanPlace] = []
        # leave more afternoons to the interests of a traveller who named some
        has_wishes = bool(interests or preferences.preferred_categories)
        sights = SightPool(famous, num_days if has_wishes else 2 * num_days)
        diet = " and ".join(diets)
        other_meals = 0
        # with only two or three suitable places, going back beats a place that may not suit
        suitable_meals = PlacePool(suitable, repeat=True)
        favourites = PlacePool([
            place for place in restaurants
            if not diets and set(cuisines) & set(re.split(r"[;,\s]+", (place.cuisine or "").lower()))
        ])
        meals = PlacePool(restaurants, repeat=True)
        outings = ActivityPools([PlacePool(places, visited=visited) for places in found])

        slot_names = [
            name for name in SLOT_TIMES
            if (with_restaurants if name in MEALS else bool(activities or famous))
            and not (name == "morning" and preferences.pace == "relaxed")
        ]
        choices: list[list[tuple[str, PlanPlace]]] = []
        for day_index in range(num_days):
            today: set[str] = set()
            chosen = []
            first_outing = True
            sight: PlanPlace | None = None
            for name in slot_names:
                moment = (
                    datetime.combine(start_date + timedelta(days=day_index), SLOT_TIMES[name])
                    if start_date else None
                )
                if name in MEALS:
                    place = suitable_meals.take(moment, today)
                    if place is None and name == "dinner" and day_index % 2 == 0:
                        place = favourites.take(moment, today)
                    if place is None:
                        place = meals.take(moment, today)
                        other_meals += place is not None
                else:
                    def fits(option: PlanPlace) -> bool:
                        return is_open(option, moment) and all(v.id != option.id for v in visited)

                    if first_outing:
                        place = sight = sights.next(fits)
                    else:
                        place = sights.next_to(sight, fits) if sight else None
                    first_outing = False
                    place = place or outings.take(moment, today)
                    if place is not None:
                        visited.append(place)
                if place is not None:
                    today.add(place.id)
                    chosen.append((name, place))
            choices.append(chosen)

        async def route(chosen: list[tuple[str, PlanPlace]], mode: str):
            if not chosen:
                return []
            hotel = (anchor.latitude, anchor.longitude)
            stops = [(place.latitude, place.longitude) for _, place in chosen]
            async with gate:
                return await self._route_legs([hotel, *stops, hotel], mode)

        if diet and with_restaurants:
            if not suitable:
                notes.append(
                    f"No restaurant near your hotel is marked as {diet}, so please check the menus before you go."
                )
            else:
                notes.append(f"Restaurants marked as {diet} come first, because you told us about it.")
                if other_meals:
                    notes.append(f"{other_meals} meal(s) are at places without that mark, so check their menus.")
        if preferences.pace == "relaxed":
            notes.append("Mornings are free, for a relaxed pace.")

        routes = await asyncio.gather(
            *(route(chosen, mode) for chosen in choices for mode in ("walk", "drive"))
        )

        days = [
            self._day_plan(
                index + 1,
                start_date + timedelta(days=index) if start_date else None,
                chosen,
                routes[2 * index],
                routes[2 * index + 1],
                anchor,
                preferences.max_walking_meters,
            )
            for index, chosen in enumerate(choices)
        ]
        short_days = [d.day for d in days if len(d.slots) < len(slot_names)]
        if short_days:
            listed = ", ".join(map(str, short_days[:10])) + (" and more" if len(short_days) > 10 else "")
            notes.append(
                f"There weren't enough open places nearby to fill {len(short_days)} of "
                f"{num_days} days (day {listed})."
            )

        return TestingTripPlan(
            city=city,
            country=country,
            num_days=num_days,
            status="partial" if short_days else "ready",
            warnings=notes,
            anchor_hotel=anchor,
            days=days,
            cheapest_path=CheapestPathPlaceholder(),
            budget_direction=budget_direction or BudgetDirectionPlaceholder(),
            activity_preferences=preferences,
            places_scope=[
                *(["famous sights"] if famous else []),
                *(["restaurants"] if with_restaurants else []),
                *("malls" if i == "shopping" else i for i in activities),
            ],
            coordinate_source=coordinate_source,
            available_counts=available_counts,
        )

    @staticmethod
    def _day_plan(
        day: int,
        day_date: date | None,
        chosen: list[tuple[str, PlanPlace]],
        walk_legs: list[tuple[int | None, int | None]],
        drive_legs: list[tuple[int | None, int | None]],
        anchor: AnchorHotel,
        max_walking_meters: int | None,
    ) -> DayPlan:
        hotel = f"Hotel: {anchor.name}"
        stops = [hotel, *(place.name for _, place in chosen), hotel]
        legs = [
            TravelLeg(
                from_place=stops[i],
                to_place=stops[i + 1],
                walk_distance_meters=walk[0],
                walk_time_minutes=walk[1],
                drive_distance_meters=drive[0],
                drive_time_minutes=drive[1],
            )
            for i, (walk, drive) in enumerate(zip(walk_legs, drive_legs))
        ]
        recommend_modes(legs, max_walking_meters)
        return DayPlan(
            day=day,
            date=day_date.isoformat() if day_date else None,
            slots=[
                PlanSlot(
                    time_of_day=time_of_day,  # type: ignore[arg-type]
                    type=place.type,
                    place=place,
                    travel_from_previous=leg,
                )
                for (time_of_day, place), leg in zip(chosen, legs)
            ],
            return_to_hotel=legs[-1] if legs else None,
            total_walk_distance_meters=_sum_optional([leg.walk_distance_meters for leg in legs]),
            total_walk_time_minutes=_sum_optional([leg.walk_time_minutes for leg in legs]),
            total_drive_distance_meters=_sum_optional([leg.drive_distance_meters for leg in legs]),
            total_drive_time_minutes=_sum_optional([leg.drive_time_minutes for leg in legs]),
            cheapest_path=CheapestPathPlaceholder(),
        )

    @staticmethod
    def to_frontend_response(plan: TestingTripPlan) -> FrontendTripPlanResponse:
        """Strip testing-only diagnostics so the frontend gets a clean, minimal JSON payload."""
        return FrontendTripPlanResponse(
            **{name: getattr(plan, name) for name in FrontendTripPlanResponse.model_fields}
        )


def build_plan_service(settings: Settings) -> GeoapifyPlanService:
    return GeoapifyPlanService(
        api_key=settings.geoapify_api_key,
        timeout=settings.geoapify_timeout,
    )
