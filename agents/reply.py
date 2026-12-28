import re
from dataclasses import dataclass
from datetime import date

from agents.decide import Decision
from schemas.country import NATIONALITY_ALIASES, normalize_country
from schemas.trip import RoomOccupancy, TripSpec


FALLBACK = "Sorry, I didn't catch that. Could you rephrase?"

CONFIRMED = "Great, searching for hotels now..."

STRICT_AFTER = 3


ROOMS_QUESTION = (
    "How should everyone be split into hotel rooms? "
    "For example: 3 rooms with 2 adults each, "
    "or 1 room with 2 adults and children aged 5 and 9."
)


QUESTIONS = {
    "country": "Which country would you like to visit?",

    "region": "Which city or area would you like to stay in?",

    "guest_nationality": (
        "What is your nationality? "
        "For example, Egyptian, British or Indian."
    ),

    "start_date": "What day would you like the trip to start?",

    "num_days": "How many days will the trip be?",

    "budget_amount": "What is your budget for the trip?",

    "accommodation_budget_amount": (
        "How much can you spend on accommodation for the whole stay?"
    ),

    "budget_currency": (
        "Which currency is your budget in? "
        "For example, USD, EUR, EGP, JPY or AED."
    ),

    "party_size": (
        "How many people are travelling, counting children?"
    ),

    "hotel_stars": (
        "How many stars would you like for the hotel (1 to 5)?"
    ),

    "min_review_score": (
        "What is the lowest review score you'd accept (0 to 10)?"
    ),

    "rooms": ROOMS_QUESTION,
}


VAGUE_QUESTIONS = {
    "country": "Which country exactly?",

    "guest_nationality": (
        "Which nationality should I use for the hotel search?"
    ),

    "start_date": "Which exact day? (for example, 10 June)",

    "num_days": "How many days exactly?",

    "budget_amount": (
        "Roughly how much: under 1,000, "
        "1,000 to 2,000, or more?"
    ),

    "budget_currency": (
        "Which currency would you like to use?"
    ),

    "party_size": (
        "Exactly how many people, counting children?"
    ),
}


STRICT_HINTS = {
    "country": (
        "Please reply with just the country name, like Italy."
    ),

    "guest_nationality": (
        "Please provide your nationality, "
        "for example, 'I am Egyptian' or 'My citizenship is Canada'."
    ),

    "start_date": (
        "Please reply with a date, like 10 June 2027."
    ),

    "budget_currency": (
        "Please provide a three-letter currency code or a specific "
        "currency name, such as JPY or Japanese yen."
    ),

    "rooms": (
        "Please reply like: 2 rooms, 2 adults each."
    ),
}


NUMBER_HINT = "Please reply with just a number, like {example}."


NUMBER_EXAMPLES = {
    "num_days": "7",
    "budget_amount": "1500",
    "accommodation_budget_amount": "800",
    "party_size": "2",
    "hotel_stars": "4",
    "min_review_score": "8",
}


# Build readable nationality names from existing aliases
NATIONALITY_DISPLAY: dict[str, str] = {}

for nationality, code in NATIONALITY_ALIASES.items():
    NATIONALITY_DISPLAY.setdefault(
        code,
        nationality.title()
    )


@dataclass
class Reply:
    text: str
    ask_counts: dict[str, int]


def label(name: str) -> str:
    return name.replace("_", " ")


def show_number(value: float) -> str:
    return (
        f"{value:,.0f}"
        if float(value).is_integer()
        else f"{value:,.2f}"
    )


def show_date(value: date) -> str:
    return f"{value.day} {value:%B %Y}"


def describe_nationality(code: str) -> str:
    """Convert a nationality code into a readable description."""

    code = code.strip().upper()

    if code in NATIONALITY_DISPLAY:
        return f"{NATIONALITY_DISPLAY[code]} nationality"

    try:
        country = normalize_country(code)

        return f"citizenship: {country}"

    except ValueError:
        return f"nationality: {code}"


def describe_room(room: RoomOccupancy) -> str:
    text = (
        f"{room.adults} "
        f"adult{'s' if room.adults != 1 else ''}"
    )

    ages = room.children_ages

    if ages:
        listed = (
            ", ".join(map(str, ages[:-1]))
            + f" and {ages[-1]}"
            if len(ages) > 1
            else str(ages[0])
        )

        text += (
            f" and {'a child' if len(ages) == 1 else 'children'} "
            f"aged {listed}"
        )

    return text


def describe_rooms(rooms: list[RoomOccupancy]) -> str:
    count = (
        f"{len(rooms)} "
        f"room{'s' if len(rooms) != 1 else ''}"
    )

    texts = [
        describe_room(room)
        for room in rooms
    ]

    if len(set(texts)) == 1:
        return (
            f"{count}, {texts[0]}"
            f"{' each' if len(rooms) > 1 else ''}"
        )

    return f"{count}: {'; '.join(texts)}"


def show_value(value) -> str:
    if (
        isinstance(value, list)
        and value
        and isinstance(value[0], RoomOccupancy)
    ):
        return describe_rooms(value)

    if isinstance(value, date):
        return show_date(value)

    if isinstance(value, (int, float)):
        return show_number(value)

    return str(value).replace("_", " ")


