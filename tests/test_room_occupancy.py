import json
from datetime import date

import pytest
from pydantic import ValidationError

from agents.decide import decide
from agents.extract import parse_extraction
from agents.graph import build_graph, run_turn
from agents.merge import CHILD_AGES_NEEDED, MergeResult, merge
from agents.reply import QUESTIONS, ROOMS_QUESTION, describe_rooms, summary
from schemas.trip import Extraction, RoomOccupancy, TripSpec
from tests.fakes import CHAT, FakeLLM, trip

TODAY = date(2026, 11, 21)

FULL = TripSpec(
    country="United States",
    region="New York",
    start_date=date(2027, 6, 10),
    num_days=4,
    budget_amount=3000,
    budget_currency="USD",
    party_size=6,
)
THREE_DOUBLES = [{"count": 3, "adults": 2, "children_ages": []}]


def found(**updates) -> Extraction:
    return Extraction(message_type="trip_info", updates=updates)


def run_merge(message, extraction, spec=None):
    return merge(spec or TripSpec(), extraction, message, TODAY)


def run_decide(spec, prev=None, rejected=None):
    merged = MergeResult(spec=spec, rejected=rejected or {})
    return decide(merged, prev if prev is not None else spec, Extraction(message_type="trip_info"),
                  False, TODAY)


def rooms(*pairs) -> list[RoomOccupancy]:
    return [RoomOccupancy(adults=a, children_ages=list(c)) for a, c in pairs]


# --- the TripSpec itself -------------------------------------------------------


@pytest.mark.parametrize("size", [1, 2, 21, 150])
def test_any_positive_party_size_is_accepted(size):
    assert TripSpec(party_size=size).party_size == size


@pytest.mark.parametrize("size", [0, -3])
def test_party_size_must_be_positive(size):
    with pytest.raises(ValidationError):
        TripSpec(party_size=size)


@pytest.mark.parametrize(
    "bad",
    [
        [],                                          # rooms given but none listed
        [{"adults": 0}],                             # a room needs an adult
        [{"adults": 2, "children_ages": [-1]}],      # ages can't be negative
        [{"adults": 2, "children_ages": [18]}],      # 18 is an adult
        [{"adults": 2, "children": [5]}],            # LiteAPI's name is not ours
        [{"adults": "two"}],
    ],
)
def test_bad_rooms_are_refused(bad):
    with pytest.raises(ValidationError):
        TripSpec(party_size=2, rooms=bad)


def test_legacy_trip_without_rooms_still_loads():
    # a session saved before rooms existed has no "rooms" key at all
    saved = {
        "country": "Italy", "region": None, "start_date": "2027-06-10", "num_days": 7,
        "budget_amount": 2000.0, "accommodation_budget_amount": None, "budget_currency": "EUR",
        "budget_scope": "total", "party_size": 2, "hotel_stars": 4, "min_review_score": None,
        "interests": [], "from_memory": [],
    }
    spec = TripSpec(**saved)
    assert spec.rooms is None
    assert spec.is_complete()
    assert spec.room_issue() is None
    assert TripSpec(**spec.model_dump(mode="json")) == spec


@pytest.mark.parametrize(
    ("size", "plan"),
    [
        (1, rooms((1, []))),                                 # one adult, one room
        (2, rooms((2, []))),                                 # two adults, one room
        (6, rooms((2, []), (2, []), (2, []))),               # six adults, three rooms
        (4, rooms((2, [5, 9]))),                             # a family
        (25, rooms(*[(2, [])] * 11, (3, []))),               # more than 20 people
    ],
)
def test_rooms_that_hold_the_whole_group_are_fine(size, plan):
    assert TripSpec(party_size=size, rooms=plan).room_issue() is None


def test_rooms_that_do_not_hold_the_group_are_reported():
    spec = TripSpec(party_size=6, rooms=rooms((2, []), (2, [])))
    assert spec.room_issue() == "The rooms you gave hold 4 travellers, but the group is 6 people."


def test_children_count_as_travellers():
    assert TripSpec(party_size=2, rooms=rooms((2, [5]))).room_issue() is not None
    assert TripSpec(party_size=3, rooms=rooms((2, [5]))).room_issue() is None


# --- reading the model's answer ------------------------------------------------


def test_model_rooms_are_read():
    raw = json.dumps({"message_type": "trip_info",
                      "updates": {"party_size": 6, "rooms": THREE_DOUBLES}})
    ex = parse_extraction(raw)
    assert ex.updates.party_size == 6
    assert ex.updates.rooms[0].count == 3 and ex.updates.rooms[0].adults == 2


