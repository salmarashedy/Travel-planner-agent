# Real-model checks that the order of details in a message doesn't matter.
# Skipped unless you run: python -m pytest -m llm

from datetime import date

import httpx
import pytest

from agents.extract import extract
from agents.grounding import tidy_extraction
from agents.merge import merge
from core.config import get_settings
from schemas.trip import TripSpec
from services.llm_client import OllamaClient

pytestmark = pytest.mark.llm

TODAY = date(2026, 11, 21)

NEW_YORK = {
    "country": "United States", "region": "New York City", "start_date": "2026-12-15",
    "num_days": 6, "party_size": 2, "budget_amount": 3000.0,
    "accommodation_budget_amount": 1200.0, "budget_currency": "USD",
}
TOKYO = {
    "region": "Tokyo", "party_size": 4, "num_days": 10, "budget_amount": 5000.0,
    "budget_currency": "EUR", "start_date": "2027-03-03",
}

# each group says the same thing in different orders, so it must give the same form
SAME_FACTS = {
    "travellers and budget": (
        {"party_size": 2, "budget_amount": 3000.0, "budget_currency": "USD"},
        ["2 adults, 3000 USD", "3000 USD, 2 adults"],
    ),
    "labelled list": (
        {"region": "New York City", "party_size": 2, "budget_amount": 3000.0, "budget_currency": "USD"},
        [
            "Travelers: 2 adults. Total budget: 3,000 USD. Destination: New York City.",
            "Destination: New York City. Total budget: 3,000 USD. Travelers: 2 adults.",
        ],
    ),
    "short trip note": (
        TOKYO,
        [
            "Tokyo, 4 of us, 10 days, 5000 EUR total, starting March 3",
            "5000 EUR total, starting March 3, 10 days, Tokyo, 4 of us",
        ],
    ),
    "full new york request": (
        NEW_YORK,
        [
            "I want to visit New York City, United States. Start date: December 15, 2026. "
            "End date: December 20, 2026. Duration: 6 days. Travelers: 2 adults. "
            "Total trip budget: 3,000 USD. Accommodation budget: 1,200 USD.",
            "Total trip budget: 3,000 USD. Accommodation budget: 1,200 USD. Travelers: 2 adults. "
            "Duration: 6 days. Start date: December 15, 2026. End date: December 20, 2026. "
            "I want to visit New York City, United States.",
        ],
    ),
    "frontend details form": (
        {k: v for k, v in NEW_YORK.items() if k != "region"},
        [
            # the sentence the planner's "Refine your trip details" form sends
            "The destination country is United States. The trip starts on December 15, 2026. "
            "The trip is 6 days. There are 2 travelers. My trip budget is 3000 USD in total. "
            "My accommodation budget is 1200 USD for the full stay.",
        ],
    ),
}


@pytest.fixture(scope="module", autouse=True)
def needs_ollama():
    settings = get_settings()
    try:
        tags = httpx.get(f"{settings.ollama_base_url}/api/tags", timeout=3).json()
    except httpx.HTTPError:
        pytest.skip("Ollama is not running")
    if settings.ollama_model not in {m["name"] for m in tags.get("models", [])}:
        pytest.skip(f"{settings.ollama_model} is not pulled")


async def form_after(message: str):
    found = await extract(OllamaClient(get_settings()), message, TripSpec(), TODAY)
    assert found is not None, f"no usable answer for {message!r}"
    return merge(TripSpec(), tidy_extraction(found, message), message, TODAY)


def picked(result, names) -> dict:
    form = result.spec.model_dump(mode="json")
    return {name: form[name] for name in names}


@pytest.mark.parametrize("group", list(SAME_FACTS))
async def test_order_of_details_does_not_matter(group):
    want, messages = SAME_FACTS[group]
    for message in messages:
        result = await form_after(message)
        assert picked(result, want) == want, message


async def test_missing_details_stay_missing():
    result = await form_after("New York, 2 adults")
    form = result.spec.model_dump(mode="json")
    assert form["region"] == "New York" and form["party_size"] == 2
    for name in ("start_date", "num_days", "budget_amount", "budget_currency"):
        assert form[name] is None, name


async def test_dates_and_length_that_disagree_become_a_question():
    result = await form_after("I want to go to Paris for 5 days, December 15 to December 20")
    assert result.spec.start_date == date(2026, 12, 15)
    assert result.spec.num_days is None
    assert result.conflicts == ["The dates you gave cover 6 days, but you said 5."]


async def test_a_month_alone_does_not_become_a_start_date():
    result = await form_after("10 days in Greece for 2 people in August")
    assert result.spec.start_date is None
    assert result.spec.num_days == 10


@pytest.mark.xfail(reason="known gap: the model leaves the budget out when the user is unsure")
async def test_two_budgets_become_a_question():
    result = await form_after("1500 or 2000 euros, I'm not sure yet")
    assert result.spec.budget_amount is None
    assert any("budget amount" in c for c in result.conflicts)
