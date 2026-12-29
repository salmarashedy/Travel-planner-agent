import logging
import re
from dataclasses import dataclass, field
from datetime import date

from pydantic import ValidationError

from agents.grounding import (
    PER_NIGHT_PHRASES,
    Message,
    amount_is_per_person,
    children_left_out,
    date_mentioned,
    either_or,
    interest_mentioned,
    is_grounded,
    question_mentioned,
)

from schemas.trip import (
    Extraction,
    RoomRequest,
    TripSpec,
    expand_rooms,
    normalize_currency,
)

logger = logging.getLogger(__name__)

MAX_DAYS_AHEAD = 365

REASONS = {
    "num_days": "Trips can be from 1 to 60 days.",

    "budget_amount": (
        "The budget needs to be more than 0."
    ),

    "accommodation_budget_amount": (
        "The accommodation budget needs to be more than 0."
    ),

    "budget_currency": (
        "Please provide a valid three-letter currency code, "
        "such as USD, EUR, EGP, GBP, JPY, AED or INR."
    ),

    "party_size": (
        "The group needs at least 1 person."
    ),

    "hotel_stars": (
        "Hotel stars go from 1 to 5."
    ),

    "min_review_score": (
        "Review scores go from 0 to 10."
    ),

    "rooms": (
        "Each room needs at least 1 adult, "
        "and children's ages go from 0 to 17."
    ),
}

CHILD_AGES_NEEDED = (
    "Please tell me who is in each room: "
    "how many adults, and the age of each child."
)


@dataclass
class MergeResult:
    spec: TripSpec
    rejected: dict[str, str] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)
    side_question: str | None = None
    dropped: list[str] = field(default_factory=list)


def _label(name: str) -> str:
    return name.replace("_", " ")


def _reason(name: str, error: ValidationError) -> str:
    if name in REASONS:
        return REASONS[name]

    return error.errors()[0]["msg"].removeprefix(
        "Value error, "
    )


def _check_currency(
    updates: dict,
    msg: Message,
    result: MergeResult,
    currency_conflict: bool = False
) -> None:

    mentioned = msg.mentioned_currencies()

    has_budget = (
        "budget_amount" in updates
        or "accommodation_budget_amount" in updates
    )

    has_currency = "budget_currency" in updates

    if currency_conflict:
        updates.pop("budget_currency", None)
        updates.pop("budget_amount", None)
        updates.pop("accommodation_budget_amount", None)
        return

    if not has_budget and not has_currency:
        return

    # Avoid selecting a currency automatically when several are given
    if len(mentioned) > 1:
        currencies = sorted(mentioned)

        updates.pop("budget_currency", None)
        updates.pop("budget_amount", None)
        updates.pop("accommodation_budget_amount", None)

        result.conflicts.append(
            f"For budget currency you said "
            f"{' and '.join(currencies)}. "
            "Which currency and amount should I use?"
        )

        return

    if has_currency:
        raw_currency = updates["budget_currency"]

        try:
            currency = normalize_currency(raw_currency)

        except ValueError:
            updates.pop("budget_currency", None)
            updates.pop("budget_amount", None)
            updates.pop("accommodation_budget_amount", None)

            result.rejected["budget_currency"] = (
                REASONS["budget_currency"]
            )

            return

        # Only accept a currency supported by the user's message
        if currency not in mentioned:
            result.dropped.append(
                f"budget_currency={raw_currency!r}"
            )

            updates.pop("budget_currency", None)

        else:
            updates["budget_currency"] = currency

    # Recover a currency explicitly mentioned by the user
    if (
        has_budget
        and "budget_currency" not in updates
        and len(mentioned) == 1
    ):
        updates["budget_currency"] = next(iter(mentioned))


def _check_accommodation_scope(
    updates: dict,
    msg: Message,
    result: MergeResult
) -> None:

    amount = updates.get("accommodation_budget_amount")

    if amount is None:
        return

    if msg.has(*PER_NIGHT_PHRASES):
        updates.pop("accommodation_budget_amount")

        result.rejected["accommodation_budget_amount"] = (
            "I need the accommodation budget for the whole stay, "
            "not for one night."
        )

        return

    per_person = amount_is_per_person(amount, msg)
    updates["accommodation_budget_scope"] = "per_person" if per_person else "total"

    # "800 per person" for hotels says nothing about the trip budget
    trip_amount = updates.get("budget_amount")

    if per_person and (
        trip_amount is None
        or not amount_is_per_person(trip_amount, msg)
    ):
        updates.pop("budget_scope", None)


