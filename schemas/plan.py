from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from schemas.chat import HotelRecommendation
from schemas.trip import Interest, TripSpec

PlaceType = Literal["restaurant", "mall", "attraction"]
SlotTimeOfDay = Literal["morning", "lunch", "afternoon", "dinner"]
CoordinateSource = Literal["hotel_coordinates", "hotel_name_geocode", "city_geocode"]


class BudgetDirectionPlaceholder(BaseModel):
    """Next-phase placeholder: lets the customer steer their remaining money toward a direction."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    priority: Literal["balanced", "food_focused", "shopping_focused", "budget_saver"] | None = None
    category_weights: dict[str, float] | None = None
    max_daily_spend: float | None = Field(default=None, gt=0)
    note: str = (
        "Next phase placeholder: allows the customer to guide their budget "
        "toward specific directions (e.g. more on food vs. shopping)."
    )


class ActivityPreferencesPlaceholder(BaseModel):
    """Lets the customer prefer or exclude activity types, and limit walking.

    Categories are an interest (history, food, nature, shopping, adventure, beaches) or
    "restaurant". Excluding "famous sights" or history leaves out the famous sight of
    each day. A relaxed pace leaves the morning free; packed is the same as balanced.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    pace: Literal["relaxed", "balanced", "packed"] = "balanced"
    preferred_categories: list[str] = Field(default_factory=list)
    excluded_categories: list[str] = Field(default_factory=list)
    max_walking_meters: int | None = Field(default=None, gt=0)
    note: str = (
        "Preferred and excluded activity types, the walking limit per day and a relaxed "
        "pace are applied whenever they are given; `enabled` is not used yet."
    )


class CheapestPathPlaceholder(BaseModel):
    """Placeholder for the future 'Cheapest Possible Path' button.

    Next phase: finds the cheapest route combining public transport, metro,
    and walking while keeping total walking distance under 5 km (5,000 m).
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    button_label: str = "Cheapest possible path"
    modes: list[str] = Field(default_factory=lambda: ["public_transport", "metro", "walk"])
    max_walking_meters: int = 5000
    total_cost_estimate: float | None = None
    total_walking_meters: int | None = None
    total_time_minutes: int | None = None
    steps: list[str] = Field(default_factory=list)
    note: str = (
        "Placeholder for the future cheapest-path button: combines public transport, "
        "metro, and walking with total walking under 5 km."
    )


class TravelLeg(BaseModel):
    """Walking and car travel estimates from the previous stop (or hotel) to this place."""

    from_place: str
    to_place: str
    walk_distance_meters: int | None = None
    walk_time_minutes: int | None = None
    drive_distance_meters: int | None = None
    drive_time_minutes: int | None = None
    # only given when the customer set a walking limit
    recommended_mode: Literal["walk", "drive"] | None = None


class AnchorHotel(BaseModel):
    hotel_id: str | None = None
    name: str
    latitude: float
    longitude: float


class PlanPlace(BaseModel):
    """Clean place object ready for the frontend UI (no raw vendor clutter)."""

    id: str
    name: str
    type: PlaceType
    address: str
    latitude: float
    longitude: float
    opening_hours: str | None = None
    website: str | None = None
    cuisine: str | None = None
    famous: bool = False  # one of the city's best-known sights


class PlanSlot(BaseModel):
    """One scheduled stop in a day's plan."""

    time_of_day: SlotTimeOfDay
    type: PlaceType
    place: PlanPlace
    travel_from_previous: TravelLeg
    estimated_cost: float | None = None


class DayPlan(BaseModel):
    """One full day in the trip plan. Totals include the way back to the hotel, and are
    None when any part of the way is unknown."""

    day: int
    date: str | None = None
    slots: list[PlanSlot] = Field(default_factory=list)
    return_to_hotel: TravelLeg | None = None
    total_walk_distance_meters: int | None = None
    total_walk_time_minutes: int | None = None
    total_drive_distance_meters: int | None = None
    total_drive_time_minutes: int | None = None
    cheapest_path: CheapestPathPlaceholder = Field(default_factory=CheapestPathPlaceholder)


