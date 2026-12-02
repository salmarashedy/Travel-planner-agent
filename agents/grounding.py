import re
from datetime import date

from schemas.country import COUNTRY_ALIASES, normalize_country
from schemas.trip import ALLOWED_CURRENCIES, CURRENCY_WORDS

NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15,
    "twenty": 20, "solo": 1, "alone": 1, "couple": 2, "pair": 2, "both": 2,
}
PEOPLE_WORDS = {
    "me", "myself", "wife", "husband", "partner", "girlfriend", "boyfriend", "kid",
    "kids", "child", "children", "son", "sons", "daughter", "daughters", "baby",
    "friend", "friends", "family", "adult", "adults", "people", "person", "persons",
    "traveller", "travellers", "traveler", "travelers", "parents", "mom", "dad",
    "mother", "father", "brother", "sister", "group",
}
CHILD_WORDS = {
    "kid", "kids", "child", "children", "childern", "son", "sons", "daughter", "daughters",
    "baby", "babies", "toddler", "toddlers", "infant", "infants", "teen", "teens",
    "teenager", "teenagers", "boy", "boys", "girl", "girls",
}
FAMILY_WORDS = {"family", "families"}
ROOM_WORDS = {"room", "rooms"}
PER_PERSON_PHRASES = ("each", "per person", "pp", "a head", "per head", "apiece")
TOTAL_PHRASES = ("total", "altogether", "overall", "for all of us", "for everyone")
REVIEW_WORDS = ("review", "rating", "rated", "score")
RELATIVE_DATE_WORDS = {"today", "tomorrow", "next", "weekend", "week", "christmas", "easter"}
INTEREST_WORDS = {
    "history": {"history", "historic", "historical", "museum", "museums", "ruins",
                "castle", "castles", "ancient", "heritage", "culture", "cultural"},
    "food": {"food", "foodie", "eat", "eating", "cuisine", "restaurant", "restaurants",
             "dining", "wine"},
    "nature": {"nature", "hike", "hiking", "mountain", "mountains", "park", "parks",
               "forest", "lake", "lakes", "outdoors", "wildlife"},
    "shopping": {"shopping", "shop", "shops", "mall", "malls", "market", "markets", "boutiques"},
    "adventure": {"adventure", "adventures", "adventurous", "diving", "rafting",
                  "climbing", "skydiving", "safari"},
    "beaches": {"beach", "beaches", "seaside", "coast", "island", "islands", "swimming"},
}
NOT_MONEY = (
    "stars?|days?|nights?|weeks?|people|persons?|adults?|kids?|children|"
    "travell?ers?|of us|am|pm|th|st|nd|rd"
)
QUESTION_WORDS = {"is", "are", "what", "how", "can", "do", "does", "should", "when",
                  "where", "which", "why", "will", "would", "could"}
STOP_WORDS = {"the", "a", "an", "is", "are", "it", "in", "on", "to", "for", "of", "and",
              "or", "do", "does", "can", "what", "how", "there", "this", "that", "with"}


class Message:
    def __init__(self, text: str) -> None:
        self.raw = text
        # "1,500" -> "1500", but leave "Rome, Italy" alone
        self.text = re.sub(r"(?<=\d),(?=\d{3})", "", text.lower())
        self.words = set(re.findall(r"[\w€£$]+", self.text))
        self.raw_words = re.findall(r"[\w]+", text)

    def is_question(self) -> bool:
        first = next(iter(re.findall(r"\w+", self.text)), "")
        return "?" in self.text or first in QUESTION_WORDS

    def has(self, *phrases: str) -> bool:
        return any(re.search(rf"(?<!\w){re.escape(p)}(?!\w)", self.text) for p in phrases)

    def contains(self, *pieces: str) -> bool:
        return any(p in self.text for p in pieces)

    def mentions_amount(self, value: float) -> bool:
        # same as mentions_number, except "4-star" or "10 days" isn't money
        n = int(value) if float(value).is_integer() else value
        for match in re.finditer(rf"(?<![\w.]){re.escape(str(n))}(?![\w.])", self.text):
            if not re.match(rf"\s*-?\s*({NOT_MONEY})\b", self.text[match.end():]):
                return True
        thousands = f"{value / 1000:g}"
        return self.has(f"{thousands}k", f"{thousands} k", f"{thousands} grand", f"{thousands} thousand")

    def mentions_number(self, value: float) -> bool:
        n = int(value) if float(value).is_integer() else value
        if str(n) in self.words or any(NUMBER_WORDS.get(w) == n for w in self.words):
            return True
        thousands = f"{value / 1000:g}"
        return self.has(f"{thousands}k", f"{thousands} k", f"{thousands} grand", f"{thousands} thousand")


