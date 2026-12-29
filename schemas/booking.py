import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

EMAIL = re.compile(r"[^@\s]+@[^@\s.]+(\.[^@\s.]+)+")


def _printable(value: str) -> str:
    if not value.isprintable():
        raise ValueError("must not contain control characters")
    return value


def _email(value: str) -> str:
    if not EMAIL.fullmatch(value):
        raise ValueError("must be an email address")
    return _printable(value)


Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(_printable),
]
Email = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=254), AfterValidator(_email)
]


class QuoteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    offer_id: str = Field(min_length=1, max_length=20_000)


class Guest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first_name: Name
    last_name: Name


class Holder(Guest):
    email: Email


class BookingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote_id: str = Field(min_length=1, max_length=64)
    # the total the traveller saw and agreed to
    accepted_total: Decimal = Field(ge=0)
    holder: Holder
    # the lead guest of each room, in the order of the quote's rooms
    guests: list[Guest] = Field(min_length=1, max_length=50)


class BookingRoom(BaseModel):
    number: int
    adults: int | None
    children: int
    name: str | None
    board: str | None


class CancellationRule(BaseModel):
    """Cancelling after `after` costs `amount`."""

    room: int
    after: str
    timezone: str | None
    amount: Decimal
    currency: str | None
    type: str | None


class Stay(BaseModel):
    hotel_id: str | None
    hotel_name: str | None
    checkin: date | None
    checkout: date | None
    rooms: list[BookingRoom]
    total: Decimal  # pay_now + pay_at_hotel
    pay_now: Decimal
    pay_at_hotel: Decimal
    currency: str
    refundable: bool | None
    cancellation_rules: list[CancellationRule]


class QuoteResponse(Stay):
    quote_id: str
    terms_changed: bool  # meals or cancellation terms differ from the search
    test_mode: Literal[True] = True


class BookingResponse(Stay):
    booking_id: str
    status: Literal["pending", "confirmed", "cancelled", "failed"]
    provider_booking_id: str | None = None
    hotel_confirmation_code: str | None = None
    cancellation_fee: Decimal | None = None
    refund_amount: Decimal | None = None
    test_mode: Literal[True] = True
