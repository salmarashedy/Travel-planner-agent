import logging
import re
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date

from pydantic import ValidationError

from agents.dates import (
    PERIODS,
    month_without_day,
    months_named,
    typed_year,
    moved_to,
    names_a_full_date,
    next_christmas,
    next_monday,
    next_with_day,
    picked,
    picked_date,
    relative_dates,
    relative_end,
    weekday_in_week,
)
from agents.grounding import (
    NOTHING_REPLIES,
    PER_NIGHT_PHRASES,
    ROOM_WORDS,
    TOTAL_PHRASES,
    Message,
    _country_mentioned,
    _stated_child_count,
    adds_a_child,
    ages_before_rooms,
    ages_of_them,
    amount_is_per_person,
    answered_scope,
    asks_to_go,
    brings_children,
    children_join,
    children_left_out,
    contradicts_ages,
    date_mentioned,
    dropped_preferences,
    either_or,
    everyone_in_one_room,
    interest_mentioned,
    is_grounded,
    names_only_adults,
    only_ages,
    only_asks_about_place,
    only_children_counted,
    question_mentioned,
    recover_budget,
    rooms_grounded,
    simple_rooms,
    stated_adults,
    stated_child_ages,
    stated_days,
)

from core.metrics import DROPPED, MESSAGES_WITH_DROPPED
from schemas.country import normalize_country
from schemas.trip import (
    Extraction,
    RoomRequest,
    TripSpec,
    expand_rooms,
    field_label as _label,
    normalize_currency,
)

logger = logging.getLogger(__name__)

MAX_DAYS_AHEAD = 365

# far more than any hotel search can place, and few enough to handle quickly
MAX_PEOPLE = 50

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

TOO_MANY_PEOPLE = f"I can plan for groups of up to {MAX_PEOPLE} people."

CHILD_AGES_NEEDED = (
    "Please tell me who is in each room: "
    "how many adults, and the age of each child."
)


AGES_KNOWN = "I have the children's ages"


def ages_known(ages: Sequence[int]) -> str:
    listed = ", ".join(map(str, ages[:-1])) + " and " * (len(ages) > 1) + str(ages[-1])
    return f"{AGES_KNOWN} ({listed})"


@dataclass
class Notes:
    """What the chat remembers next to the form, until it is used or replaced."""

    # children were said to come, and not only "a family"
    kids: bool = False
    # how many of them, when that was said
    kid_count: int | None = None
    # the group size when all of it was adults, so that children said later can be added
    adults: int | None = None
    # their ages, until the traveller says who sleeps in which room
    child_ages: list[int] = field(default_factory=list)
    # the first day of a month that was said without a day, for a later "the 10th"
    month: str | None = None
    # the Monday of "next week", for a later "Tuesday"
    week: str | None = None
    # another time without a month, such as "summer", so "the 10th" isn't enough
    period: str | None = None
    # the start date before that move, for "no, keep the old date"
    old_start: str | None = None
    # the dates that "next Friday" could mean, while we wait to hear which one
    start_options: list[str] = field(default_factory=list)
    # a new trip budget, while we wait to hear whether it is in total or per person
    new_budget: float | None = None
    # the per-person amount was cleared with its currency, so the next one needs a scope too
    scope_open: bool = False
    # the country of every city this trip had, for "no, keep Paris"
    places: dict[str, str] = field(default_factory=dict)
    # our last message asked to choose between values
    choosing: bool = False


@dataclass
class MergeResult:
    spec: TripSpec
    rejected: dict[str, str] = field(default_factory=dict)
    conflicts: list[str] = field(default_factory=list)
    side_question: str | None = None
    dropped: list[str] = field(default_factory=list)
    notes: Notes = field(default_factory=Notes)


def never_mind(msg: Message) -> bool:
    text = " ".join(re.findall(r"\w+", msg.text))
    return text in NOTHING_REPLIES | {"forget it", "leave it", "keep it", "keep the old one"}


def _keeps_old_date(msg: Message, notes: Notes) -> bool:
    return bool(notes.old_start) and (never_mind(msg) or bool(re.search(
        r"\b(?:keep|stick (?:to|with)|back to|leave) (?:the |my |our )?"
        r"(?:old|original|previous|first|same|earlier) (?:start )?(?:dates?|day|one)\b", msg.text
    )))