def _country_mentioned(country: str, msg: Message) -> bool:
    words = msg.raw_words
    for size in (3, 2, 1):
        for i in range(len(words) - size + 1):
            chunk = " ".join(words[i : i + size])
            # codes only in capitals, or "in"/"to"/"me" match India/Tonga/Montenegro
            if chunk.lower() not in COUNTRY_ALIASES and len(chunk) <= 3 and not chunk.isupper():
                continue
            try:
                if normalize_country(chunk) == country:
                    return True
            except ValueError:
                pass
    return False


MONTH_NAMES = [date(2000, m, 1).strftime("%B").lower() for m in range(1, 13)]


def date_mentioned(value: date, msg: Message) -> bool:
    # a month alone isn't enough ("in August" is vague, and the model fills in a day):
    # the day must be written ("15", "15th"), and if the message names any month,
    # it must name this one
    if msg.words & RELATIVE_DATE_WORDS:
        return True
    if not re.search(rf"(?<!\d){value.day}(?:st|nd|rd|th)?(?!\d)", msg.text):
        return False
    named = {i for i, name in enumerate(MONTH_NAMES, start=1) if msg.has(name, name[:3])}
    return not named or value.month in named


def is_grounded(field: str, value, msg: Message, region_kept: bool = False) -> bool:
    if field == "country":
        try:
            country = normalize_country(value)
        except ValueError:
            return True  # let validation reject it with a proper message
        return region_kept or _country_mentioned(country, msg)
    if field == "region":
        return not is_whole_message(value, msg) and all(
            w in msg.words for w in re.findall(r"\w+", value.lower())
        )
    if field == "party_size":
        return msg.mentions_number(value) or bool(msg.words & PEOPLE_WORDS)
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
        return msg.mentions_amount(value) and msg.has(
            "hotel", "hotels", "accommodation", "lodging"
        )
    if field == "budget_currency":
        code = str(value).strip().upper()
        return code.lower() in msg.words or any(
            msg.has(word) for word, c in CURRENCY_WORDS.items() if c == code
        )
    if field == "budget_scope":
        return msg.has(*PER_PERSON_PHRASES) if value == "per_person" else msg.has(*TOTAL_PHRASES)
    if field == "hotel_stars":
        return msg.contains("star") and msg.mentions_number(value)
    if field == "rooms":
        return rooms_grounded(value, msg)
    if field == "min_review_score":
        scores = re.findall(r"(?<![\w.-])-?\d+(?:\.\d+)?(?!\w|\.\d)", msg.text)
        return msg.contains(*REVIEW_WORDS) and any(
            float(score) == value for score in scores
        )
    return True


def rooms_grounded(rooms: list[dict], msg: Message) -> bool:
    # every number in the room plan must be in the message, so the model can't
    # invent a split, an adult count or a child's age
    if not msg.words & ROOM_WORDS:
        return False
    for room in rooms:
        count = room.get("count", 1)
        if count != 1 and not msg.mentions_number(count):
            return False
        if not (msg.mentions_number(room["adults"]) or msg.words & PEOPLE_WORDS):
            return False
        if not all(msg.mentions_number(age) for age in room.get("children_ages", [])):
            return False
    return True


def children_left_out(rooms: list[dict], msg: Message) -> bool:
    # "2 rooms for us and the kids" read as adults only: the ages are missing;
    # a "family" may have children too, unless the user says they are adults
    if any(r.get("children_ages") for r in rooms):
        return False
    family = bool(msg.words & FAMILY_WORDS) and not msg.words & {"adult", "adults"}
    return family or bool(msg.words & CHILD_WORDS)


def interest_mentioned(interest: str, msg: Message) -> bool:
    return bool(msg.words & INTEREST_WORDS[interest])