@pytest.mark.parametrize(
    "bad_rooms",
    [
        [{"count": 2, "adults": 2, "children": 2}],   # a child count is not a list of ages
        [{"adults": 2, "children_ages": ["young"]}],
        [{"count": 0, "adults": 2}],
        "two rooms",
        [],
    ],
)
def test_bad_model_rooms_are_dropped_but_the_rest_is_kept(bad_rooms):
    raw = json.dumps({"message_type": "trip_info",
                      "updates": {"party_size": 4, "rooms": bad_rooms}})
    ex = parse_extraction(raw)
    assert ex.updates.rooms is None
    assert ex.updates.party_size == 4


# --- merge: grounding and keeping what is known ---------------------------------


def test_six_adults_in_three_rooms():
    r = run_merge("6 adults, 3 rooms with 2 adults in each",
                  found(party_size=6, rooms=THREE_DOUBLES))
    assert r.spec.party_size == 6
    assert r.spec.rooms == rooms((2, []), (2, []), (2, []))
    assert r.rejected == {} and r.dropped == []


def test_one_adult_in_one_room():
    r = run_merge("just me, one room", found(party_size=1, rooms=[{"adults": 1}]))
    assert r.spec.rooms == rooms((1, []))


def test_family_room_keeps_the_childrens_ages():
    r = run_merge(
        "one room for me, my wife and our kids aged 5 and 9",
        found(party_size=4, rooms=[{"count": 1, "adults": 2, "children_ages": [5, 9]}]),
    )
    assert r.spec.rooms == rooms((2, [5, 9]))
    assert r.spec.room_issue() is None


def test_more_than_twenty_travellers():
    r = run_merge("25 people: 11 rooms with 2 adults and 1 room with 3 adults",
                  found(party_size=25, rooms=[{"count": 11, "adults": 2}, {"adults": 3}]))
    assert r.spec.party_size == 25
    assert len(r.spec.rooms) == 12
    assert r.spec.room_issue() is None


def test_rooms_need_the_word_room():
    # "two adults" alone says nothing about rooms
    r = run_merge("two adults", found(party_size=2, rooms=[{"adults": 2}]))
    assert r.spec.rooms is None
    assert r.spec.party_size == 2


@pytest.mark.parametrize(
    ("message", "made_up"),
    [
        ("3 rooms please", [{"count": 3, "adults": 2}]),                        # nobody said 2
        ("2 rooms for the family", [{"count": 2, "adults": 2}]),               # family, no ages
        ("one room with my son", [{"adults": 1, "children_ages": [7]}]),       # age made up
        ("2 adults per room", [{"count": 3, "adults": 2}]),                    # 3 rooms made up
    ],
)
def test_made_up_rooms_are_dropped(message, made_up):
    r = run_merge(message, found(rooms=made_up))
    assert r.spec.rooms is None


def test_children_are_never_counted_as_adults():
    r = run_merge("2 rooms for me, my wife and our 2 kids",
                  found(party_size=4, rooms=[{"count": 2, "adults": 2}]))
    assert r.spec.rooms is None
    assert r.rejected == {"rooms": CHILD_AGES_NEEDED}
    assert r.spec.party_size == 4


def test_family_of_adults_is_fine_when_the_user_says_so():
    r = run_merge("2 rooms for the family, 2 adults each",
                  found(rooms=[{"count": 2, "adults": 2}]))
    assert r.spec.rooms == rooms((2, []), (2, []))


def test_child_over_17_is_refused_with_a_reason():
    r = run_merge("one room, 2 adults and a child aged 18",
                  found(rooms=[{"adults": 2, "children_ages": [18]}]))
    assert r.spec.rooms is None
    assert "rooms" in r.rejected


def test_updating_only_the_rooms_keeps_the_trip():
    r = run_merge("3 rooms, 2 adults each", found(rooms=THREE_DOUBLES), FULL)
    assert r.spec.rooms == rooms((2, []), (2, []), (2, []))
    assert r.spec.model_dump(exclude={"rooms"}) == FULL.model_dump(exclude={"rooms"})


def test_updating_another_field_keeps_the_rooms():
    spec = FULL.model_copy(update={"rooms": rooms((2, []), (2, []), (2, []))})
    r = run_merge("make it 5 days", found(num_days=5), spec)
    assert r.spec.num_days == 5
    assert r.spec.rooms == spec.rooms