def answers_open_question(msg: Message, notes: Notes, today: date) -> bool:
    """Whether a short reply such as "the first one" answers us, whatever the model made of it."""
    if notes.new_budget and (never_mind(msg) or _picked_scope(notes, msg)):
        return True

    if _keeps_old_date(msg, notes):
        return True

    return bool(notes.start_options) and (
        never_mind(msg) or picked_date(_start_options(notes), msg, today) is not None
    )


def _picked_scope(notes: Notes, msg: Message) -> str | None:
    # with two open questions, "the first one" is about the dates, which are asked first
    index = None if notes.start_options else picked(msg)
    return answered_scope(msg) if index is None else ("total", "per_person")[index]


def _start_options(notes: Notes) -> list[date]:
    return [date.fromisoformat(option) for option in notes.start_options]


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


def _check_budget_scope(
    updates: dict,
    msg: Message,
    spec: TripSpec,
    result: MergeResult
) -> None:
    """After "1000 each", don't guess whether "our budget is 5000" is per person too."""
    notes = result.notes
    amount = updates.get("budget_amount")

    if amount is not None and amount > 0:
        notes.new_budget = None

        if "budget_scope" not in updates:
            # without the amount itself, "5000 for the group" is an answer like any other
            others = Message(re.sub(rf"(?<!\d){amount:g}(?!\d)", " ", msg.text))

            if amount_is_per_person(amount, msg):
                updates["budget_scope"] = "per_person"
            elif msg.has(*TOTAL_PHRASES) and "accommodation_budget_amount" not in updates:
                updates["budget_scope"] = "total"
            elif spec.budget_scope == "per_person" and (said := answered_scope(others)):
                updates["budget_scope"] = said

        people = updates.get("party_size", spec.party_size)
        replaces = notes.scope_open or spec.budget_amount not in (None, amount)

        if (
            "budget_scope" not in updates
            and spec.budget_scope == "per_person"
            and replaces
            and people != 1
        ):
            notes.new_budget = updates.pop("budget_amount")

        else:
            notes.scope_open = False

    elif (
        updates.get("budget_scope") == "per_person"
        and spec.budget_amount is None
        and any(item.startswith("budget_amount=") for item in result.dropped)
    ):
        # the amount that was per person got lost, so the next one may be another
        notes.scope_open = True

    elif notes.new_budget:
        scope = _picked_scope(notes, msg)

        if scope:
            updates.update(budget_amount=notes.new_budget, budget_scope=scope)
            notes.scope_open = False

        if scope or never_mind(msg):
            notes.new_budget = None

    if notes.new_budget:
        currency = updates.get("budget_currency", spec.budget_currency)
        result.conflicts.append(
            f"The new trip budget of {notes.new_budget:,.10g}{f' {currency}' if currency else ''} "
            "could be in total or per person."
        )


def only_gives_ages(notes: Notes, msg: Message, asked: Sequence[str], people: int | None) -> bool:
    """Whether the message is nothing but the ages of the children we know about.

    The model makes a trip length or a start date out of "5 and 7".
    """
    ages, said_so = only_ages(msg)

    if not ages or not notes.kids or notes.kid_count not in (None, len(ages)):
        return False

    if said_so:
        return True

    return (
        _numbers_can_be_ages(notes, asked)
        and (not notes.child_ages or len(ages) > 1 or ages == notes.child_ages)
        # "2" could be the number of rooms
        and (len(ages) > 1 or (notes.kid_count == 1 and ages[0] > (people or 0)))
    )


def _numbers_can_be_ages(notes: Notes, asked: Sequence[str]) -> bool:
    """Not when we just asked for something else that is a number."""
    return (
        not (notes.choosing or notes.start_options or notes.new_budget)
        and not {"num_days", "party_size", "start_date"} & set(asked)
    )


def _ages_said(notes: Notes, msg: Message, asked: Sequence[str], people: int | None) -> list[int]:
    ages = stated_child_ages(msg)

    if ages and not msg.has("the other"):
        return ages

    if only_gives_ages(notes, msg, asked, people):
        return only_ages(msg)[0]

    # "they are 5 and 7" is about the children, when there are that many
    if notes.kids or ages:
        theirs = ages_of_them(msg)
        if not theirs and notes.kid_count and _numbers_can_be_ages(notes, asked):
            theirs = ages_before_rooms(msg)
        if theirs and notes.kid_count in (None, len(theirs)):
            return theirs

    return ages


