from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from typing import Any

import httpx

from core.config import Settings
from core.exceptions import ApplicationError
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

logger = logging.getLogger(__name__)

GEOCODE_URL = "https://api.geoapify.com/v1/geocode/search"
PLACES_URL = "https://api.geoapify.com/v2/places"
ROUTING_URL = "https://api.geoapify.com/v1/routing"

# Current scope: restaurants and malls only
RESTAURANT_CATEGORY = "catering.restaurant"
MALL_CATEGORY = "commercial.shopping_mall"


class PlanServiceError(ApplicationError):
    """Raised when Geoapify cannot be reached or returns an invalid response."""

    def __init__(self, message: str, status_code: int = 503) -> None:
        super().__init__(message, status_code=status_code)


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
    present = [v for v in values if v is not None]
    return sum(present) if present else None


class GeoapifyPlanService:
    """Builds day-by-day plans (restaurants & malls) anchored on hotel coordinates,
    with walking & driving travel times between every consecutive stop.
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

    def _api_key(self) -> str:
        key = (self._configured_api_key or os.environ.get("GEOAPIFY_API_KEY") or "").strip()
        if not key:
            raise PlanServiceError(
                "GEOAPIFY_API_KEY is missing. Set it in your .env file to generate daily plans."
            )
        return key

    async def _get_json(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        query = {**params, "apiKey": self._api_key()}
        try:
            if self._client is not None:
                response = await self._client.get(url, params=query, timeout=self.timeout)
            else:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.get(url, params=query)
        except httpx.HTTPError as exc:
            raise PlanServiceError(f"Could not reach Geoapify: {exc}") from exc

        if response.status_code == 401:
            raise PlanServiceError("Geoapify rejected GEOAPIFY_API_KEY (HTTP 401).")
        if response.status_code == 429:
            raise PlanServiceError("Geoapify daily free quota exceeded (HTTP 429).")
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
        return data

    async def _geocode_text(self, text: str) -> tuple[float, float] | None:
        data = await self._get_json(
            GEOCODE_URL,
            {"text": text, "format": "json", "limit": 1},
        )
        results = data.get("results") or []
        if not results:
            return None
        first = results[0]
        lat, lon = first.get("lat"), first.get("lon")
        if lat is None or lon is None:
            return None
        return float(lat), float(lon)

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
    ) -> list[PlanPlace]:
        # Geoapify Places API takes lon,lat order for circle filter & proximity bias
        data = await self._get_json(
            PLACES_URL,
            {
                "categories": category,
                "filter": f"circle:{longitude},{latitude},{radius_meters}",
                "bias": f"proximity:{longitude},{latitude}",
                "limit": limit,
            },
        )
        features = data.get("features") or []
        seen: set[str] = set()
        places: list[PlanPlace] = []

        for feature in features:
            props = feature.get("properties") if isinstance(feature, dict) else None
            if not isinstance(props, dict):
                continue
            name = (props.get("name") or "").strip()
            if not name:
                continue
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)

            lat, lon = props.get("lat"), props.get("lon")
            if lat is None or lon is None:
                continue

            datasource = props.get("datasource") if isinstance(props.get("datasource"), dict) else {}
            raw_osm = datasource.get("raw") if isinstance(datasource.get("raw"), dict) else {}
            catering = props.get("catering") if isinstance(props.get("catering"), dict) else {}

            places.append(
                PlanPlace(
                    id=str(props.get("place_id") or f"{place_type}_{len(places) + 1}"),
                    name=name,
                    type=place_type,  # type: ignore[arg-type]
                    address=props.get("formatted") or props.get("address_line2") or "",
                    latitude=float(lat),
                    longitude=float(lon),
                    opening_hours=props.get("opening_hours") or raw_osm.get("opening_hours"),
                    website=props.get("website") or raw_osm.get("website"),
                    cuisine=(catering.get("cuisine") or raw_osm.get("cuisine")) if place_type == "restaurant" else None,
                )
            )
        return places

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
        budget_direction: BudgetDirectionPlaceholder | None = None,
        activity_preferences: ActivityPreferencesPlaceholder | None = None,
    ) -> TestingTripPlan:
        anchor, coordinate_source = await self.resolve_anchor(
            city=city,
            country=country,
            hotel_id=hotel_id,
            hotel_name=hotel_name,
            latitude=latitude,
            longitude=longitude,
        )

        limit = min(40, max(10, num_days * 4))
        restaurants = await self._search_category(
            latitude=anchor.latitude,
            longitude=anchor.longitude,
            radius_meters=radius_meters,
            category=RESTAURANT_CATEGORY,
            place_type="restaurant",
            limit=limit,
        )
        malls = await self._search_category(
            latitude=anchor.latitude,
            longitude=anchor.longitude,
            radius_meters=radius_meters,
            category=MALL_CATEGORY,
            place_type="mall",
            limit=limit,
        )

        available_counts = {"restaurants": len(restaurants), "malls": len(malls)}
        rest_pool = list(restaurants)
        mall_pool = list(malls)

        days: list[DayPlan] = []
        for day_index in range(num_days):
            day_number = day_index + 1
            day_date = (start_date + timedelta(days=day_index)).isoformat() if start_date else None

            chosen: list[tuple[str, PlanPlace]] = []
            if mall_pool:
                chosen.append(("morning", mall_pool.pop(0)))
            if rest_pool:
                chosen.append(("lunch", rest_pool.pop(0)))
            if mall_pool:
                chosen.append(("afternoon", mall_pool.pop(0)))
            if rest_pool:
                chosen.append(("dinner", rest_pool.pop(0)))

            waypoints = [(anchor.latitude, anchor.longitude)] + [
                (place.latitude, place.longitude) for _, place in chosen
            ]
            walk_legs = await self._route_legs(waypoints, mode="walk")
            drive_legs = await self._route_legs(waypoints, mode="drive")

            slots: list[PlanSlot] = []
            prev_label = f"Hotel: {anchor.name}"
            for idx, (time_of_day, place) in enumerate(chosen):
                walk_dist, walk_min = walk_legs[idx]
                drive_dist, drive_min = drive_legs[idx]
                slots.append(
                    PlanSlot(
                        time_of_day=time_of_day,  # type: ignore[arg-type]
                        type=place.type,
                        place=place,
                        travel_from_previous=TravelLeg(
                            from_place=prev_label,
                            to_place=place.name,
                            walk_distance_meters=walk_dist,
                            walk_time_minutes=walk_min,
                            drive_distance_meters=drive_dist,
                            drive_time_minutes=drive_min,
                        ),
                    )
                )
                prev_label = place.name

            days.append(
                DayPlan(
                    day=day_number,
                    date=day_date,
                    slots=slots,
                    total_walk_distance_meters=_sum_optional([s.travel_from_previous.walk_distance_meters for s in slots]),
                    total_walk_time_minutes=_sum_optional([s.travel_from_previous.walk_time_minutes for s in slots]),
                    total_drive_distance_meters=_sum_optional([s.travel_from_previous.drive_distance_meters for s in slots]),
                    total_drive_time_minutes=_sum_optional([s.travel_from_previous.drive_time_minutes for s in slots]),
                    cheapest_path=CheapestPathPlaceholder(),
                )
            )

        return TestingTripPlan(
            city=city,
            country=country,
            num_days=num_days,
            anchor_hotel=anchor,
            days=days,
            cheapest_path=CheapestPathPlaceholder(),
            budget_direction=budget_direction or BudgetDirectionPlaceholder(),
            activity_preferences=activity_preferences or ActivityPreferencesPlaceholder(),
            places_scope=["restaurants", "malls"],
            coordinate_source=coordinate_source,
            available_counts=available_counts,
        )

    @staticmethod
    def to_frontend_response(plan: TestingTripPlan) -> FrontendTripPlanResponse:
        """Strip testing-only diagnostics so the frontend gets a clean, minimal JSON payload."""
        return FrontendTripPlanResponse(
            city=plan.city,
            country=plan.country,
            num_days=plan.num_days,
            anchor_hotel=plan.anchor_hotel,
            days=plan.days,
            cheapest_path=plan.cheapest_path,
            budget_direction=plan.budget_direction,
            activity_preferences=plan.activity_preferences,
        )


def build_plan_service(settings: Settings) -> GeoapifyPlanService:
    return GeoapifyPlanService(
        api_key=settings.geoapify_api_key,
        timeout=settings.geoapify_timeout,
    )