class FrontendTripPlanResponse(BaseModel):
    """Clean, frontend-ready day plan only (used by POST /plan)."""

    city: str
    country: str
    num_days: int
    # "partial" means some days have free time because too few places are nearby
    status: Literal["ready", "partial"] = "ready"
    warnings: list[str] = Field(default_factory=list)
    anchor_hotel: AnchorHotel
    days: list[DayPlan] = Field(default_factory=list)
    cheapest_path: CheapestPathPlaceholder = Field(default_factory=CheapestPathPlaceholder)
    budget_direction: BudgetDirectionPlaceholder = Field(default_factory=BudgetDirectionPlaceholder)
    activity_preferences: ActivityPreferencesPlaceholder = Field(
        default_factory=ActivityPreferencesPlaceholder
    )


class TestingTripPlan(FrontendTripPlanResponse):
    """Extended day plan for the testing endpoint with extra diagnostic info."""

    places_scope: list[str] = Field(default_factory=lambda: ["restaurants", "malls"])
    coordinate_source: CoordinateSource
    available_counts: dict[str, int] = Field(default_factory=dict)


class PlanRequest(BaseModel):
    """Input for the clean frontend plan-only endpoint (POST /plan).

    Uses latitude & longitude directly when provided; falls back to geocoding hotel_name
    when coordinates are missing.
    """

    model_config = ConfigDict(extra="forbid")

    city: str = Field(min_length=1, max_length=120)
    country: str = Field(min_length=1, max_length=120)
    num_days: int = Field(ge=1, le=14)
    start_date: date | None = None
    hotel_id: str | None = None
    hotel_name: str | None = Field(default=None, max_length=200)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    radius_meters: int = Field(default=5000, ge=500, le=30000)
    interests: list[Interest] = Field(default_factory=list)
    # start each day with one of the city's best-known sights
    famous_sights: bool = True
    budget_direction: BudgetDirectionPlaceholder = Field(default_factory=BudgetDirectionPlaceholder)
    activity_preferences: ActivityPreferencesPlaceholder = Field(
        default_factory=ActivityPreferencesPlaceholder
    )

    @model_validator(mode="after")
    def _check_location_input(self) -> PlanRequest:
        has_coords = self.latitude is not None and self.longitude is not None
        has_partial_coords = (self.latitude is None) != (self.longitude is None)
        if has_partial_coords:
            raise ValueError("Provide both latitude and longitude, or omit both to use hotel_name.")
        if not has_coords and not (self.hotel_name and self.hotel_name.strip()):
            raise ValueError("Provide either (latitude and longitude) or hotel_name.")
        try:
            if self.start_date is not None:
                self.start_date + timedelta(days=self.num_days)
        except OverflowError:
            raise ValueError("start_date is too far in the future.") from None
        return self


class ChatPlanTestRequest(BaseModel):
    """Input for the full testing endpoint (POST /chat/plan/test)."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=8, max_length=100)
    message: str = Field(min_length=1, max_length=1000)
    user_id: str | None = Field(default=None, max_length=100)
    selected_hotel_id: str | None = None
    radius_meters: int = Field(default=5000, ge=500, le=30000)
    budget_direction: BudgetDirectionPlaceholder = Field(default_factory=BudgetDirectionPlaceholder)
    activity_preferences: ActivityPreferencesPlaceholder = Field(
        default_factory=ActivityPreferencesPlaceholder
    )


class ChatPlanTestResponse(BaseModel):
    """Full testing output showing all 3 stages:
    1) trip_spec (extracted JSON spec)
    2) hotels (LiteAPI hotel recommendations with lat/lon)
    3) trip_plan (day plan with restaurants, malls, walking & car travel times, and placeholders)
    """

    reply: str
    status: Literal["collecting", "confirmed", "error"]
    trip_spec: TripSpec | None
    hotels: list[HotelRecommendation] = Field(default_factory=list)
    plan_status: Literal["collecting", "ready", "partial", "unavailable"]
    plan_message: str | None = None
    trip_plan: TestingTripPlan | None = None
