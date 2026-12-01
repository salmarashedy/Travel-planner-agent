# Part A: the model may write the JSON keys in any order, and one bad field
# doesn't throw away the rest of the answer.

import json
from datetime import date

import httpx
import pytest

from agents.extract import SCHEMA, extract, parse_extraction
from agents.merge import merge
from agents.side_answer import answer_side_question
from core.config import Settings
from schemas.trip import TripSpec
from services.llm_client import OllamaClient

TODAY = date(2026, 11, 21)


class Recorder:
    """Returns the given answers and remembers the free_order flag of each call."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.free_order = []

    async def chat_structured(self, messages, schema, max_tokens=None, free_order=False):
        self.free_order.append(free_order)
        return self.answers.pop(0)


def ollama(handler) -> OllamaClient:
    return OllamaClient(Settings(), client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_free_order_asks_ollama_for_plain_json_and_the_default_keeps_the_schema():
    formats = []

    def handler(request: httpx.Request) -> httpx.Response:
        formats.append(json.loads(request.content)["format"])
        return httpx.Response(200, json={"message": {"content": "{}"}})

    client = ollama(handler)
    await client.chat_structured([], SCHEMA, free_order=True)
    await client.chat_structured([], SCHEMA)
    assert formats == ["json", SCHEMA]


async def test_extraction_uses_free_order():
    llm = Recorder('{"message_type": "greeting"}')
    await extract(llm, "hi", TripSpec(), TODAY)
    assert llm.free_order == [True]


async def test_side_answers_keep_the_schema():
    llm = Recorder('{"answer": "It is mild."}')
    await answer_side_question(llm, "Is Rome nice in winter?")
    assert llm.free_order == [False]


def test_key_order_does_not_change_the_result():
    budget_first = ('{"message_type": "trip_info", "updates": {"budget_amount": 3000, '
                    '"budget_currency": "USD", "party_size": 2, "country": "Italy"}}')
    people_first = ('{"updates": {"party_size": 2, "country": "Italy", "budget_currency": "USD", '
                    '"budget_amount": 3000}, "message_type": "trip_info"}')
    assert parse_extraction(budget_first) == parse_extraction(people_first)


def test_one_bad_value_keeps_the_others():
    ex = parse_extraction('{"message_type": "trip_info", "updates": '
                          '{"num_days": "five days", "budget_amount": 3000, "country": "Italy"}}')
    assert ex.updates.num_days is None
    assert ex.updates.budget_amount == 3000
    assert ex.updates.country == "Italy"


def test_unknown_update_keys_are_ignored():
    ex = parse_extraction('{"message_type": "trip_info", "updates": {"city": "Rome", "party_size": 2}}')
    assert ex.updates.model_dump(exclude_none=True) == {"party_size": 2}


def test_numbers_written_with_commas_are_read():
    ex = parse_extraction('{"message_type": "trip_info", "updates": {"budget_amount": "3,000"}}')
    assert ex.updates.budget_amount == 3000


def test_values_outside_the_lists_are_dropped_one_by_one():
    ex = parse_extraction(json.dumps({
        "message_type": "trip_info",
        "updates": {"party_size": 2},
        "interests_add": ["food", "sightseeing"],
        "unclear": ["start_date", "weather"],
        "conflicts": [{"field": "num_days", "options": ["5", "6"]}, {"field": "num_days"}],
    }))
    assert ex.updates.party_size == 2
    assert ex.interests_add == ["food"]
    assert ex.unclear == ["start_date"]
    assert [c.field for c in ex.conflicts] == ["num_days"]


def test_lists_nested_inside_updates_are_moved_back():
    # seen from qwen3:4b without a schema
    ex = parse_extraction('{"message_type": "trip_info", "updates": '
                          '{"country": "Italy", "interests_add": ["history", "food"]}}')
    assert ex.updates.country == "Italy"
    assert ex.interests_add == ["history", "food"]


def test_side_question_as_a_message_type_becomes_trip_info():
    # seen from qwen3:4b without a schema
    ex = parse_extraction('{"message_type": "side_question", '
                          '"side_question": "Is Rome expensive in summer?"}')
    assert ex.message_type == "trip_info"
    assert ex.side_question == "Is Rome expensive in summer?"


def test_empty_side_question_is_none():
    ex = parse_extraction('{"message_type": "greeting", "side_question": "  "}')
    assert ex.side_question is None


@pytest.mark.parametrize("raw", [
    '{"message_type": "maybe"}',  # nothing usable
    '{"updates": {}}',  # no message type at all
    '[{"message_type": "yes"}]',  # not an object
    "{not json",
])
def test_unusable_answers_still_raise_so_they_are_retried(raw):
    with pytest.raises(ValueError):
        parse_extraction(raw)


async def test_one_bad_value_does_not_cost_a_retry():
    llm = Recorder('{"message_type": "trip_info", "updates": {"party_size": "a few", "budget_amount": 3000}}')
    ex = await extract(llm, "a few of us, 3000 USD", TripSpec(), TODAY)
    assert len(llm.free_order) == 1
    assert ex.updates.budget_amount == 3000 and ex.updates.party_size is None


def test_out_of_range_values_still_get_their_reason_from_merge():
    ex = parse_extraction('{"message_type": "trip_info", "updates": {"num_days": 100}}')
    result = merge(TripSpec(), ex, "100 days", TODAY)
    assert result.spec.num_days is None
    assert result.rejected == {"num_days": "Trips can be from 1 to 60 days."}
