from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from schemas.trip import TripSpec


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=8, max_length=100)
    message: str = Field(min_length=1, max_length=1000)
    user_id: str | None = Field(default=None, max_length=100)

class HotelRecommendation(BaseModel):
    hotel_id: str
    name: str
    stars: float | None  # half stars such as 4.5 are common
    guest_score: Decimal | None
    stay_total: Decimal
    currency: str
    address: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    # what POST /bookings/quote needs; null when this stay cannot be booked here
    offer_id: str | None = None

class ChatResponse(BaseModel):
    reply: str
    trip_spec: TripSpec | None
    status: Literal["collecting", "confirmed", "error"]
    hotels: list[HotelRecommendation] = Field(default_factory=list)