def question(
    name: str,
    times_asked: int,
    vague: bool
) -> str:

    if times_asked > STRICT_AFTER:

        if name in NUMBER_EXAMPLES:
            return NUMBER_HINT.format(
                example=NUMBER_EXAMPLES[name]
            )

        if name in STRICT_HINTS:
            return STRICT_HINTS[name]

    if vague and name in VAGUE_QUESTIONS:
        return VAGUE_QUESTIONS[name]

    return QUESTIONS.get(
        name,
        f"Could you tell me your preferred {label(name)}?"
    )


def greeting_line(message: str) -> str | None:
    words = set(
        re.findall(r"[a-z]+", message.lower())
    )

    if (
        words & {"hi", "hello", "hey", "hiya"}
        or re.search(
            r"\bgood (morning|afternoon|evening)\b",
            message.lower()
        )
    ):
        return "Hello!"

    if words & {"thanks", "thank", "thx", "ty"}:
        return "You're welcome!"

    return None


def change_note(
    before: TripSpec,
    after: TripSpec
) -> str | None:

    changes = []

    for name in QUESTIONS:
        old = getattr(before, name)
        new = getattr(after, name)

        if (
            old is not None
            and new is not None
            and old != new
        ):
            if name == "guest_nationality":
                changes.append(
                    f"{describe_nationality(old)} "
                    f"-> {describe_nationality(new)}"
                )

            else:
                changes.append(
                    f"{label(name)} "
                    f"{show_value(old)} -> {show_value(new)}"
                )

    return (
        f"Updated: {', '.join(changes)}."
        if changes
        else None
    )


def summary(spec: TripSpec) -> str:
    assumed = " (assumed from your last trip)"

    def mark(text: str, name: str) -> str:
        return (
            text + assumed
            if name in spec.from_memory
            else text
        )

    parts = []

    # Destination
    if spec.country:
        parts.append(
            f"{spec.country} ({spec.region})"
            if spec.region
            else spec.country
        )

    # Guest nationality
    if spec.guest_nationality:
        parts.append(
            mark(
                describe_nationality(
                    spec.guest_nationality
                ),
                "guest_nationality"
            )
        )

    # Trip duration and start date
    if spec.num_days:
        days = (
            f"{spec.num_days} "
            f"day{'s' if spec.num_days != 1 else ''}"
        )

        parts.append(
            f"{days} from {show_date(spec.start_date)}"
            if spec.start_date
            else days
        )

    # Total trip budget
    if spec.budget_amount:
        scope = (
            "per person"
            if spec.budget_scope == "per_person"
            else "in total"
        )

        parts.append(
            (
                f"{show_number(spec.budget_amount)} "
                f"{spec.budget_currency or ''} "
                f"{scope}"
            ).replace("  ", " ")
        )

    # Accommodation budget
    if spec.accommodation_budget_amount is not None:
        hotel_budget = show_number(
            spec.accommodation_budget_amount
        )

        currency = spec.budget_currency or ""

        parts.append(
            f"{hotel_budget} {currency} "
            f"{'per person ' if spec.accommodation_budget_scope == 'per_person' else ''}"
            "for accommodation"
            .replace("  ", " ")
            .strip()
        )

    # Number of travellers
    if spec.party_size:
        parts.append(
            f"{spec.party_size} "
            f"traveller{'s' if spec.party_size != 1 else ''}"
        )

    # Room configuration
    if spec.rooms:
        parts.append(
            describe_rooms(spec.rooms)
        )

    # Hotel star preferences
    if spec.hotel_stars:
        parts.append(
            mark(
                f"{spec.hotel_stars}-star hotels",
                "hotel_stars"
            )
        )

    # Minimum guest review score
    if spec.min_review_score is not None:
        parts.append(
            mark(
                f"reviews {spec.min_review_score:g}+",
                "min_review_score"
            )
        )

    # Traveller interests
    if spec.interests:
        parts.append(
            mark(
                f"interests: {', '.join(spec.interests)}",
                "interests"
            )
        )

    return (
        f"Here is what I have: "
        f"{' | '.join(parts)}. Is this right?"
    )


def build_reply(
    decision: Decision,
    before: TripSpec,
    message_type: str,
    ask_counts: dict[str, int],
    unclear: list[str] = (),
    side_answer: str | None = None,
    user_message: str = "",
    count_asks: bool = True,
) -> Reply:

    if decision.action == "confirmed":
        return Reply(CONFIRMED, {})

    asked = (
        decision.fields
        if decision.action in ("ask", "redirect")
        else []
    )

    # Counts are for consecutive questions
    counts = {
        name: ask_counts.get(name, 0) + count_asks
        for name in asked
    }

    questions = [
        question(
            name,
            counts[name],
            name in unclear
        )
        for name in asked
    ]

    parts = []

    greeting = greeting_line(user_message)

    if greeting:
        parts.append(greeting)

    if side_answer:
        parts.append(side_answer)

    note = change_note(before, decision.spec)

    if note:
        parts.append(note)

    parts.extend(decision.rejected.values())

    if decision.action == "redirect":

        if message_type == "non_english":
            parts.append(
                "For now I can only chat in English."
            )

        else:
            parts.append(
                "I can only help with planning your trip."
            )

        parts.extend(questions)

    elif decision.action == "clarify":
        parts.extend(decision.conflicts)
        parts.append("Which one is right?")

    elif decision.action == "ask_change":
        parts.append("What would you like to change?")

    elif decision.action == "ask":
        parts.extend(questions)

    else:
        parts.append(
            summary(decision.spec)
        )

    return Reply(
        " ".join(parts),
        counts
    )