import re
from datetime import date

from schemas.country import (
    COUNTRY_ALIASES,
    NATIONALITY_ALIASES,
    normalize_country,
    normalize_nationality,
)

from schemas.trip import ALLOWED_CURRENCIES, CURRENCY_WORDS, Extraction


NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "solo": 1, "alone": 1, "couple": 2, "pair": 2, "both": 2,
}


PEOPLE_WORDS = {
    "me", "myself", "wife", "husband", "partner", "girlfriend",
    "boyfriend", "kid", "kids", "child", "children", "son",
    "sons", "daughter", "daughters", "baby", "friend", "friends",
    "family", "adult", "adults", "people", "person", "persons",
    "traveller", "travellers", "traveler", "travelers", "parents",
    "mom", "dad", "mother", "father", "brother", "sister", "group",
}


CHILD_WORDS = {
    "kid", "kids", "child", "children", "childern", "son",
    "sons", "daughter", "daughters", "baby", "babies", "toddler",
    "toddlers", "infant", "infants", "teen", "teens",
    "teenager", "teenagers", "boy", "boys", "girl", "girls",
}


FAMILY_WORDS = {"family", "families"}

ROOM_WORDS = {"room", "rooms"}


PER_PERSON_PHRASES = (
    "each", "per person", "pp", "a head", "per head", "apiece"
)


PER_NIGHT_PHRASES = ("per night", "a night", "each night", "every night", "nightly", "/night")


ACCOMMODATION_WORDS = ("hotel", "hotels", "accommodation", "lodging")


# in an answer about accommodation, these mean the amount is for the trip after all
WHOLE_TRIP_PHRASES = ("trip", "whole budget", "total budget", "overall budget")


TOTAL_PHRASES = (
    "total", "altogether", "overall", "for all of us", "for everyone"
)


REVIEW_WORDS = (
    "review", "rating", "rated", "score"
)


RELATIVE_DATE_WORDS = {
    "today", "tomorrow", "next", "weekend",
    "week", "christmas", "easter"
}


INTEREST_WORDS = {
    "history": {
        "history", "historic", "historical", "museum", "museums",
        "ruins", "castle", "castles", "ancient", "heritage",
        "culture", "cultural"
    },
    "food": {
        "food", "foodie", "eat", "eating", "cuisine",
        "restaurant", "restaurants", "dining", "wine"
    },
    "nature": {
        "nature", "hike", "hiking", "mountain", "mountains",
        "park", "parks", "forest", "lake", "lakes",
        "outdoors", "wildlife"
    },
    "shopping": {
        "shopping", "shop", "shops", "mall", "malls",
        "market", "markets", "boutiques"
    },
    "adventure": {
        "adventure", "adventures", "adventurous", "diving",
        "rafting", "climbing", "skydiving", "safari"
    },
    "beaches": {
        "beach", "beaches", "seaside", "coast",
        "island", "islands", "swimming"
    },
}


NOT_MONEY = (
    "stars?|days?|nights?|weeks?|people|persons?|adults?|kids?|children|"
    "travell?ers?|of us|am|pm|th|st|nd|rd"
)


QUESTION_WORDS = {
    "is", "are", "what", "how", "can", "do", "does",
    "should", "when", "where", "which", "why", "will",
    "would", "could"
}


STOP_WORDS = {
    "the", "a", "an", "is", "are", "it", "in", "on",
    "to", "for", "of", "and", "or", "do", "does",
    "can", "what", "how", "there", "this", "that", "with"
}


# Currency codes that can also appear as ordinary English words
AMBIGUOUS_CURRENCY_CODES = {
    "ALL", "TRY", "MAD", "TOP", "PEN", "COP",
    "GEL", "BOB", "BAM", "MOP", "RUB", "SOS",
    "ANG", "ARS", "BBD", "BND", "CAD", "CUP",
    "DOP", "ERN", "KES", "KID", "LAK", "LIT",
    "LOT", "MUR", "NAD", "NIO", "RAN", "RON",
    "SLL", "SOM", "TND", "WON", "ZAR",
}


