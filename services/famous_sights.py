"""Picks a city's famous sights out of OpenStreetMap data, which has no measure of fame."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from typing import Any

from schemas.plan import PlanPlace

CATEGORIES = "tourism.sights,tourism.attraction,entertainment.museum,heritage"
RADIUS_METERS = 15_000
SEARCH_LIMIT = 500  # the most Geoapify returns at once
MAX_SIGHTS = 100

# Mappers translate the name of a place that people abroad know. Rome's Colosseum has
# over 30 translations, an ordinary church none.
MIN_TRANSLATIONS = 5
TRANSLATION = re.compile(r"name:[a-z]{2,3}")

SIGHT_PLACES = {"square", "island", "islet"}  # other "places" are districts, cities, countries
WALKABLE = {"pedestrian", "footway", "steps", "path"}

SAME_PLACE_METERS = 120
SAME_AREA_METERS = 800


def distance_meters(a: PlanPlace, b: PlanPlace) -> float:
    # flat-earth distance is exact enough within a city
    north = math.radians(a.latitude - b.latitude)
    east = math.radians(a.longitude - b.longitude) * math.cos(math.radians(a.latitude))
    return 6_371_000 * math.hypot(north, east)


def is_sight(tags: dict[str, Any]) -> bool:
    """False for the famous things that nobody goes to see as one stop, such as the Nile."""
    return (
        tags.get("place", "square") in SIGHT_PLACES
        and tags.get("boundary") not in ("administrative", "political")
        and "waterway" not in tags
        and tags.get("natural") != "water"
        and tags.get("highway", "pedestrian") in WALKABLE
    )


def rank_sights(found: list[tuple[PlanPlace, dict[str, Any]]]) -> list[PlanPlace]:
    """The famous sights among places and their OpenStreetMap tags, most famous first."""
    rated = []
    for place, tags in found:
        fame = sum(1 for tag in tags if TRANSLATION.fullmatch(tag))
        if fame >= MIN_TRANSLATIONS and is_sight(tags):
            rated.append((fame, place, tags.get("wikidata")))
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

    def __init__(self, sights: list[PlanPlace], num_days: int) -> None:
        self._left = list(sights)
        self._must_see = {sight.id for sight in sights[:num_days]}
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
            if all(distance_meters(sight, used) > SAME_AREA_METERS for used in self._used)
        )
        return self._use(next(elsewhere, options[0] if options else None))

    def next_to(self, sight: PlanPlace, fits: Callable[[PlanPlace], bool]) -> PlanPlace | None:
        """Another top sight in the same area, like the Sistine Chapel after St Peter's."""
        return self._use(next(
            (
                other for other in self._left
                if other.id in self._must_see and fits(other)
                and distance_meters(sight, other) <= SAME_AREA_METERS
            ),
            None,
        ))
