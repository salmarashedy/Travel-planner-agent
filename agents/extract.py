import json
import logging
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from string import Template
from typing import Any, Protocol, get_args

from pydantic import ValidationError

from core.exceptions import LLMClientError
from schemas.trip import Conflict, Extraction, FieldName, Interest, TripSpec, Updates

logger = logging.getLogger(__name__)

PROMPT_VERSION = "extract_v1"
PROMPTS_DIR = Path(__file__).parent / "prompts"
PROMPT = Template((PROMPTS_DIR / f"{PROMPT_VERSION}.txt").read_text("utf-8"))
EXAMPLES = json.loads((PROMPTS_DIR / f"{PROMPT_VERSION}_examples.json").read_text("utf-8"))
SCHEMA = Extraction.model_json_schema()
HISTORY_TURNS = 2

MESSAGE_TYPES = get_args(Extraction.model_fields["message_type"].annotation)
NESTED_BY_MISTAKE = ("interests_add", "interests_remove", "unclear", "conflicts", "side_question")
NUMBER_FIELDS = (
    "num_days", "budget_amount", "accommodation_budget_amount",
    "party_size", "hotel_stars", "min_review_score",
)


class StructuredLLM(Protocol):
    async def chat_structured(
        self,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        max_tokens: int | None = None,
        free_order: bool = False,
    ) -> str: ...


def next_occurrence(month: int, day: int, today: date) -> date:
    candidate = date(today.year, month, day)
    return candidate if candidate >= today else candidate.replace(year=today.year + 1)


def year_rule(today: date) -> str:
    # small models get the year wrong, so give them real dates
    jan, dec = next_occurrence(1, 15, today), next_occurrence(12, 20, today)
    return (
        f"A date without a year means its next time: on or after {today:%d %B} is "
        f"{today.year}, before {today:%d %B} is {today.year + 1}. "
        f'For example "January 15" is {jan.isoformat()} and "December 20" is {dec.isoformat()}.'
    )


def example_turns(today: date) -> list[dict[str, str]]:
    # qwen3:4b follows examples much better as chat turns than in the prompt
    dates = {
        "{jan_15}": next_occurrence(1, 15, today).isoformat(),
        "{jan_19}": next_occurrence(1, 19, today).isoformat(),
    }
    turns = []
    for example in EXAMPLES:
        answer = json.dumps(example["answer"])
        for placeholder, value in dates.items():
            answer = answer.replace(placeholder, value)
        turns.append({"role": "user", "content": example["message"]})
        turns.append({"role": "assistant", "content": answer})
    return turns


def build_messages(
    message: str,
    spec: TripSpec,
    today: date,
    last_question: str | None = None,
    history: Sequence[dict[str, str]] = (),
) -> list[dict[str, str]]:
    known = spec.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
    recent = "\n".join(f"{m['role']}: {m['content']}" for m in history[-HISTORY_TURNS:])

    system = PROMPT.substitute(
        today=today.strftime("%A %d %B %Y"),
        year_rule=year_rule(today),
        trip_spec=json.dumps(known) if known else "nothing yet",
        last_question=last_question or "none",
        history=recent or "none",
        schema=json.dumps(SCHEMA),
    )
    return [
        {"role": "system", "content": system},
        *example_turns(today),
        {"role": "user", "content": message},
    ]


def _items(data: dict, name: str, ok, dropped: list[str]) -> list:
    value = data.get(name)
    if value is None:
        return []
    if not isinstance(value, list):
        dropped.append(f"{name}={value!r}")
        return []
    kept = []
    for item in value:
        if ok(item):
            kept.append(item)
        else:
            dropped.append(f"{name} item {item!r}")
    return kept


def _is_conflict(item) -> bool:
    try:
        Conflict.model_validate(item)
    except ValidationError:
        return False
    return True


def parse_extraction(raw: str) -> Extraction:
    """Read the model's JSON one field at a time, so one bad value doesn't cost the rest.

    Raises ValueError (broken JSON, or no usable message_type) so the caller can retry.
    """
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("The answer must be a single JSON object.")
    dropped: list[str] = []

    updates = data.get("updates")
    if not isinstance(updates, dict):
        if updates is not None:
            dropped.append(f"updates={updates!r}")
        updates = {}
    kept_updates = {}
    for name, value in updates.items():
        if name in NESTED_BY_MISTAKE and name not in data:
            # without a schema the model sometimes puts these inside "updates"
            data[name] = value
            continue
        if value is None:
            continue
        if name in NUMBER_FIELDS and isinstance(value, str):
            value = value.replace(",", "").strip()  # "3,000" -> "3000"
        try:
            Updates.model_validate({name: value})
        except ValidationError:
            dropped.append(f"{name}={value!r}")
            continue
        kept_updates[name] = value

    side_question = data.get("side_question")
    if not isinstance(side_question, str) or not side_question.strip():
        if side_question is not None:
            dropped.append(f"side_question={side_question!r}")
        side_question = None

    message_type = data.get("message_type")
    if message_type not in MESSAGE_TYPES and (kept_updates or side_question):
        # e.g. "side_question"; the prompt says a message with trip details or a
        # travel question is trip_info
        dropped.append(f"message_type={message_type!r}")
        message_type = "trip_info"

    extraction = Extraction(
        message_type=message_type,
        updates=kept_updates,
        interests_add=_items(data, "interests_add", lambda i: i in get_args(Interest), dropped),
        interests_remove=_items(data, "interests_remove", lambda i: i in get_args(Interest), dropped),
        unclear=_items(data, "unclear", lambda f: f in get_args(FieldName), dropped),
        conflicts=_items(data, "conflicts", _is_conflict, dropped),
        side_question=side_question,
    )
    if dropped:
        logger.info("ignored invalid parts of the model's answer: %s", ", ".join(dropped))
    return extraction


async def extract(
    llm: StructuredLLM,
    message: str,
    spec: TripSpec,
    today: date,
    last_question: str | None = None,
    history: Sequence[dict[str, str]] = (),
) -> Extraction | None:
    messages = build_messages(message, spec, today, last_question, history)

    for attempt in (1, 2):
        try:
            # the schema stays in the prompt; free_order lets the model write the keys
            # in whatever order the user gave the details
            raw = await llm.chat_structured(messages, SCHEMA, free_order=True)
        except LLMClientError as exc:
            # no point retrying if Ollama is down
            logger.warning("extraction call failed: %s", exc)
            return None

        try:
            return parse_extraction(raw)
        except ValueError as exc:  # broken JSON or a ValidationError
            logger.warning("invalid extraction (attempt %d): %s", attempt, exc)
            messages = messages + [
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": f"That JSON was not valid:\n{exc}\nReply again with corrected JSON only.",
                },
            ]

    return None