CURRENCY_CODES = frozenset(ALLOWED_CURRENCIES)


CURRENCY_NAME_PATTERNS = {
    word: re.compile(
        rf"(?<!\w){re.escape(word).replace(chr(92) + ' ', chr(92) + 's+')}(?!\w)",
        re.IGNORECASE
    )
    for word in CURRENCY_WORDS
    if word != "€"
}


class Message:
    def __init__(self, text: str) -> None:
        self.raw = text

        # "1,500" -> "1500", but leave "Rome, Italy" alone
        self.text = re.sub(
            r"(?<=\d),(?=\d{3})",
            "",
            text.lower()
        )

        self.words = set(
            re.findall(r"[\w€£$]+", self.text)
        )

        self.raw_words = re.findall(r"[\w]+", text)

        self._currencies: set[str] | None = None

    def is_question(self) -> bool:
        first = next(
            iter(re.findall(r"\w+", self.text)),
            ""
        )

        return "?" in self.text or first in QUESTION_WORDS

    def has(self, *phrases: str) -> bool:
        return any(
            re.search(
                rf"(?<!\w){re.escape(p)}(?!\w)",
                self.text
            )
            for p in phrases
        )

    def contains(self, *pieces: str) -> bool:
        return any(
            p in self.text
            for p in pieces
        )

    def mentions_amount(self, value: float) -> bool:
        # "4-star" or "10 days" isn't money
        n = int(value) if float(value).is_integer() else value

        for match in re.finditer(
            rf"(?<![\w.]){re.escape(str(n))}(?![\w.])",
            self.text
        ):
            if not re.match(
                rf"\s*-?\s*({NOT_MONEY})\b",
                self.text[match.end():]
            ):
                return True

        # Support amounts directly attached to currency codes
        amount = re.escape(str(n))

        for code in self.mentioned_currencies():
            pattern = (
                rf"(?<![\w.])"
                rf"(?:{code}{amount}|{amount}{code})"
                rf"(?![\w.])"
            )

            if re.search(pattern, self.text, re.IGNORECASE):
                return True

        thousands = f"{value / 1000:g}"

        return self.has(
            f"{thousands}k",
            f"{thousands} k",
            f"{thousands} grand",
            f"{thousands} thousand"
        )

    def mentions_number(self, value: float) -> bool:
        n = int(value) if float(value).is_integer() else value

        if str(n) in self.words or any(
            NUMBER_WORDS.get(w) == n
            for w in self.words
        ):
            return True

        thousands = f"{value / 1000:g}"

        return self.has(
            f"{thousands}k",
            f"{thousands} k",
            f"{thousands} grand",
            f"{thousands} thousand"
        )

    def mentioned_currencies(self) -> set[str]:
        if self._currencies is None:
            self._currencies = detect_currencies(self)

        return self._currencies


# --- Currency detection ------------------------------------------------------


def detect_currencies(msg: Message) -> set[str]:
    currencies = set()

    # Recognize currency names
    for word, pattern in CURRENCY_NAME_PATTERNS.items():
        code = CURRENCY_WORDS[word]

        if code in CURRENCY_CODES and pattern.search(msg.text):
            currencies.add(code)

    # The euro symbol is unambiguous
    if "€" in msg.raw:
        currencies.add("EUR")

    # Recognize three-letter currency codes
    for match in re.finditer(
        r"(?<![A-Za-z_])([A-Za-z]{3})(?![A-Za-z_])",
        msg.raw
    ):
        token = match.group(1)
        code = token.upper()

        if code not in CURRENCY_CODES:
            continue

        if code in AMBIGUOUS_CURRENCY_CODES:
            before = msg.raw[:match.start()]
            after = msg.raw[match.end():]

            amount_before = re.search(
                r"\d(?:[.,]\d+)?(?:[kK])?\s*$",
                before
            )

            amount_after = re.match(
                r"\s*\d[\d,.]*(?:[kK])?(?!\w)",
                after
            )

            explicit_currency = re.search(
                r"\b(?:currency|currency is|currency code|priced in|currency\s+to)"
                r"\s*[:=]?\s*$",
                before,
                re.IGNORECASE
            )

            standalone = (
                msg.raw.strip().strip(".!?").strip() == token
            )

            if amount_before:
                currencies.add(code)

            elif explicit_currency:
                currencies.add(code)

            elif token.isupper() and standalone:
                currencies.add(code)

            elif token.isupper() and amount_after:
                if not re.match(
                    rf"\s*\d[\d,.]*\s*-?\s*({NOT_MONEY})\b",
                    after,
                    re.IGNORECASE
                ):
                    currencies.add(code)

            continue

        currencies.add(code)

    return currencies


