import httpx
import pytest

import services.famous_sights as sights_api
from schemas.plan import ActivityPreferencesPlaceholder
from services.famous_sights import FamousSights, FamousSightsError
from services.place_recommendations import GeoapifyPlanService
from tests.test_review_fixes import Geo


def row(number, name, latitude=50.0, longitude=60.0):
    return {
        "place": {"value": f"http://www.wikidata.org/entity/Q{number}"},
        "name": {"value": name},
        "links": {"value": "100"},
        "location": {"value": f"Point({longitude} {latitude})"},
    }


class Wikidata:
    def __init__(self, *rows, status=200, failures=0):
        self.rows, self.status, self.failures, self.requests = rows, status, failures, []

    def __call__(self, request):
        self.requests.append(request)
        if self.failures:
            self.failures -= 1
            return httpx.Response(502)
        return httpx.Response(self.status, json={"results": {"bindings": list(self.rows)}})

    def sights(self):
        client = httpx.AsyncClient(transport=httpx.MockTransport(self))
        return FamousSights("test-agent", client=client)


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(sights_api, "RETRY_DELAY", 0)


async def plan(wikidata, geo=None, **options):
    service = GeoapifyPlanService(
        "key",
        client=httpx.AsyncClient(transport=httpx.MockTransport(geo or Geo())),
        famous_sights=wikidata.sights(),
    )
    request = {"city": "X", "country": "Y", "num_days": 2, "latitude": 1.0, "longitude": 2.0}
    return await service.build_plan(**{**request, **options})


def names(day):
    return [slot.place.name for slot in day.slots if slot.place.famous]


async def test_each_day_starts_with_a_famous_sight():
    result = await plan(Wikidata(row(1, "Colosseum"), row(2, "Pantheon"), row(3, "Forum")))
    assert [names(day) for day in result.days] == [["Colosseum"], ["Pantheon"]]
    assert [s.time_of_day for s in result.days[0].slots if s.place.famous] == ["morning"]
    assert all(len(day.slots) == 4 for day in result.days)
    assert result.status == "ready"


async def test_a_relaxed_day_still_has_its_sight():
    relaxed = ActivityPreferencesPlaceholder(pace="relaxed")
    result = await plan(Wikidata(row(1, "Colosseum")), activity_preferences=relaxed)
    assert names(result.days[0]) == ["Colosseum"]


async def test_other_activities_fill_in_when_sights_run_out():
    result = await plan(Wikidata(row(1, "Colosseum")))
    assert names(result.days[1]) == []
    assert len(result.days[1].slots) == 4


@pytest.mark.parametrize("word", ["famous sights", "Landmarks", "history"])
async def test_sights_can_be_excluded(word):
    wikidata = Wikidata(row(1, "Colosseum"))
    excluded = ActivityPreferencesPlaceholder(excluded_categories=[word])
    result = await plan(wikidata, activity_preferences=excluded)
    assert names(result.days[0]) == [] and wikidata.requests == []
    assert result.warnings == []


async def test_sights_can_be_turned_off():
    wikidata = Wikidata(row(1, "Colosseum"))
    await plan(wikidata, famous_sights=False)
    assert wikidata.requests == []


async def test_the_same_place_is_not_visited_twice():
    # Geo puts all its places at 1, 2
    result = await plan(Wikidata(row(1, "Colosseum", 1.0005, 2.0)), interests=["history"])
    outings = [s.place.name for day in result.days for s in day.slots if s.type == "attraction"]
    assert outings == ["Colosseum"]


async def test_the_plan_goes_on_without_wikidata():
    result = await plan(Wikidata(status=429))
    assert len(result.days[0].slots) == 4
    assert "couldn't be loaded" in result.warnings[0]


async def test_wikidata_is_retried_cached_and_told_who_asks():
    wikidata = Wikidata(row(1, "A"), row(1, "A"), {"place": {}}, failures=1)
    sights = wikidata.sights()
    assert [s.name for s in await sights.near(41.9001, 12.5)] == ["A"]
    await sights.near(41.9002, 12.5)  # the same area
    assert len(wikidata.requests) == 2
    assert wikidata.requests[0].headers["user-agent"] == "test-agent"
    assert "Point(12.5 41.9)" in wikidata.requests[0].url.params["query"]


async def test_an_unreadable_answer_is_an_error():
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")))
    with pytest.raises(FamousSightsError):
        await FamousSights(client=client).near(1, 2)
