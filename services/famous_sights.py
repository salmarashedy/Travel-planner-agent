from __future__ import annotations

import asyncio
import logging
import random
import re

import httpx

from core.cache import TTLCache
from schemas.plan import PlanPlace

logger = logging.getLogger(__name__)

SPARQL_URL = "https://query.wikidata.org/sparql"
# Wikimedia refuses anonymous clients
DEFAULT_USER_AGENT = "travel-planner-backend/0.1"

RADIUS_KM = 10
MAX_SIGHTS = 60  # one a day on the longest trip
# how many Wikipedia languages have an article; there is no better free measure of fame
MIN_WIKIPEDIAS = 15
CACHE_SECONDS = 7 * 24 * 3600
MAX_ATTEMPTS = 2
RETRY_DELAY = 1.0  # seconds

# Wikidata classes that count as something to visit
SIGHT_CLASSES = {
    "Q570116": "tourist attraction",
    "Q4989906": "monument",
    "Q839954": "archaeological site",
    "Q33506": "museum",
    "Q23413": "castle",
    "Q16560": "palace",
    "Q1370598": "place of worship",
    "Q12518": "tower",
    "Q483453": "fountain",
    "Q174782": "square",
    "Q22698": "park",
}

QUERY = """
SELECT ?place ?name ?links ?location WHERE {{
  SERVICE wikibase:around {{
    ?place wdt:P625 ?location .
    bd:serviceParam wikibase:center "Point({longitude} {latitude})"^^geo:wktLiteral ;
                    wikibase:radius "{radius}" .
  }}
  ?place wikibase:sitelinks ?links .
  FILTER(?links >= {min_links})
  FILTER EXISTS {{ VALUES ?kind {{ {classes} }} ?place wdt:P31/wdt:P279* ?kind . }}
  ?place rdfs:label ?name . FILTER(LANG(?name) = "en")
}}
ORDER BY DESC(?links)
LIMIT {limit}
"""
POINT = re.compile(r"Point\((-?[\d.]+(?:[eE]-?\d+)?) (-?[\d.]+(?:[eE]-?\d+)?)\)")


class FamousSightsError(RuntimeError):
    """Wikidata didn't answer; the plan goes on without famous sights."""


def _read_sight(row: dict) -> PlanPlace | None:
    try:
        point = POINT.fullmatch(row["location"]["value"])
        return PlanPlace(
            id=f"wikidata_{row['place']['value'].rsplit('/', 1)[-1]}",
            name=row["name"]["value"],
            type="attraction",
            address="",
            latitude=float(point[2]),
            longitude=float(point[1]),
            famous=True,
        )
    except (KeyError, TypeError, ValueError):
        return None


class FamousSights:
    """The best-known sights around a point, most famous first, from Wikidata."""

    def __init__(
        self,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout: float = 25.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._headers = {"User-Agent": user_agent, "Accept": "application/sparql-results+json"}
        self._timeout = timeout
        self._client = client
        self._cache = TTLCache(ttl=CACHE_SECONDS, max_size=500)

    async def _get(self, params: dict[str, str]) -> httpx.Response:
        options = {"params": params, "headers": self._headers, "timeout": self._timeout}
        if self._client is not None:
            return await self._client.get(SPARQL_URL, **options)
        async with httpx.AsyncClient() as client:
            return await client.get(SPARQL_URL, **options)

    async def near(self, latitude: float, longitude: float) -> list[PlanPlace]:
        # about 1 km is close enough, and lets hotels in one area share the answer
        latitude, longitude = round(latitude, 2), round(longitude, 2)
        cached = self._cache.get((latitude, longitude))
        if cached is not None:
            return cached

        query = QUERY.format(
            latitude=latitude,
            longitude=longitude,
            radius=RADIUS_KM,
            min_links=MIN_WIKIPEDIAS,
            classes=" ".join(f"wd:{name}" for name in SIGHT_CLASSES),
            limit=MAX_SIGHTS * 2,  # a place with two locations comes back twice
        )
        rows = await self._run(query)
        sights: dict[str, PlanPlace] = {}
        for row in rows:
            sight = _read_sight(row)
            if sight is not None:
                sights.setdefault(sight.id, sight)
        found = list(sights.values())[:MAX_SIGHTS]
        self._cache.set((latitude, longitude), found)
        return found

    async def _run(self, query: str) -> list[dict]:
        for attempt in range(MAX_ATTEMPTS):
            try:
                response = await self._get({"query": query, "format": "json"})
                response.raise_for_status()
                rows = response.json()["results"]["bindings"]
                if not isinstance(rows, list):
                    raise ValueError("unexpected answer")
                return rows
            except httpx.TimeoutException as exc:
                raise FamousSightsError("Wikidata took too long to answer.") from exc
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status < 500 or attempt == MAX_ATTEMPTS - 1:
                    raise FamousSightsError(f"Wikidata returned HTTP {status}.") from exc
            except httpx.HTTPError as exc:
                if attempt == MAX_ATTEMPTS - 1:
                    raise FamousSightsError(
                        f"Could not reach Wikidata ({type(exc).__name__})."
                    ) from exc
            except (ValueError, KeyError, TypeError) as exc:
                raise FamousSightsError("Wikidata sent an unreadable answer.") from exc
            await asyncio.sleep(RETRY_DELAY * random.uniform(0.5, 1.5))
        raise AssertionError("unreachable")