# --- Guest nationality detection ---------------------------------------------


_NATIONALITY_WORDS = "|".join(
    re.escape(name)
    for name in sorted(
        NATIONALITY_ALIASES,
        key=len,
        reverse=True
    )
)


_SELF_DESCRIPTION = re.compile(
    rf"\b(?:i am|i'm|we are|we're) "
    rf"(?:an? )?({_NATIONALITY_WORDS})"
    r"(?=$|[.,;!]| (?:citizens?|nationals?|passport holders?|"
    r"and|but|visiting|travell?ing|going|planning|from|living)\b)",
    re.IGNORECASE,
)


_CITIZENSHIP = re.compile(
    r"(?:(?:^|\bmy |\bour |^guest )"
    r"(?:nationality|citizenship|country of citizenship)"
    r"(?: is | are | *[:=])"
    r"|\b(?:i am|i'm) a citizen of "
    r"|\b(?:we are|we're) citizens of )"
    r" *(?P<name>.+?)"
    r"(?=$|[,;!]|\.(?: |$)| "
    r"(?:and|but|visiting|travell?ing|going|planning|living)\b)",
    re.IGNORECASE,
)


def nationality_mentioned(value: str, msg: Message) -> bool:
    """Match a stated nationality independently of destination and currency."""

    try:
        expected = normalize_nationality(value)

    except ValueError:
        return False

    text = " ".join(
        msg.raw.replace("’", "'").split()
    )

    if not text:
        return False

    # Avoid hypothetical nationality statements
    if re.search(
        r"\b(?:if|suppose|imagine|pretend)\b",
        text,
        re.IGNORECASE
    ):
        return False

    # A standalone nationality can be a short answer
    answer = text.rstrip(".!").casefold()

    if answer in NATIONALITY_ALIASES:
        return NATIONALITY_ALIASES[answer] == expected

    # Avoid choosing between multiple nationalities
    if re.search(
        rf"\b(?:and|or) (?:{_NATIONALITY_WORDS})(?:$|[.,;!])",
        text,
        re.IGNORECASE
    ):
        return False

    codes = set()

    for clause in re.split(r"(?<=[.!?]) +", text):

        if "?" in clause:
            continue

        for match in _SELF_DESCRIPTION.finditer(clause):
            nationality = match.group(1).casefold()

            codes.add(
                NATIONALITY_ALIASES[nationality]
            )

        for match in _CITIZENSHIP.finditer(clause):
            name = match.group("name").strip()

            if len(name) <= 3 and not name.isupper():
                continue

            try:
                codes.add(
                    normalize_nationality(name)
                )

            except ValueError:
                continue

    return codes == {expected}


# --- Destination country detection -------------------------------------------


def _country_mentioned(country: str, msg: Message) -> bool:
    words = msg.raw_words

    for size in (3, 2, 1):
        for i in range(len(words) - size + 1):
            chunk = " ".join(words[i:i + size])

            # Codes only in capitals to avoid ordinary English words
            if (
                chunk.lower() not in COUNTRY_ALIASES
                and len(chunk) <= 3
                and not chunk.isupper()
            ):
                continue

            try:
                if normalize_country(chunk) == country:
                    return True

            except ValueError:
                pass

    return False


MONTH_NAMES = [
    date(2000, m, 1).strftime("%B").lower()
    for m in range(1, 13)
]


