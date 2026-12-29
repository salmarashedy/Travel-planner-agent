from datetime import date

import httpx
import pytest

import services.famous_sights as sights_api
from schemas.plan import ActivityPreferencesPlaceholder
from services.famous_sights import CATEGORIES
from services.place_recommendations import GeoapifyPlanService
from tests.test_review_fixes import Geo

LANGUAGES = ["ar", "de", "es", "fr", "hi", "it", "ja", "ko", "nl", "pl", "pt", "ru", "sv", "tr"]


def sight(name, fame, latitude=1.0, place_id=None, hours=None, **tags):
    translations = {f"name:{language}": name for language in LANGUAGES[:fame]}
    return {"properties": {
        "place_id": place_id or name, "name": name, "lat": latitude, "lon": 2.05,
        "opening_hours": hours, "datasource": {"raw": {**translations, **tags}},
    }}


ROME = [
    sight("Small church", 1, 1.01),
    sight("Castle", 9, 1.02),
    sight("Colosseum", 14, 1.03),
    sight("Basilica", 13, 1.04),
    sight("Chapel", 12, 1.041),
    sight("Square", 8, 1.042),
]


async def plan(geo, **options):
    client = httpx.AsyncClient(transport=httpx.MockTransport(geo))
    request = {"city": "X", "country": "Y", "num_days": 3, "latitude": 1.0, "longitude": 2.0}
    return await GeoapifyPlanService("key", client=client).build_plan(**{**request, **options})


def names(result):
    return [[s.place.name for s in day.slots if s.place.famous] for day in result.days]


async def test_days_start_with_the_most_famous_sights_and_neighbours_share_a_day():
    result = await plan(Geo(sights=ROME))
    assert names(result) == [["Colosseum"], ["Basilica", "Chapel"], ["Castle"]]
    assert result.days[0].slots[0].time_of_day == "morning"
    assert all(len(day.slots) == 4 for day in result.days)
    assert result.warnings == [] and "famous sights" in result.places_scope


async def test_a_visited_area_is_used_again_only_when_nothing_else_is_left():
    result = await plan(Geo(sights=ROME), num_days=5)
    assert names(result) == [["Colosseum"], ["Basilica", "Chapel"], ["Castle"], ["Square"], []]
    assert len(result.days[4].slots) == 4


async def test_a_relaxed_day_still_has_its_sight():
    relaxed = ActivityPreferencesPlaceholder(pace="relaxed")
    assert names(await plan(Geo(sights=ROME), activity_preferences=relaxed))[0] == ["Colosseum"]


async def test_a_closed_sight_waits_for_a_day_when_it_is_open():
    sights = [sight("Museum", 9, 1.1, hours="Tu-Su 09:00-18:00"), sight("Tower", 8, 1.3)]
    result = await plan(Geo(sights=sights), num_days=2, start_date=date(2027, 6, 7))  # a Monday
    assert names(result) == [["Tower"], ["Museum"]]


@pytest.mark.parametrize("tags", [
    {"waterway": "river"},
    {"natural": "water"},
    {"boundary": "administrative"},
    {"place": "neighbourhood"},
    {"highway": "primary"},
    {"tourism": "hotel"},
    {"railway": "station"},
    {"historic": "railway_station", "building": "train_station"},
])
async def test_rivers_districts_and_streets_are_not_sights(tags):
    assert names(await plan(Geo(sights=[sight("Nile", 14, **tags)])))[0] == []


async def test_the_same_sight_is_listed_once_and_in_english():
    tags = {"wikidata": "Q1", "name:en": "Egyptian Museum"}
    sights = [sight("المتحف", 9, place_id="a", **tags), sight("المتحف ٢", 8, place_id="b", **tags)]
    assert names(await plan(Geo(sights=sights))) == [["Egyptian Museum"], [], []]


async def test_a_famous_sight_does_not_come_back_as_an_activity():
    # Geo puts its places at 1, 2
    famous = sight("Colosseum", 9, 1.0)
    famous["properties"]["lon"] = 2.0
    result = await plan(Geo(sights=[famous]), interests=["history"])
    outings = [s.place.name for day in result.days for s in day.slots if s.type == "attraction"]
    assert outings == ["Colosseum"]