def merge(
    spec: TripSpec,
    extraction: Extraction,
    message: str,
    today: date,
    pending: str | None = None
) -> MergeResult:

    result = MergeResult(spec=spec)

    if extraction.message_type in (
        "off_topic",
        "non_english"
    ):
        return result

    msg = Message(message)

    updates = extraction.updates.model_dump(
        exclude_none=True
    )

    currency_conflict = False

    for conflict in extraction.conflicts:
        said = [
            o
            for o in conflict.options
            if o.lower() in msg.text
        ]

        if len(said) < 2:
            continue

        updates.pop(conflict.field, None)

        if conflict.field == "budget_currency":
            currency_conflict = True

        result.conflicts.append(
            f"For {_label(conflict.field)} "
            f"you said {' and '.join(said)}."
        )

    # the model usually just picks one side of "1500 or 2000"
    for name in (
        "budget_amount",
        "num_days",
        "party_size",
        "hotel_stars"
    ):
        options = (
            either_or(updates[name], msg)
            if name in updates
            else None
        )

        if options:
            updates.pop(name)

            result.conflicts.append(
                f"For {_label(name)} "
                f"you said {' and '.join(options)}."
            )

    region_kept = (
        "region" in updates
        and is_grounded(
            "region",
            updates["region"],
            msg
        )
    )

    for name in list(updates):
        if name in ("start_date", "end_date"):
            continue

        if not is_grounded(
            name,
            updates[name],
            msg,
            region_kept=region_kept,
            pending=pending
        ):
            result.dropped.append(
                f"{name}={updates.pop(name)!r}"
            )

        elif (
            name == "rooms"
            and children_left_out(updates["rooms"], msg)
        ):
            # never count children as adults or make up their ages
            result.dropped.append(
                f"rooms={updates.pop('rooms')!r}"
            )

            result.rejected["rooms"] = CHILD_AGES_NEEDED

    _check_accommodation_scope(updates, msg, result)

    # Validate and normalize international currencies
    _check_currency(
        updates,
        msg,
        result,
        currency_conflict
    )

    # dates go last so the day count we work out
    # isn't checked against the text
    _check_dates(
        updates,
        msg,
        today,
        spec,
        result
    )

    new = spec.model_copy(deep=True)

    for name, value in updates.items():
        try:
            if name == "rooms":
                # a new room plan replaces the old one as a whole
                value = expand_rooms([
                    RoomRequest.model_validate(r)
                    for r in value
                ])

            setattr(new, name, value)

        except ValidationError as error:
            result.rejected[name] = _reason(name, error)
            continue

        if name in new.from_memory:
            new.from_memory.remove(name)

    # Both budgets share one currency. Clear amounts that were not
    # explicitly supplied and accepted in the new currency.
    if spec.budget_currency and new.budget_currency != spec.budget_currency:
        for key in ("budget_amount", "accommodation_budget_amount"):
            if key not in updates or key in result.rejected:
                setattr(new, key, None)
                if key in new.from_memory:
                    new.from_memory.remove(key)

    added = [
        i
        for i in extraction.interests_add
        if interest_mentioned(i, msg)
    ]

    removed = [
        i
        for i in extraction.interests_remove
        if interest_mentioned(i, msg)
    ]

    for i in (
        extraction.interests_add
        + extraction.interests_remove
    ):
        if i not in added and i not in removed:
            result.dropped.append(
                f"interest={i!r}"
            )

    if added or removed:
        interests = [
            i
            for i in new.interests
            if i not in removed
        ]

        interests += [
            i
            for i in added
            if i not in interests and i not in removed
        ]

        new.interests = interests

        if "interests" in new.from_memory:
            new.from_memory.remove("interests")

    question = extraction.side_question

    if (
        question
        and extraction.message_type == "trip_info"
        and question_mentioned(question, msg)
    ):
        result.side_question = question

    elif question:
        result.dropped.append(
            f"side_question={question!r}"
        )

    if result.dropped:
        logger.info(
            "dropped values the user did not say: %s",
            ", ".join(result.dropped)
        )

    result.spec = new

    return result


def _next_time_if_no_year(
    value: date,
    msg: Message,
    today: date
) -> date:

    # "June 10" said in November means next June
    if value >= today or re.search(
        r"\b20\d\d\b",
        msg.text
    ):
        return value

    try:
        return value.replace(year=value.year + 1)

    except ValueError:
        # 29 February
        return value


def _check_dates(
    updates: dict,
    msg: Message,
    today: date,
    spec: TripSpec,
    result: MergeResult
) -> None:

    parsed = {}

    for key in ("start_date", "end_date"):
        if key not in updates:
            continue

        text = updates.pop(key)

        try:
            value = date.fromisoformat(text)

        except ValueError:
            # bad end date goes under num_days
            # so we don't re-ask the start date
            result.rejected[
                "num_days"
                if key == "end_date"
                else "start_date"
            ] = "I couldn't read that date."

            continue

        if not date_mentioned(value, msg):
            result.dropped.append(
                f"{key}={text!r}"
            )

            continue

        parsed[key] = _next_time_if_no_year(
            value,
            msg,
            today
        )

    start = parsed.get("start_date")

    if start is not None:
        if start < today:
            result.rejected["start_date"] = (
                "That start date is in the past."
            )

            start = None

        elif (start - today).days > MAX_DAYS_AHEAD:
            result.rejected["start_date"] = (
                "That date is more than a year away."
            )

            start = None

        else:
            updates["start_date"] = start

    end = parsed.get("end_date")

    if end is None:
        return

    start = start or spec.start_date

    if start is None:
        if "start_date" not in result.rejected:
            result.rejected["start_date"] = (
                "I need the start date to work out "
                "the trip length."
            )

        return

    if end < start:
        result.rejected["num_days"] = (
            "The end date is before the start date."
        )

        return

    days = (end - start).days + 1

    said = updates.get("num_days")

    if said is not None and said != days:
        updates.pop("num_days")

        result.conflicts.append(
            f"The dates you gave cover {days} days, "
            f"but you said {said}."
        )

    else:
        updates["num_days"] = days