YES_REPLIES = {
    "yes", "y", "yeah", "yep", "yup", "ya", "ok", "okay", "k", "sure", "correct", "right",
    "exactly", "perfect", "confirm", "great", "yes please", "looks good", "sounds good",
    "all good", "that's right", "thats right", "go ahead", "that is right",
}
NO_REPLIES = {"no", "n", "nope", "nah", "wrong", "incorrect", "not right", "that's wrong"}
NOTHING_REPLIES = {"nothing", "nth", "none", "nvm", "never mind", "no changes", "nothing to change"}
NO_STARTS = {"no", "nope", "nah", "wrong"}


def correct_message_type(model_type: str, message: str) -> str:
    text = " ".join(re.findall(r"[\w']+", message.lower()))
    if text in YES_REPLIES:
        return "yes"
    if text in NOTHING_REPLIES:
        return "trip_info"
    if text in NO_REPLIES:
        return "no"
    if text.split(" ")[0] in NO_STARTS and model_type in ("trip_info", "greeting", "yes"):
        return "no"
    # the model calls slang like "nth" non-English; only override that for short text
    if model_type == "non_english" and message.isascii() and len(text.split()) <= 3:
        return "off_topic"
    return model_type


MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"}
UNCLEAR_HINTS = {
    "budget_amount": {"cheap", "budget", "money", "expensive", "afford", "affordable", "luxury",
                      "price", "cost", "spend", "pricey", "dollars", "pounds", "euros", "$", "£"},
    "budget_currency": {"$", "£", "dollar", "dollars", "pound", "pounds", "currency", "bucks"},
    "start_date": MONTHS | {m[:3] for m in MONTHS} | {
        "summer", "winter", "spring", "autumn", "fall", "soon", "next", "holiday", "holidays",
        "christmas", "easter", "weekend", "month", "year", "decamber"},
    "num_days": {"few", "couple", "several", "week", "weeks", "while", "days", "nights"},
    "party_size": PEOPLE_WORDS | {"few", "some", "us", "we", "group", "couple"},
    "rooms": ROOM_WORDS | CHILD_WORDS,
    "country": {"somewhere", "anywhere", "europe", "asia", "africa", "america", "abroad"},
}


def unclear_mentioned(field: str, msg: Message) -> bool:
    hints = UNCLEAR_HINTS.get(field)
    return hints is None or bool(msg.words & hints)


def recover_currency(extraction, msg: Message):
    # the model sometimes gives a budget but leaves out a currency the user wrote;
    # fill it in only when the message names exactly one currency, using the same
    # check merge uses, so "$" or "pounds" on their own still never count
    updates = extraction.updates
    if updates.budget_currency is not None:
        return extraction
    if updates.budget_amount is None and updates.accommodation_budget_amount is None:
        return extraction
    if any(c.field == "budget_currency" for c in extraction.conflicts):
        return extraction
    named = [code for code in ALLOWED_CURRENCIES if is_grounded("budget_currency", code, msg)]
    if len(named) != 1:
        return extraction
    return extraction.model_copy(update={
        "updates": updates.model_copy(update={"budget_currency": named[0]}),
        "unclear": [f for f in extraction.unclear if f != "budget_currency"],
    })


def tidy_extraction(extraction, message: str):
    msg = Message(message)
    tidied = extraction.model_copy(update={
        "message_type": correct_message_type(extraction.message_type, message),
        "unclear": [f for f in extraction.unclear if unclear_mentioned(f, msg)],
    })
    return recover_currency(tidied, msg)


def question_mentioned(question: str, msg: Message) -> bool:
    if not msg.is_question():
        return False
    words = {w for w in re.findall(r"\w+", question.lower()) if len(w) > 2} - STOP_WORDS
    return bool(words & msg.words)


def is_whole_message(value: str, msg: Message) -> bool:
    words = re.findall(r"\w+", value.lower())
    return len(words) >= 3 and words == re.findall(r"\w+", msg.text)


def either_or(value: float, msg: Message) -> list[str] | None:
    n = str(int(value) if float(value).is_integer() else value)
    for a, b in re.findall(r"(\d[\d.]*k?)\s*(?:or|/)\s*(\d[\d.]*k?)", msg.text):
        if n in (a, b):
            return [a, b]
    return None