def _note_children(notes: Notes, msg: Message, asked: Sequence[str], people: int | None) -> None:
    ages = _ages_said(notes, msg, asked, people)
    count = _stated_child_count(msg)

    if msg.says_no_children:
        notes.kids, notes.kid_count, notes.child_ages = False, None, []

    elif ages:
        added = adds_a_child(msg)
        known = (notes.kid_count or 0) + len(ages) if added else 0
        notes.kids, notes.child_ages = True, [*notes.child_ages, *ages] if added else ages
        notes.kid_count = max(known, len(notes.child_ages))

    elif brings_children(msg):
        notes.kids = True

        if adds_a_child(msg):
            notes.kid_count = notes.kid_count and notes.kid_count + 1
        elif count and children_join(msg) and (notes.kid_count is None or not msg.words & ROOM_WORDS):
            notes.kid_count = count

        if contradicts_ages(notes.child_ages, msg):
            notes.child_ages = []


def _count_children(
    updates: dict, spec: TripSpec, kids_before: bool, msg: Message, result: MergeResult
) -> None:
    """"One kid aged 5" is a child who joins the adults, not a group of one."""
    count = only_children_counted(msg)

    if not count:
        return

    adults_known = result.notes.adults is not None and result.notes.adults == spec.party_size

    if adults_known and children_join(msg):
        updates["party_size"] = spec.party_size + count

    elif updates.get("party_size", count + 1) <= count:
        result.dropped.append(f"party_size={updates.pop('party_size')!r}")

        if spec.party_size and not adults_known and not kids_before:
            who = "the child" if count == 1 else "the children"
            result.rejected["party_size"] = f"I have {spec.party_size} travellers, but {who} may not be counted yet."


def _keep_place_together(updates: dict, spec: TripSpec, notes: Notes, msg: Message) -> None:
    """Never leave the old country with a new city: "no, keep Paris" must not become Paris, Italy."""
    if spec.region and spec.country:
        notes.places[spec.region.casefold()] = spec.country

    region = updates.get("region")

    if region is None or not spec.country:
        return

    known = notes.places.get(region.strip().casefold())
    country = updates.get("country")

    if country is not None:
        try:
            country = normalize_country(country)
        except ValueError:
            return  # reported as such later

        # the model repeated the country we have, and not the one of this city
        if known and country == spec.country != known and not _country_mentioned(country, msg):
            updates["country"] = known

    elif known:
        updates["country"] = known

    elif not _same_place(region, spec.region):
        updates["country"] = None  # we ask, as nobody told us


def _same_place(one: str, other: str | None) -> bool:
    """"New York" and "New York City" are one place, so its country still holds; "York" is another."""
    first, second = (name.strip().casefold().removesuffix(" city") for name in (one, other or ""))
    return first == second


def _only_adults(rooms: list[dict], people: int | None, msg: Message) -> bool:
    """Whether the rooms are stated to hold the whole group as adults, as the trip form does."""
    return (
        msg.has("adult", "adults")
        and not msg.mentions_children()
        and rooms_grounded(rooms, msg)
        and sum(room["count"] * room["adults"] for room in rooms) == people
    )


def _place_children(
    spec: TripSpec,
    ages: list[int],
    msg: Message,
    rooms_given: bool,
    result: MergeResult
) -> None:
    """Put children whose ages we know into the rooms, when there is only one way to do it."""
    if everyone_in_one_room(msg):
        adults = stated_adults(msg) or (spec.party_size or 0) - len(ages)

        if adults > 0:
            spec.rooms = expand_rooms([RoomRequest(adults=adults, children_ages=ages)])
            return

    elif not rooms_given:
        return

    result.rejected["rooms"] = (
        f"{ages_known(ages)}. Please tell me which room each child is in, "
        "and how many adults are in each room."
    )


def _leave_out_children(spec: TripSpec, updates: dict, ages: list[int]) -> None:
    """The group and its rooms, once the children turn out not to come."""
    if spec.rooms and any(room.children_ages for room in spec.rooms):
        spec.rooms = None

    if "party_size" not in updates and spec.party_size:
        # without the ages, nobody told us how many of them were children
        adults = spec.party_size - len(ages)
        spec.party_size = adults if ages and adults > 0 else None