def test_rooms_can_be_corrected():
    spec = FULL.model_copy(update={"rooms": rooms((2, []), (2, []), (2, []))})
    r = run_merge("actually 2 rooms with 3 adults each",
                  found(rooms=[{"count": 2, "adults": 3}]), spec)
    assert r.spec.rooms == rooms((3, []), (3, []))
    assert r.spec.room_issue() is None


# --- decide: when to ask about rooms --------------------------------------------


def test_rooms_are_not_needed_to_confirm_a_trip():
    # only the hotel search needs them, so other trips work as before
    assert run_decide(FULL).action == "confirm"


def test_mismatched_rooms_are_asked_about():
    spec = FULL.model_copy(update={"rooms": rooms((2, []), (2, []))})
    d = run_decide(spec)
    assert d.action == "ask"
    assert d.fields == ["rooms"]
    assert d.rejected["rooms"] == "The rooms you gave hold 4 travellers, but the group is 6 people."


def test_changing_party_size_rechecks_the_rooms():
    before = FULL.model_copy(update={"rooms": rooms((2, []), (2, []), (2, []))})
    r = merge(before, found(party_size=8), "we are 8 people now", TODAY)
    assert r.spec.party_size == 8
    assert r.spec.rooms == before.rooms  # kept, not silently changed

    d = decide(r, before, found(party_size=8), True, TODAY)
    assert d.action == "ask" and d.fields == ["rooms"]
    assert "hold 6 travellers, but the group is 8 people" in d.rejected["rooms"]


def test_matching_rooms_go_to_the_summary():
    spec = FULL.model_copy(update={"rooms": rooms((2, []), (2, []), (2, []))})
    d = run_decide(spec)
    assert d.action == "confirm"
    assert "3 rooms, 2 adults each" in summary(d.spec)


# --- how rooms are shown -------------------------------------------------------


@pytest.mark.parametrize(
    ("plan", "text"),
    [
        (rooms((1, [])), "1 room, 1 adult"),
        (rooms((2, [])), "1 room, 2 adults"),
        (rooms((2, []), (2, []), (2, [])), "3 rooms, 2 adults each"),
        (rooms((2, [5, 9])), "1 room, 2 adults and children aged 5 and 9"),
        (rooms((2, []), (1, [4])), "2 rooms: 2 adults; 1 adult and a child aged 4"),
    ],
)
def test_rooms_are_described(plan, text):
    assert describe_rooms(plan) == text


def test_rooms_have_a_question():
    assert QUESTIONS["rooms"] == ROOMS_QUESTION


# --- the whole chat -------------------------------------------------------------


async def test_rooms_survive_in_session_memory_and_party_size_changes():
    answers = dict(CHAT)
    answers.update({
        "4 days in New York, 3000 US dollars, from June 10, 6 people": trip(
            region="New York", country="United States", num_days=4, budget_amount=3000,
            budget_currency="USD", start_date="2027-06-10", party_size=6),
        "3 rooms, 2 adults each": trip(rooms=THREE_DOUBLES),
        "actually we are 7 people": trip(party_size=7),
        "make it 3 rooms with 2 adults and 1 room with 1 adult": trip(
            rooms=[{"count": 3, "adults": 2}, {"count": 1, "adults": 1}]),
    })
    graph = build_graph(FakeLLM(answers), today=lambda: TODAY)

    async def say(message):
        return await run_turn(graph, "session_rooms", message)

    s = await say("4 days in New York, 3000 US dollars, from June 10, 6 people")
    assert s["spec"]["rooms"] is None
    assert s["reply"].startswith("Here is what I have:")

    s = await say("3 rooms, 2 adults each")
    assert s["spec"]["rooms"] == [{"adults": 2, "children_ages": []}] * 3
    assert "3 rooms, 2 adults each" in s["reply"]

    s = await say("actually we are 7 people")
    assert s["spec"]["party_size"] == 7
    assert len(s["spec"]["rooms"]) == 3
    assert s["action"] == "ask"
    assert "hold 6 travellers, but the group is 7 people" in s["reply"]
    assert ROOMS_QUESTION in s["reply"]

    s = await say("yes")
    assert s["confirmed"] is False  # can't confirm rooms that don't fit

    s = await say("make it 3 rooms with 2 adults and 1 room with 1 adult")
    assert len(s["spec"]["rooms"]) == 4
    assert s["spec"]["region"] == "New York" and s["spec"]["num_days"] == 4
    assert s["reply"].startswith("Updated: rooms 3 rooms, 2 adults each -> 4 rooms:")

    s = await say("yes")
    assert s["confirmed"] is True
