from datetime import date
from typing import Annotated, Literal

import pycountry

from pydantic import BaseModel, ConfigDict, Field, field_validator

from schemas.country import normalize_country, normalize_nationality


Interest = Literal[
    "history",
    "food",
    "nature",
    "shopping",
    "adventure",
    "beaches"
]

Currency = str

BudgetScope = Literal["total", "per_person"]


FieldName = Literal[
    "country",
    "region",
    "guest_nationality",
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


# Exclude special ISO codes that are not ordinary travel currencies
EXCLUDED_CURRENCIES = {
    "XXX", "XTS", "XAU", "XAG", "XPT", "XPD",
    "XBA", "XBB", "XBC", "XBD", "XDR", "XSU",
    "XUA", "BOV", "CHE", "CHW", "CLF", "COU",
    "MXV", "USN", "UYI", "UYW",
}


ALLOWED_CURRENCIES: tuple[str, ...] = tuple(
    sorted(
        currency.alpha_3
        for currency in pycountry.currencies
        if currency.alpha_3 not in EXCLUDED_CURRENCIES
    )
)


# Ambiguous symbols and names are left out intentionally
CURRENCY_WORDS: dict[str, str] = {
    "€": "EUR",
    "euro": "EUR",
    "euros": "EUR",

    "us dollar": "USD",
    "us dollars": "USD",
    "american dollar": "USD",
    "american dollars": "USD",

    "egyptian pound": "EGP",
    "egyptian pounds": "EGP",

    "british pound": "GBP",
    "british pounds": "GBP",
    "pound sterling": "GBP",
    "sterling": "GBP",

    "japanese yen": "JPY",
    "yen": "JPY",

    "uae dirham": "AED",
    "uae dirhams": "AED",
    "emirati dirham": "AED",
    "emirati dirhams": "AED",

    "saudi riyal": "SAR",
    "saudi riyals": "SAR",

    "indian rupee": "INR",
    "indian rupees": "INR",

    "turkish lira": "TRY",
    "turkish liras": "TRY",

    "taiwan dollar": "TWD",
    "taiwan dollars": "TWD",
    "new taiwan dollar": "TWD",
    "new taiwan dollars": "TWD",

    "canadian dollar": "CAD",
    "canadian dollars": "CAD",

    "australian dollar": "AUD",
    "australian dollars": "AUD",

    "swiss franc": "CHF",
    "swiss francs": "CHF",

    "chinese yuan": "CNY",
    "yuan": "CNY",
    "renminbi": "CNY",

    "south korean won": "KRW",
    "korean won": "KRW",

    "singapore dollar": "SGD",
    "singapore dollars": "SGD",

    "thai baht": "THB",
    "baht": "THB",

    "malaysian ringgit": "MYR",
    "ringgit": "MYR",

    "indonesian rupiah": "IDR",
    "rupiah": "IDR",

    "brazilian real": "BRL",
    "brazilian reais": "BRL",

    "mexican peso": "MXN",
    "mexican pesos": "MXN",

    "south african rand": "ZAR",

    "russian ruble": "RUB",
    "russian rubles": "RUB",

    "new zealand dollar": "NZD",
    "new zealand dollars": "NZD",

    "hong kong dollar": "HKD",
    "hong kong dollars": "HKD",

    "qatari riyal": "QAR",
    "qatari riyals": "QAR",

    "kuwaiti dinar": "KWD",
    "kuwaiti dinars": "KWD",

    "bahraini dinar": "BHD",
    "bahraini dinars": "BHD",

    "omani rial": "OMR",
    "omani rials": "OMR",

    "jordanian dinar": "JOD",
    "jordanian dinars": "JOD",

    "moroccan dirham": "MAD",
    "moroccan dirhams": "MAD",

    "tunisian dinar": "TND",
    "tunisian dinars": "TND",

    "pakistani rupee": "PKR",
    "pakistani rupees": "PKR",

    "vietnamese dong": "VND",

    "philippine peso": "PHP",
    "philippine pesos": "PHP",

    "swedish krona": "SEK",
    "swedish kronor": "SEK",

    "norwegian krone": "NOK",
    "norwegian kroner": "NOK",

    "danish krone": "DKK",
    "danish kroner": "DKK",

    "polish zloty": "PLN",

    "czech koruna": "CZK",

    "hungarian forint": "HUF",
}


def normalize_currency(value: str) -> str:
    text = " ".join(value.strip().lower().split())

    if not text:
        raise ValueError("Currency cannot be empty.")

    code = CURRENCY_WORDS.get(text, text.upper())

    if code not in ALLOWED_CURRENCIES:
        raise ValueError(
            f"I don't recognise '{value}' as a supported currency. "
            "Please provide a valid three-letter currency code."
        )

    return code


# In the order the bot asks for them
REQUIRED_FIELDS: tuple[str, ...] = (
    "country",
    "start_date",
    "num_days",
    "budget_amount",
    "budget_currency",
    "party_size",
)


# Children are 0 to 17
MAX_CHILD_AGE = 17

ChildAge = Annotated[
    int,
    Field(ge=0, le=MAX_CHILD_AGE)
]


class RoomOccupancy(BaseModel):
    """One hotel room with its adults and children."""

    model_config = ConfigDict(extra="forbid")

    adults: int = Field(ge=1)

    children_ages: list[ChildAge] = Field(
        default_factory=list
    )

    @property
    def guests(self) -> int:
        return self.adults + len(self.children_ages)


class RoomRequest(BaseModel):
    """How the model reports rooms with identical occupancies."""

    model_config = ConfigDict(extra="forbid")

    count: int = Field(default=1, ge=1)

    adults: int

    children_ages: list[int] = Field(
        default_factory=list
    )


def expand_rooms(
    requests: list[RoomRequest]
) -> list[RoomOccupancy]:

    return [
        RoomOccupancy(
            adults=r.adults,
            children_ages=list(r.children_ages)
        )
        for r in requests
        for _ in range(r.count)
    ]


# Past dates are allowed so old chats can still load.
# Merge and decide handle date validation.
class TripSpec(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True
    )

    country: str | None = None

    region: str | None = None

    guest_nationality: str | None = None

    start_date: date | None = None

    num_days: int | None = Field(
        default=None,
        ge=1,
        le=60
    )

    budget_amount: float | None = Field(
        default=None,
        gt=0
    )

    accommodation_budget_amount: float | None = Field(
        default=None,
        gt=0
    )

    accommodation_budget_scope: BudgetScope = "total"

    budget_currency: Currency | None = None

    budget_scope: BudgetScope = "total"

    party_size: int | None = Field(
        default=None,
        ge=1
    )

    hotel_stars: int | None = Field(
        default=None,
        ge=1,
        le=5
    )

    min_review_score: float | None = Field(
        default=None,
        ge=0,
        le=10
    )

    interests: list[Interest] = Field(
        default_factory=list
    )

    from_memory: list[str] = Field(
        default_factory=list
    )

    rooms: list[RoomOccupancy] | None = Field(
        default=None,
        min_length=1
    )

    @field_validator("country")
    @classmethod
    def _normalize_country(
        cls,
        value: str | None
    ) -> str | None:

        return (
            None
            if value is None
            else normalize_country(value)
        )

    @field_validator("guest_nationality")
    @classmethod
    def _normalize_guest_nationality(
        cls,
        value: str | None
    ) -> str | None:

        return (
            None
            if value is None
            else normalize_nationality(value)
        )

    @field_validator("region")
    @classmethod
    def _clean_region(
        cls,
        value: str | None
    ) -> str | None:

        if value is None:
            return None

        value = value.strip()

        return value or None

    @field_validator("budget_currency", mode="before")
    @classmethod
    def _normalize_currency(
        cls,
        value: object
    ) -> object:

        if value is None:
            return None

        if not isinstance(value, str):
            raise ValueError("Currency must be a string.")

        return normalize_currency(value)

    def missing_required(self) -> list[str]:
        return [
            name
            for name in REQUIRED_FIELDS
            if getattr(self, name) is None
        ]

    def _for_group(
        self,
        amount: float | None,
        scope: str
    ) -> float | None:

        if amount is None or scope == "total":
            return amount

        # can't be worked out until the group size is known
        return (
            None
            if self.party_size is None
            else amount * self.party_size
        )

    def trip_total(self) -> float | None:
        """The trip budget for the whole group."""
        return self._for_group(self.budget_amount, self.budget_scope)

    def accommodation_total(self) -> float | None:
        """The accommodation budget for the whole group and stay."""
        return self._for_group(
            self.accommodation_budget_amount,
            self.accommodation_budget_scope
        )

    def budget_issue(self) -> str | None:
        """Why the two budgets don't fit together, or None when they do."""
        trip, hotel = self.trip_total(), self.accommodation_total()

        if trip is None or hotel is None or hotel <= trip:
            return None

        currency = f" {self.budget_currency}" if self.budget_currency else ""

        return (
            f"The accommodation budget comes to {hotel:,.0f}{currency}, "
            f"which is more than the whole trip budget of {trip:,.0f}{currency}."
        )

    def is_complete(self) -> bool:
        return not self.missing_required()

    def room_issue(self) -> str | None:
        """Check whether the requested rooms fit the group."""

        if self.rooms is None or self.party_size is None:
            return None

        guests = sum(
            room.guests
            for room in self.rooms
        )

        if guests == self.party_size:
            return None

        people = (
            f"{guests} traveller"
            f"{'s' if guests != 1 else ''}"
        )

        group = (
            f"{self.party_size} "
            f"{'person' if self.party_size == 1 else 'people'}"
        )

        return (
            f"The rooms you gave hold {people}, "
            f"but the group is {group}."
        )


# Dates stay as text so one invalid date
# doesn't break the entire extraction.
class Updates(BaseModel):

    model_config = ConfigDict(extra="forbid")

    country: str | None = None

    region: str | None = None

    guest_nationality: str | None = Field(
        default=None,
        description=(
            "Only the guest's explicitly stated nationality "
            "or citizenship. Keep the traveller's wording. "
            "Never infer it from the destination, currency, "
            "language or residence."
        ),
    )

    start_date: str | None = None

    end_date: str | None = None

    num_days: int | None = None

    budget_amount: float | None = None

    accommodation_budget_amount: float | None = Field(
        default=None,
        gt=0
    )

    budget_currency: str | None = None

    budget_scope: BudgetScope | None = None

    party_size: int | None = None

    hotel_stars: int | None = None

    min_review_score: float | None = None

    rooms: list[RoomRequest] | None = Field(
        default=None,
        min_length=1
    )


class Conflict(BaseModel):

    model_config = ConfigDict(extra="forbid")

    field: FieldName

    options: list[str] = Field(min_length=2)


class Extraction(BaseModel):

    model_config = ConfigDict(extra="forbid")

    message_type: Literal[
        "trip_info",
        "greeting",
        "off_topic",
        "non_english",
        "yes",
        "no"
    ]

    updates: Updates = Field(
        default_factory=Updates
    )

    interests_add: list[Interest] = Field(
        default_factory=list
    )

    interests_remove: list[Interest] = Field(
        default_factory=list
    )

    unclear: list[FieldName] = Field(
        default_factory=list
    )

    conflicts: list[Conflict] = Field(
        default_factory=list
    )

    side_question: str | None = None