from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from schemas.country import normalize_country

Interest = Literal["history", "food", "nature", "shopping", "adventure", "beaches"]
Currency = Literal["EUR", "USD", "EGP", "GBP"]
BudgetScope = Literal["total", "per_person"]
FieldName = Literal[
    "country",
    "region",
    "start_date",
    "num_days",
    "budget_amount",
    "accommodation_budget_amount",
    "budget_currency",
    "budget_scope",
    "party_size",
    "hotel_stars",
    "min_review_score",
    "rooms",
]

ALLOWED_CURRENCIES: tuple[str, ...] = ("EUR", "USD", "EGP", "GBP")

# "$", "£", "dollars" and "pounds" are left out on purpose: they're ambiguous
CURRENCY_WORDS: dict[str, str] = {
    "€": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "us dollar": "USD",
    "us dollars": "USD",
    "egyptian pound": "EGP",
    "egyptian pounds": "EGP",
    "british pound": "GBP",
    "british pounds": "GBP",
    "sterling": "GBP",
}

# in the order the bot asks for them
REQUIRED_FIELDS: tuple[str, ...] = (
    "country",
    "start_date",
    "num_days",
    "budget_amount",
    "budget_currency",
    "party_size",
)


# children are 0 to 17; LiteAPI doesn't publish an age range, so this is ours
MAX_CHILD_AGE = 17
ChildAge = Annotated[int, Field(ge=0, le=MAX_CHILD_AGE)]


class RoomOccupancy(BaseModel):
    """One hotel room: LiteAPI takes one occupancy like this per room."""

    model_config = ConfigDict(extra="forbid")

    adults: int = Field(ge=1)
    children_ages: list[ChildAge] = Field(default_factory=list)

    @property
    def guests(self) -> int:
        return self.adults + len(self.children_ages)


class RoomRequest(BaseModel):
    """How the model reports rooms: `count` rooms that each hold the same people.

    Adults and ages are checked when they reach TripSpec, so merge can say why.
    """

    model_config = ConfigDict(extra="forbid")

    count: int = Field(default=1, ge=1)
    adults: int
    children_ages: list[int] = Field(default_factory=list)


def expand_rooms(requests: list[RoomRequest]) -> list[RoomOccupancy]:
    return [
        RoomOccupancy(adults=r.adults, children_ages=list(r.children_ages))
        for r in requests
        for _ in range(r.count)
    ]


# past start dates are allowed here on purpose, so an old chat can still load;
# merge and decide check the date instead
class TripSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    country: str | None = None
    region: str | None = None
    start_date: date | None = None
    num_days: int | None = Field(default=None, ge=1, le=60)
    budget_amount: float | None = Field(default=None, gt=0)
    accommodation_budget_amount: float | None = Field(default=None, gt=0)
    budget_currency: Currency | None = None
    budget_scope: BudgetScope = "total"
    party_size: int | None = Field(default=None, ge=1)
    hotel_stars: int | None = Field(default=None, ge=1, le=5)
    min_review_score: float | None = Field(default=None, ge=0, le=10)
    interests: list[Interest] = Field(default_factory=list)
    from_memory: list[str] = Field(default_factory=list)
    # None means not given yet; trips saved before rooms existed load as None
    rooms: list[RoomOccupancy] | None = Field(default=None, min_length=1)

    @field_validator("country")
    @classmethod
    def _normalize_country(cls, value: str | None) -> str | None:
        return None if value is None else normalize_country(value)

    @field_validator("region")
    @classmethod
    def _clean_region(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("budget_currency", mode="before")
    @classmethod
    def _normalize_currency(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        text = value.strip()
        return CURRENCY_WORDS.get(text.lower(), text.upper())

    def missing_required(self) -> list[str]:
        return [name for name in REQUIRED_FIELDS if getattr(self, name) is None]

    def is_complete(self) -> bool:
        return not self.missing_required()

    def room_issue(self) -> str | None:
        """Why the rooms don't fit the group, or None when they fit or can't be checked yet.

        A mismatch is kept rather than refused, so changing the group size later
        doesn't lose the rooms; the bot asks the user to fix them instead.
        """
        if self.rooms is None or self.party_size is None:
            return None
        guests = sum(room.guests for room in self.rooms)
        if guests == self.party_size:
            return None
        people = f"{guests} traveller{'s' if guests != 1 else ''}"
        group = f"{self.party_size} {'person' if self.party_size == 1 else 'people'}"
        return f"The rooms you gave hold {people}, but the group is {group}."


# dates stay as text so one badly written date doesn't break the whole answer
class Updates(BaseModel):
    model_config = ConfigDict(extra="forbid")

    country: str | None = None
    region: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    num_days: int | None = None
    budget_amount: float | None = None
    accommodation_budget_amount: float | None = Field(default=None, gt=0)
    budget_currency: str | None = None
    budget_scope: BudgetScope | None = None
    party_size: int | None = None
    hotel_stars: int | None = None
    min_review_score: float | None = None
    rooms: list[RoomRequest] | None = Field(default=None, min_length=1)


class Conflict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: FieldName
    options: list[str] = Field(min_length=2)


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message_type: Literal["trip_info", "greeting", "off_topic", "non_english", "yes", "no"]
    updates: Updates = Field(default_factory=Updates)
    interests_add: list[Interest] = Field(default_factory=list)
    interests_remove: list[Interest] = Field(default_factory=list)
    unclear: list[FieldName] = Field(default_factory=list)
    conflicts: list[Conflict] = Field(default_factory=list)
    side_question: str | None = None