def _too_many_people(name: str, value) -> bool:
    if name == "party_size":
        return value > MAX_PEOPLE

    return name == "rooms" and sum(
        room["count"] * (room["adults"] + len(room["children_ages"])) for room in value
    ) > MAX_PEOPLE


def merge(
    spec: TripSpec,
    extraction: Extraction,
    message: str,
    today: date,
    pending: str | None = None,
    asked: Sequence[str] = (),
    children: bool = False,
    notes: Notes | None = None
) -> MergeResult:
    """`asked` is what our last message asked for; `children` is whether any were ever mentioned."""

    notes = deepcopy(notes) if notes else Notes()
    result = MergeResult(spec=spec, notes=notes)

    if extraction.message_type in (
        "off_topic",
        "non_english"
    ):
        return result

    msg = Message(message)

    updates = extraction.updates.model_dump(
        exclude_none=True
    )

    # when we just asked for the hotel budget, a bare amount already answers that
    if (
        spec.budget_amount is None
        and extraction.message_type == "trip_info"
        and pending != "accommodation_budget_amount"
        and not any("budget" in c.field for c in extraction.conflicts)
    ):
        recover_budget(updates, msg)

    no_more_children = msg.says_no_children and notes.kids
    ages_before = notes.child_ages
    kids_before = notes.kids
    _note_children(notes, msg, asked, spec.party_size)
    _count_children(updates, spec, kids_before, msg, result)

    if "rooms" in updates and _only_adults(
        updates["rooms"], updates.get("party_size", spec.party_size), msg
    ):
        notes.kids, notes.kid_count, notes.child_ages = False, None, []

    # "one room for all of us" leaves out the children whose ages we have
    rooms_without_ages = None
    if notes.child_ages and "rooms" in updates and not (
        any(room["children_ages"] for room in updates["rooms"]) and rooms_grounded(updates["rooms"], msg)
    ):
        rooms_without_ages = updates.pop("rooms")

    currency_conflict = False

    for conflict in extraction.conflicts:
        said = [
            o
            for o in conflict.options
            if o.lower() in msg.text
        ]

        if len(said) < 2:
            continue

        # "is Rome or Milan nicer?" doesn't reopen a destination we have
        if (
            conflict.field in ("region", "country")
            and extraction.side_question
            and spec.country
            and not any(asks_to_go(option, msg) for option in said)
        ):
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

    # "1500 or 2000 EUR" leaves the amount open, not the currency
    if (
        any(c.startswith("For budget amount") for c in result.conflicts)
        and not currency_conflict
        and len(msg.mentioned_currencies()) == 1
    ):
        updates["budget_currency"] = next(iter(msg.mentioned_currencies()))

    if extraction.side_question and only_asks_about_place(updates, spec, msg):
        # "is Rome nice in winter?" doesn't move a trip to Paris
        updates.pop("region", None)
        updates.pop("country", None)

    region_kept = (
        "region" in updates
        and is_grounded(
            "region",
            updates["region"],
            msg,
            asked=asked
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
            pending=pending,
            asked=asked,
            destination_known=spec.country is not None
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

    _keep_place_together(updates, spec, notes, msg)
    _check_accommodation_scope(updates, msg, result)

    # Validate and normalize international currencies
    _check_currency(
        updates,
        msg,
        result,
        currency_conflict
    )

    _check_budget_scope(updates, msg, spec, result)

    # dates go last so the day count we work out
    # isn't checked against the text
    _check_dates(
        updates,
        msg,
        today,
        spec,
        result,
        vague_start="start_date" in extraction.unclear
    )

    new = spec.model_copy(deep=True)

    for name, value in updates.items():
        if _too_many_people(name, value):
            result.rejected["party_size"] = TOO_MANY_PEOPLE
            continue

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

    # "any hotel is fine" clears a remembered or earlier wish
    for name in dropped_preferences(msg):
        if name not in updates and getattr(new, name) is not None:
            setattr(new, name, None)
            if name in new.from_memory:
                new.from_memory.remove(name)

    # a new country without a city leaves the old city behind: Rome isn't in Spain
    if spec.country and new.country != spec.country and "region" not in updates:
        new.region = None

    if no_more_children:
        _leave_out_children(new, updates, ages_before)

    if "party_size" in updates and not only_children_counted(msg):
        people = new.party_size
        notes.adults = people if people and names_only_adults(people, msg) else None

    if notes.child_ages and "rooms" not in updates:
        rooms_given = bool(rooms_without_ages and msg.words & ROOM_WORDS)
        _place_children(new, notes.child_ages, msg, rooms_given, result)

    # "one room" is enough for a group of adults; children's ages are never guessed
    elif "rooms" not in updates and "rooms" not in result.rejected and not children:
        plan = simple_rooms(msg, new.party_size)

        if plan:
            new.rooms = expand_rooms([RoomRequest(**r) for r in plan])

    # Both budgets share one currency. Clear amounts that were not
    # explicitly supplied and accepted in the new currency.
    if spec.budget_currency and new.budget_currency != spec.budget_currency:
        for key in ("budget_amount", "accommodation_budget_amount"):
            if key == "budget_amount" and key not in updates and spec.budget_scope == "per_person":
                notes.scope_open = True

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
        MESSAGES_WITH_DROPPED.inc()
        for item in result.dropped:
            DROPPED.labels(item.split("=")[0]).inc()
        # names only: the values are personal
        logger.info(
            "dropped values the user did not say: %s",
            ", ".join(item.split("=")[0] for item in result.dropped)
        )

    result.spec = new
    notes.choosing = bool(result.conflicts)

    return result


def _next_time_if_no_year(
    value: date,
    msg: Message,
    today: date
) -> date:

    # "June 10" said in November means next June
    if value >= today or typed_year(msg.text, today):
        return value

    # the model may be several years behind
    for year in range(today.year, today.year + 9):
        try:
            if value.replace(year=year) >= today:
                return value.replace(year=year)
        except ValueError:
            continue  # 29 February

    return value


def _read_date(
    updates: dict,
    key: str,
    msg: Message,
    today: date,
    spec: TripSpec,
    result: MergeResult
) -> date | None:
    """The date the model reported, if the message really has it."""
    text = updates.pop(key, None)

    if text is None:
        return None

    # the model writes "June 2027" as 2027-06; the month is remembered elsewhere
    if re.fullmatch(r"\d{4}-\d\d", text):
        return None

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

        return None

    if not date_mentioned(value, msg):
        result.dropped.append(
            f"{key}={text!r}"
        )

        return None

    if not names_a_full_date(msg):
        # "the 10th": the model only guesses the month
        return _place_day(value.day, key, today, spec, result)

    return _next_time_if_no_year(
        value,
        msg,
        today
    )


def _place_day(
    day: int,
    key: str,
    today: date,
    spec: TripSpec,
    result: MergeResult
) -> date | None:
    """The full date behind "the 10th", in the month that the chat is about."""
    month = result.notes.month

    if key == "end_date":
        # worked out from the start, which is read first
        return next_with_day(day, today)

    if month:
        first = date.fromisoformat(month)
    elif spec.start_date:
        first = spec.start_date.replace(day=1)
    elif result.notes.period:
        result.rejected["start_date"] = "Please tell me the month too."
        return None
    else:
        return next_with_day(day, today)

    try:
        return first.replace(day=day)

    except ValueError:
        result.rejected["start_date"] = f"{first:%B} doesn't have {day} days."
        return None


def _ask_which_start(notes: Notes, result: MergeResult) -> None:
    first, second = (f"{d:%A} {d.day} {d:%B %Y}" for d in _start_options(notes))
    result.conflicts.append(
        f"For the start date you could mean {first} or {second}."
    )


def _move_to_period(
    updates: dict, period: str, msg: Message, today: date, spec: TripSpec, result: MergeResult
) -> None:
    """"Next week instead": the old day is wrong now, and the new one is still open."""
    notes = result.notes
    notes.month = notes.week = notes.period = None
    notes.old_start = spec.start_date.isoformat()

    if period == "next week":
        notes.week = next_monday(today).isoformat()
    elif PERIODS[period] == "Christmas":
        notes.month = next_christmas(today).replace(day=1).isoformat()
    else:
        notes.period = period

    updates["start_date"] = None
    result.rejected["start_date"] = f"Moving the trip to {PERIODS[period]}."

    if stated_days(msg) is None:
        updates.pop("num_days", None)  # "next week" is not a length of a week


def _check_dates(
    updates: dict,
    msg: Message,
    today: date,
    spec: TripSpec,
    result: MergeResult,
    vague_start: bool = False
) -> None:

    notes = result.notes
    relative = relative_dates(msg, today)
    reported = "start_date" in updates
    end_reported = "end_date" in updates

    months = months_named(msg, today)
    earlier_month = notes.month
    old_month = spec.start_date.replace(day=1) if spec.start_date else None

    if old_month in months and not msg.has("or"):
        # "move it from June to July" is about July
        months = months - {old_month} or months

    if months:
        # of two months, neither is certain
        notes.month = min(months).isoformat() if len(months) == 1 else None
        notes.week = notes.period = None

    start = _read_date(updates, "start_date", msg, today, spec, result)
    end = _read_date(updates, "end_date", msg, today, spec, result)

    chosen = picked_date(_start_options(notes), msg, today)
    moved = moved_to(msg) if spec.start_date and (reported or vague_start) else None

    if spec.start_date is None and _keeps_old_date(msg, notes):
        chosen, end = date.fromisoformat(notes.old_start), None
        result.rejected.pop("start_date", None)

    elif notes.week and not chosen and start is None and spec.start_date is None:
        day = weekday_in_week(msg, date.fromisoformat(notes.week))
        chosen = day if day and day >= today else None

    if chosen:
        start = chosen

    elif start is None and relative.start and (
        # the model may take "tomorrow until ..." for the end
        reported or end_reported or moved or (relative.certain and spec.start_date is None)
    ) and (
        # "I get paid on Friday, trip in June"
        relative.certain or not month_without_day(msg, today)
    ):
        # calculated here, so what the model made of it doesn't matter
        result.rejected.pop("start_date", None)

        if len(relative.start) == 1:
            start = relative.start[0]
        else:
            notes.start_options = [d.isoformat() for d in relative.start]

    if start is not None or never_mind(msg) or (months and not relative.start):
        notes.start_options = []  # answered, or replaced by "some time in June"

    elif notes.start_options:
        result.rejected.pop("start_date", None)
        _ask_which_start(notes, result)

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
            notes.month = notes.week = notes.period = notes.old_start = None

    elif end is not None:
        notes.month = earlier_month  # "until 21 January" says nothing about the start

    elif old_month and len(months) == 1 and old_month not in months and (reported or vague_start):
        # "let's go in July instead": the old day is wrong now, and the new one is still open
        updates["start_date"] = None
        result.rejected["start_date"] = f"Moving the trip to {min(months):%B %Y}."

    elif moved in PERIODS and not months and not relative.start:
        next_week = next_monday(today)

        if moved != "next week" or not 0 <= (spec.start_date - next_week).days < 7:
            _move_to_period(updates, moved, msg, today, spec, result)

    # "from the 28th to the 3rd": the first 3rd after the start
    if end is not None and not names_a_full_date(msg) and (start or spec.start_date):
        end = next_with_day(end.day, start or spec.start_date)

    if end is None and relative.end and (end_reported or relative.start):
        result.rejected.pop("num_days", None)
        starts = [start] if start else relative.start or [spec.start_date]
        lengths = {
            (relative_end(relative.end, s, today) - s).days + 1
            for s in starts if s
        }

        # "next Friday to Sunday" is three days, whichever Friday it is
        if len(lengths) == 1:
            _check_length(updates, lengths.pop(), result)

        return

    if end is None:
        return

    start = start or spec.start_date

    if start is None:
        if "start_date" not in result.rejected and not notes.start_options:
            result.rejected["start_date"] = (
                "I need the start date to work out "
                "the trip length."
            )

        return

    _check_length(updates, (end - start).days + 1, result)


def _check_length(updates: dict, days: int, result: MergeResult) -> None:
    if days < 1:
        result.rejected["num_days"] = (
            "The end date is before the start date."
        )

        return

    said = updates.get("num_days")

    if said is not None and said != days:
        updates.pop("num_days")

        result.conflicts.append(
            f"The dates you gave cover {days} days, "
            f"but you said {said}."
        )

    else:
        updates["num_days"] = days