@pytest.mark.parametrize("options", [
    {"famous_sights": False},
    *({"activity_preferences": ActivityPreferencesPlaceholder(excluded_categories=[word])}
      for word in ("famous sights", "Landmarks", "history")),
])
async def test_sights_can_be_left_out(options):
    result = await plan(Geo(sights=ROME), **options)
    assert names(result) == [[], [], []] and result.warnings == []


async def test_the_plan_goes_on_when_the_search_for_sights_fails():
    geo = Geo()

    def broken(request):
        if request.url.params.get("categories") in CATEGORIES:
            raise httpx.ReadTimeout("slow")
        return geo(request)

    result = await plan(broken)
    assert len(result.days[0].slots) == 4
    assert "couldn't be loaded" in result.warnings[0]


async def test_hotels_in_one_area_share_a_search():
    searches = []
    geo = Geo(sights=ROME)

    def count(request):
        searches.append(request.url.params.get("categories"))
        return geo(request)

    service = GeoapifyPlanService(
        "key", client=httpx.AsyncClient(transport=httpx.MockTransport(count)))
    for latitude in (1.001, 1.002):
        await service.build_plan(
            city="X", country="Y", num_days=1, latitude=latitude, longitude=2.0)
    assert [searches.count(kind) for kind in CATEGORIES] == [1, 1, 1]


async def test_parts_of_one_large_site_share_a_day():
    sights = [
        sight("Giza Pyramids", 14, 1.0),
        sight("Great Pyramid of Giza", 13, 1.012),  # 1.3 km
        sight("Grand Museum", 12, 1.024),
    ]
    assert names(await plan(Geo(sights=sights), num_days=2)) == [
        ["Giza Pyramids", "Great Pyramid of Giza"], ["Grand Museum"]]


async def test_an_island_only_loses_its_own_driving_times():
    geo = Geo(sights=[sight("Statue &amp; Museum", 9, 1.0)])

    def no_road(request):
        if "1.0,2.05" in request.url.params.get("waypoints", ""):
            return httpx.Response(400)
        return geo(request)

    slots = (await plan(no_road)).days[0].slots
    assert slots[0].place.name == "Statue & Museum"
    legs = [slot.travel_from_previous.drive_distance_meters for slot in slots]
    assert legs == [None, None, 1000, 1000]


async def test_a_far_sight_needs_more_fame():
    sights = [sight("Far", 13, 1.12), sight("Near", 10, 1.01)]
    assert names(await plan(Geo(sights=sights), num_days=1)) == [["Near"]]


async def test_an_empty_answer_after_the_cut_off_is_searched_again_closer_and_not_kept(monkeypatch):
    monkeypatch.setattr(sights_api, "CUT_OFF_SECONDS", 0)
    geo, radii = Geo(sights=ROME), []
    slow = {"tourism.attraction"}

    def stopped(request):
        params = request.url.params
        if params.get("categories") in slow and "bias" not in params:
            radii.append(params["filter"].rsplit(",", 1)[-1])
            if radii[-1] == "15000" or len(radii) > 2:
                return httpx.Response(200, json={"features": []})
        return geo(request)

    assert names(await plan(stopped))[0] == ["Colosseum"]
    assert radii == ["15000", "8000"]

    # now every search is stopped, twice
    slow.update(CATEGORIES)
    result = await plan(stopped)
    assert names(result) == [[], [], []] and "couldn't be loaded" in result.warnings[0]


async def test_chosen_interests_keep_more_afternoons():
    sights = [sight("Great Pyramid", 14, 1.03), sight("Museum", 13, 1.01), sight("Sphinx", 9, 1.032)]
    by_default = await plan(Geo(sights=sights), num_days=2)
    assert sorted(names(by_default)) == [["Great Pyramid", "Sphinx"], ["Museum"]]
    with_wishes = await plan(Geo(sights=sights), num_days=2, interests=["nature"])
    assert sorted(names(with_wishes)) == [["Great Pyramid"], ["Museum"]]
