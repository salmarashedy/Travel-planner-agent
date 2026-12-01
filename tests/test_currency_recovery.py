# Part D: a budget whose currency the model left out gets the one currency the
# user actually wrote, and nothing is guessed when that isn't clear.

from datetime import date

import pytest

from agents.grounding import tidy_extraction
from agents.graph import build_graph, run_turn
from agents.merge import merge
from schemas.trip import Extraction, TripSpec
from tests.fakes import FakeLLM, trip

TODAY = date(2026, 11, 21)


def tidy(message, **kwargs):
    updates = {k: kwargs.pop(k) for k in list(kwargs) if k not in ("unclear", "conflicts")}
    return tidy_extraction(Extraction(message_type="trip_info", updates=updates, **kwargs), message)


@pytest.mark.parametrize("message", ["2 adults, 3000 USD", "3000 USD, 2 adults", "3,000 usd for 2 of us"])
def test_currency_code_is_filled_in(message):
    ex = tidy(message, party_size=2, budget_amount=3000)
    assert ex.updates.budget_currency == "USD"
    # and merge keeps it
    assert merge(TripSpec(), ex, message, TODAY).spec.budget_currency == "USD"


@pytest.mark.parametrize(("message", "code"), [
    ("3000 euros", "EUR"),
    ("4000 British pounds in total", "GBP"),
    ("20000 Egyptian pounds", "EGP"),
])
def test_currency_words_are_filled_in(message, code):
    assert tidy(message, budget_amount=3000).updates.budget_currency == code


def test_hotel_budget_alone_also_gets_the_currency():
    ex = tidy("1200 EUR for the hotel", accommodation_budget_amount=1200)
    assert ex.updates.budget_currency == "EUR"


@pytest.mark.parametrize("message", [
    "$3000",
    "3000 dollars",
    "3000 pounds",
    "£3000",
    "3000 USD or about 2800 EUR",
    "3000",
])
def test_nothing_is_guessed_when_the_currency_is_not_clear(message):
    assert tidy(message, budget_amount=3000).updates.budget_currency is None


def test_no_budget_means_no_currency_is_added():
    assert tidy("2 adults, paying in USD", party_size=2).updates.budget_currency is None


def test_the_models_own_currency_is_kept():
    assert tidy("3000 USD or 2800 EUR", budget_amount=3000, budget_currency="EUR").updates.budget_currency == "EUR"


def test_a_currency_conflict_is_left_for_the_user():
    ex = tidy("3000 USD or EUR", budget_amount=3000,
              conflicts=[{"field": "budget_currency", "options": ["USD", "EUR"]}])
    assert ex.updates.budget_currency is None


def test_filled_currency_is_no_longer_unclear():
    ex = tidy("about 3000 dollars, USD", budget_amount=3000, unclear=["budget_currency"])
    assert ex.updates.budget_currency == "USD"
    assert ex.unclear == []


async def test_chat_keeps_the_currency_the_model_left_out():
    llm = FakeLLM({"2 adults, 3000 USD": trip(party_size=2, budget_amount=3000)})
    graph = build_graph(llm, today=lambda: TODAY)
    state = await run_turn(graph, "session_currency", "2 adults, 3000 USD")
    assert state["spec"]["budget_currency"] == "USD"
    assert state["spec"]["budget_amount"] == 3000
    assert state["spec"]["party_size"] == 2
