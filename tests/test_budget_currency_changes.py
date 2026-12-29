from datetime import date

import pytest

from agents.merge import merge
from schemas.trip import Extraction, TripSpec


@pytest.mark.parametrize(
    "message, updates, expected",
    [
        ("EUR", {"budget_currency": "EUR"}, (None, None)),
        ("2000 EUR total", {"budget_currency": "EUR", "budget_amount": 2000},
         (2000, None)),
        ("800 EUR for hotels",
         {"budget_currency": "EUR", "accommodation_budget_amount": 800},
         (None, 800)),
        ("2000 EUR total including 800 EUR for hotels",
         {"budget_currency": "EUR", "budget_amount": 2000,
          "accommodation_budget_amount": 800}, (2000, 800)),
        ("USD", {"budget_currency": "USD"}, (3000, 1500)),
    ],
)
def test_shared_budget_currency(message, updates, expected):
    before = TripSpec(budget_currency="USD", budget_amount=3000,
                      accommodation_budget_amount=1500, guest_nationality="EG")
    extraction = Extraction(message_type="trip_info", updates=updates)
    after = merge(before, extraction, message, date(2027, 1, 1)).spec
    assert after.budget_currency == updates["budget_currency"]
    assert (after.budget_amount, after.accommodation_budget_amount) == expected
    assert after.guest_nationality == "EG"
    assert before.budget_currency == "USD"
    assert before.accommodation_budget_amount == 1500
def test_currency_change_when_llm_misses_update():
    from agents.grounding import tidy_extraction

    before = TripSpec(
        country="Japan",
        region="Tokyo",
        guest_nationality="EG",
        start_date="2027-03-10",
        num_days=5,
        budget_amount=150000,
        accommodation_budget_amount=40000,
        budget_currency="EGP",
        party_size=2,
        hotel_stars=4,
        min_review_score=8,
        rooms=[{"adults": 2, "children_ages": []}]
    )

    message = "Actually, change my budget currency to USD."

    extraction = Extraction(
        message_type="trip_info",
        updates={}
    )

    extraction = tidy_extraction(
        extraction,
        message
    )

    result = merge(
        before,
        extraction,
        message,
        date(2026, 12, 22)
    )

    after = result.spec

    assert after.budget_currency == "USD"
    assert after.budget_amount is None
    assert after.accommodation_budget_amount is None

    assert after.country == "Japan"
    assert after.region == "Tokyo"
    assert after.guest_nationality == "EG"
    assert after.party_size == 2
    assert after.hotel_stars == 4
    assert after.min_review_score == 8
    assert after.rooms == before.rooms
    assert after.start_date == before.start_date
    assert after.num_days == 5