def date_mentioned(value: date, msg: Message) -> bool:
    if msg.words & RELATIVE_DATE_WORDS:
        return True

    if not re.search(
        rf"(?<!\d){value.day}(?:st|nd|rd|th)?(?!\d)",
        msg.text
    ):
        return False

    named = {
        i
        for i, name in enumerate(MONTH_NAMES, start=1)
        if msg.has(name, name[:3])
    }

    return not named or value.month in named


# --- Validate extracted values against the user's message --------------------


def is_grounded(
    field: str,
    value,
    msg: Message,
    region_kept: bool = False,
    pending: str | None = None
) -> bool:

    if field == "guest_nationality":
        return nationality_mentioned(value, msg)

    if field == "country":
        try:
            country = normalize_country(value)

        except ValueError:
            return True

        return region_kept or _country_mentioned(country, msg)

    if field == "region":
        return not is_whole_message(value, msg) and all(
            w in msg.words
            for w in re.findall(r"\w+", value.lower())
        )

    if field == "party_size":
        return (
            msg.mentions_number(value)
            or bool(msg.words & PEOPLE_WORDS)
        )

    if field == "num_days":
        return (
            msg.mentions_number(value)
            or (value % 7 == 0 and msg.contains("week"))
            or (value == 14 and msg.has("fortnight"))
            or (value in (2, 3) and msg.has("weekend"))
        )

    if field == "budget_amount":
        return msg.mentions_amount(value)

    if field == "accommodation_budget_amount":
        # "800" is enough when we have just asked for this amount
        return msg.mentions_amount(value) and (
            pending == "accommodation_budget_amount"
            or msg.has(*ACCOMMODATION_WORDS)
        )

    if field == "budget_currency":
        text = " ".join(
            str(value).strip().lower().split()
        )

        code = CURRENCY_WORDS.get(
            text,
            text.upper()
        )

        if code not in CURRENCY_CODES:
            return msg.has(text)

        return code in msg.mentioned_currencies()

    if field == "budget_scope":
        return (
            msg.has(*PER_PERSON_PHRASES)
            if value == "per_person"
            else msg.has(*TOTAL_PHRASES)
        )

    if field == "hotel_stars":
        return (
            msg.contains("star")
            and msg.mentions_number(value)
        )

    if field == "rooms":
        return rooms_grounded(value, msg)

    if field == "min_review_score":
        scores = re.findall(
            r"(?<![\w.-])-?\d+(?:\.\d+)?(?!\w|\.\d)",
            msg.text
        )

        return msg.contains(*REVIEW_WORDS) and any(
            float(score) == value
            for score in scores
        )

    return True


# --- Accommodation budget -----------------------------------------------------


BARE_AMOUNT = re.compile(
    r"(?:(?:about|around|roughly|maybe|up to|max|maximum|at most|no more than|under|say|"
    r"i can spend|we can spend|it's|its) )*"
    r"[a-z]{0,3} ?[$€£¥]? ?(?P<number>\d+(?:\.\d+)?) ?(?P<thousands>k\b)?"
    r" ?(?:[$€£¥]|[a-z]{3,}(?: [a-z]+)?)?"
    r"(?: (?:max|maximum|total|in total|each|per person|pp))?"
)


def bare_amount(msg: Message) -> float | None:
    """The amount in a message that is only an amount: "800", "about 800 USD", "1.5k"."""
    text = " ".join(msg.text.split()).strip(" .!")
    match = BARE_AMOUNT.fullmatch(text)

    if not match:
        return None

    value = float(match["number"]) * (1000 if match["thousands"] else 1)

    return value if value > 0 and msg.mentions_amount(value) else None


