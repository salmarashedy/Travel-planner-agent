"""Picks a city's famous sights out of OpenStreetMap data, which has no measure of fame."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any

from schemas.plan import PlanPlace

# One search each, because Geoapify stops a search at about 20 seconds and then sends an
# empty list. "tourism.sights" is slower still, and its best places are in these too.
CATEGORIES = ("tourism.attraction", "entertainment.museum", "heritage")
RADIUS_METERS = 15_000
SMALLER_RADIUS_METERS = 8_000  # for when that is too slow
CUT_OFF_SECONDS = 15.0  # an empty list after this long means a search that was stopped
SEARCH_LIMIT = 500  # the most Geoapify returns at once
MAX_SIGHTS = 100

# Mappers translate the name of a place that people abroad know. Rome's Colosseum has
# over 30 translations, New York's Metropolitan Museum 4, an ordinary church none.
MIN_TRANSLATIONS = 4
TRANSLATION = re.compile(r"name:[a-z]{2,3}")

SIGHT_PLACES = {"square", "island", "islet", "locality"}  # other "places" are districts, cities, countries
WALKABLE = {"pedestrian", "footway", "steps", "path"}

# "tourism" values that aren't sights; a hotel called "The Nile" has 40 translations
NOT_SIGHTS = {
    "hotel", "hostel", "guest_house", "motel", "apartment", "chalet", "camp_site", "information",
}

# a sight this far away needs twice the fame to rank the same
FAR_METERS = 5_000

SAME_PLACE_METERS = 120
SAME_AREA_METERS = 800
# a large site has parts further apart, like "Giza Pyramids" and "Great Pyramid of Giza"
SAME_SITE_METERS = 2_000
COMMON_WORDS = {
    "basilica", "bridge", "building", "castle", "cathedral", "center", "centre", "church", "city",
    "fountain", "gallery", "garden", "great", "house", "memorial", "monument", "mosque", "museum",
    "national", "palace", "park", "royal", "saint", "square", "statue", "street", "temple",
    "theatre", "tower",
}


def meters_between(lat_a: float, lon_a: float, lat_b: float, lon_b: float) -> float:
    # flat-earth distance is exact enough within a city
    north = math.radians(lat_a - lat_b)
    east = math.radians(lon_a - lon_b) * math.cos(math.radians(lat_a))
    return 6_371_000 * math.hypot(north, east)


def distance_meters(a: PlanPlace, b: PlanPlace) -> float:
    return meters_between(a.latitude, a.longitude, b.latitude, b.longitude)


def _name_words(place: PlanPlace) -> set[str]:
    words = (word.rstrip("s") for word in re.findall(r"\w{4,}", place.name.casefold()))
    return set(words) - COMMON_WORDS


def same_area(a: PlanPlace, b: PlanPlace) -> bool:
    distance = distance_meters(a, b)
    return distance <= SAME_AREA_METERS or (
        distance <= SAME_SITE_METERS and bool(_name_words(a) & _name_words(b))
    )


def is_station(tags: dict[str, Any]) -> bool:
    return (
        tags.get("railway") == "station"
        or tags.get("building") == "train_station"
        or tags.get("historic") == "railway_station"
    )


def is_sight(tags: dict[str, Any]) -> bool:
    """False for the famous things that nobody goes to see as one stop, such as the Nile."""
    return (
        tags.get("place", "square") in SIGHT_PLACES
        and tags.get("tourism") not in NOT_SIGHTS
        # a station is only a sight if it is also marked as an attraction
        and ("tourism" in tags or not is_station(tags))
        and tags.get("boundary") not in ("administrative", "political")
        and "waterway" not in tags
        and tags.get("natural") != "water"
        and tags.get("highway", "pedestrian") in WALKABLE
    )


def rank_sights(
    found: list[tuple[PlanPlace, dict[str, Any]]], latitude: float, longitude: float
) -> list[PlanPlace]:
    """The famous sights among places and their OpenStreetMap tags, best first: the most
    famous, with a preference for those near the hotel."""
    rated = []
    for place, tags in found:
        fame = sum(1 for tag in tags if TRANSLATION.fullmatch(tag))
        if fame >= MIN_TRANSLATIONS and is_sight(tags):
            away = meters_between(latitude, longitude, place.latitude, place.longitude)
            rated.append((fame / (1 + away / FAR_METERS), place, tags.get("wikidata")))
    rated.sort(key=lambda item: -item[0])

    sights: list[PlanPlace] = []
    seen: set[str] = set()
    for _, place, wikidata in rated:
        keys = {place.id, place.name.casefold(), *([wikidata] if wikidata else [])}
        if not keys & seen:
            sights.append(place)
        seen |= keys
    return sights[:MAX_SIGHTS]


class SightPool:
    """Famous sights still to visit, spread over the city so that days differ."""

    def __init__(self, sights: list[PlanPlace], must_see: int) -> None:
        """The first `must_see` sights may also fill the afternoon next to another sight."""
        self._left = list(sights)
        self._must_see = {sight.id for sight in sights[:must_see]}
        self._used: list[PlanPlace] = []

    def _use(self, sight: PlanPlace | None) -> PlanPlace | None:
        if sight is not None:
            self._left.remove(sight)
            self._used.append(sight)
        return sight

    def next(self, fits: Callable[[PlanPlace], bool]) -> PlanPlace | None:
        """The most famous one, in a part of the city that wasn't visited yet if possible."""
        options = [sight for sight in self._left if fits(sight)]
        elsewhere = (
            sight for sight in options
            if not any(same_area(sight, used) for used in self._used)
        )
        return self._use(next(elsewhere, options[0] if options else None))

    def next_to(self, sight: PlanPlace, fits: Callable[[PlanPlace], bool]) -> PlanPlace | None:
        """Another top sight in the same area, like the Sistine Chapel after St Peter's."""
        return self._use(next(
            (
                other for other in self._left
                if other.id in self._must_see and fits(other)
                and same_area(sight, other)
            ),
            None,
        ))
