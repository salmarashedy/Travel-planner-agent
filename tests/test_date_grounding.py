# Part B: a date only counts as said if its day is written in the message.

from datetime import date

import pytest

from agents.merge import merge
from schemas.trip import Extraction, TripSpec

TODAY = date(2026, 11, 21)


def run(message, **updates):
    return merge(TripSpec(), Extraction(message_type="trip_info", updates=updates), message, TODAY)


def test_a_month_alone_does_not_give_a_start_date():
    # qwen3:4b turned "in August" into the 1st
    r = run("10 days in Greece for 2 people in August", start_date="2027-08-01", num_days=10)
    assert r.spec.start_date is None
    assert r.spec.num_days == 10
    assert r.rejected == {} and r.conflicts == []


def test_made_up_end_date_in_a_mentioned_month_is_dropped():
    # qwen3:4b added 21 December to the planner form's sentence, making 7 days, not 6
    message = ("The trip starts on December 15, 2026. The trip is 6 days. There are 2 travelers.")
    r = run(message, start_date="2026-12-15", end_date="2026-12-21", num_days=6, party_size=2)
    assert r.spec.start_date == date(2026, 12, 15)
    assert r.spec.num_days == 6
    assert r.conflicts == []


@pytest.mark.parametrize("message", [
    "Start date: December 15, 2026",
    "from Dec 15",
    "on the 15th of December",
    "December 15th",
    "15/12/2026",
    "2026-12-15",
])
def test_written_dates_are_kept(message):
    assert run(message, start_date="2026-12-15").spec.start_date == date(2026, 12, 15)


def test_short_answer_with_only_the_day_is_kept():
    # answering "What day would you like to start?"
    assert run("the 10th", start_date="2026-12-10").spec.start_date == date(2026, 12, 10)


@pytest.mark.parametrize("message", ["tomorrow", "next weekend", "over Christmas"])
def test_relative_dates_are_still_accepted(message):
    assert run(message, start_date="2026-12-24").spec.start_date == date(2026, 12, 24)


def test_the_day_must_be_in_a_month_the_message_names():
    r = run("from May 1 to May 14", start_date="2027-05-01", end_date="2027-06-14")
    assert r.spec.start_date == date(2027, 5, 1)
    assert r.spec.num_days is None and r.conflicts == []


@pytest.mark.parametrize(("message", "made_up"), [
    ("December 2026", "2026-12-20"),  # "20" inside the year
    ("1500 euros in June", "2027-06-15"),  # "15" inside the amount
    ("June, 3000 USD", "2027-06-30"),  # "30" inside the amount
])
def test_digits_inside_other_numbers_do_not_count_as_a_day(message, made_up):
    assert run(message, start_date=made_up).spec.start_date is None


def test_end_date_and_length_that_disagree_are_still_a_question():
    # the user's message from the bug report: 15-20 December is 6 days, not 5
    message = ("Start date: December 15, 2026. End date: December 20, 2026. Duration: 5 days.")
    r = run(message, start_date="2026-12-15", end_date="2026-12-20", num_days=5)
    assert r.spec.start_date == date(2026, 12, 15)
    assert r.spec.num_days is None
    assert r.conflicts == ["The dates you gave cover 6 days, but you said 5."]