def answer_accommodation(extraction, msg: Message):
    """Read an amount as the accommodation budget when that is what we just asked for.

    The model often files a bare "800" under the trip budget, or finds nothing in it.
    """
    updates = extraction.updates

    if msg.has(*WHOLE_TRIP_PHRASES) or updates.accommodation_budget_amount is not None:
        # with both reported, a repeated number is one answer, not two budgets
        if (
            updates.budget_amount is not None
            and updates.budget_amount == updates.accommodation_budget_amount
            and not msg.has(*WHOLE_TRIP_PHRASES)
        ):
            return extraction.model_copy(update={
                "updates": updates.model_copy(update={"budget_amount": None})
            })
        return extraction

    amount = updates.budget_amount or bare_amount(msg)

    if amount is None:
        return extraction

    return extraction.model_copy(update={
        "message_type": "trip_info",
        "updates": updates.model_copy(update={
            "accommodation_budget_amount": amount,
            "budget_amount": None,
        }),
        "unclear": [f for f in extraction.unclear if f != "budget_amount"],
    })


def amount_is_per_person(value: float, msg: Message) -> bool:
    """Whether "each" or "per person" is said about this very amount."""
    n = str(int(value) if float(value).is_integer() else value)
    amounts = [re.escape(n), rf"{re.escape(f'{value / 1000:g}')} ?k"]
    phrases = "|".join(re.escape(p) for p in PER_PERSON_PHRASES)

    return bool(re.search(
        rf"(?<![\w.])(?:{'|'.join(amounts)})(?![\w.])"
        # up to four words, but not into the next amount or clause
        rf"(?:(?! and\b)[^\d,.;]){{0,40}}?(?<!\w)(?:{phrases})(?!\w)",
        msg.text,
    ))


# --- Room validation ---------------------------------------------------------


def rooms_grounded(
    rooms: list[dict],
    msg: Message
) -> bool:

    if not msg.words & ROOM_WORDS:
        return False

    for room in rooms:
        count = room.get("count", 1)

        if count != 1 and not msg.mentions_number(count):
            return False

        if not (
            msg.mentions_number(room["adults"])
            or msg.words & PEOPLE_WORDS
        ):
            return False

        if not all(
            msg.mentions_number(age)
            for age in room.get("children_ages", [])
        ):
            return False

    return True


def children_left_out(
    rooms: list[dict],
    msg: Message
) -> bool:

    if any(
        r.get("children_ages")
        for r in rooms
    ):
        return False

    family = (
        bool(msg.words & FAMILY_WORDS)
        and not msg.words & {"adult", "adults"}
    )

    return family or bool(msg.words & CHILD_WORDS)


def interest_mentioned(
    interest: str,
    msg: Message
) -> bool:
    return bool(
        msg.words & INTEREST_WORDS[interest]
    )


# --- Message classification --------------------------------------------------


YES_REPLIES = {
    "yes", "y", "yeah", "yep", "yup", "ya", "ok",
    "okay", "k", "sure", "correct", "right", "exactly",
    "perfect", "confirm", "great", "yes please",
    "looks good", "sounds good", "all good",
    "that's right", "thats right", "go ahead",
    "that is right",
}


NO_REPLIES = {
    "no", "n", "nope", "nah", "wrong",
    "incorrect", "not right", "that's wrong"
}


NOTHING_REPLIES = {
    "nothing", "nth", "none", "nvm", "never mind",
    "no changes", "nothing to change"
}


NO_STARTS = {
    "no", "nope", "nah", "wrong"
}


def correct_message_type(
    model_type: str,
    message: str
) -> str:

    text = " ".join(
        re.findall(r"[\w']+", message.lower())
    )

    if text in YES_REPLIES:
        return "yes"

    if text in NOTHING_REPLIES:
        return "trip_info"

    if text in NO_REPLIES:
        return "no"

    if (
        text.split(" ")[0] in NO_STARTS
        and model_type in ("trip_info", "greeting", "yes")
    ):
        return "no"

    if (
        model_type == "non_english"
        and message.isascii()
        and len(text.split()) <= 3
    ):
        return "off_topic"

    return model_type


MONTHS = {
    "january", "february", "march", "april",
    "may", "june", "july", "august",
    "september", "october", "november", "december"
}


UNCLEAR_HINTS = {
    "budget_amount": {
        "cheap", "budget", "money", "expensive",
        "afford", "affordable", "luxury", "price",
        "cost", "spend", "pricey", "dollars",
        "pounds", "euros", "$", "£"
    },

    "budget_currency": {
        "$", "£", "¥", "dollar", "dollars",
        "pound", "pounds", "currency", "bucks",
        "rupee", "rupees", "dirham", "dirhams",
        "dinar", "dinars", "peso", "pesos",
        "riyal", "riyals", "franc", "francs"
    },

    "start_date": MONTHS | {m[:3] for m in MONTHS} | {
        "summer", "winter", "spring", "autumn",
        "fall", "soon", "next", "holiday", "holidays",
        "christmas", "easter", "weekend", "month",
        "year", "decamber"
    },

    "num_days": {
        "few", "couple", "several", "week",
        "weeks", "while", "days", "nights"
    },

    "party_size": PEOPLE_WORDS | {
        "few", "some", "us", "we", "group", "couple"
    },

    "rooms": ROOM_WORDS | CHILD_WORDS,

    "country": {
        "somewhere", "anywhere", "europe",
        "asia", "africa", "america", "abroad"
    },
}


def unclear_mentioned(
    field: str,
    msg: Message
) -> bool:

    hints = UNCLEAR_HINTS.get(field)

    if field == "budget_currency":
        if any(
            symbol in msg.raw
            for symbol in ("$", "£", "¥")
        ):
            return True

    return hints is None or bool(msg.words & hints)


# --- Currency recovery -------------------------------------------------------


def recover_currency(extraction, msg: Message):
    updates = extraction.updates

    if updates.budget_currency is not None:
        return extraction

    if (
        updates.budget_amount is None
        and updates.accommodation_budget_amount is None
    ):
        return extraction

    if any(
        c.field == "budget_currency"
        for c in extraction.conflicts
    ):
        return extraction

    named = msg.mentioned_currencies()

    if len(named) != 1:
        return extraction

    currency = next(iter(named))

    return extraction.model_copy(
        update={
            "updates": updates.model_copy(
                update={
                    "budget_currency": currency
                }
            ),
            "unclear": [
                f
                for f in extraction.unclear
                if f != "budget_currency"
            ],
        }
    )


def tidy_extraction(extraction, message: str, pending: str | None = None):
    # Handle explicit currency-only changes
    # even when the LLM misses the update.

    match = re.fullmatch(
        r"(?:actually,? )?(?:please )?(?:change|switch|set) "
        r"(?:(?:my|the|our) )?(?:budget )?currency to ([a-z]{3})[.!]?",
        " ".join(message.split()),
        re.IGNORECASE,
    )

    if match and match[1].upper() in CURRENCY_CODES:
        return Extraction(
            message_type="trip_info",
            updates={
                "budget_currency": match[1].upper()
            },
        )

    msg = Message(message)

    tidied = extraction.model_copy(
        update={
            "message_type": correct_message_type(
                extraction.message_type,
                message
            ),
            "unclear": [
                f
                for f in extraction.unclear
                if unclear_mentioned(f, msg)
            ],
        }
    )

    if pending == "accommodation_budget_amount":
        tidied = answer_accommodation(tidied, msg)

    return recover_currency(tidied, msg)


def question_mentioned(
    question: str,
    msg: Message
) -> bool:

    if not msg.is_question():
        return False

    words = {
        w
        for w in re.findall(r"\w+", question.lower())
        if len(w) > 2
    } - STOP_WORDS

    return bool(words & msg.words)


def is_whole_message(
    value: str,
    msg: Message
) -> bool:

    words = re.findall(
        r"\w+",
        value.lower()
    )

    return (
        len(words) >= 3
        and words == re.findall(r"\w+", msg.text)
    )


def either_or(
    value: float,
    msg: Message
) -> list[str] | None:

    n = str(
        int(value)
        if float(value).is_integer()
        else value
    )

    for a, b in re.findall(
        r"(\d[\d.]*k?)\s*(?:or|/)\s*(\d[\d.]*k?)",
        msg.text
    ):
        if n in (a, b):
            return [a, b]

    return None