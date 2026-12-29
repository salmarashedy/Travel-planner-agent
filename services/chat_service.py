import asyncio
import logging
import json
from datetime import timedelta
from decimal import Decimal
from functools import lru_cache
from time import monotonic
from weakref import WeakValueDictionary

from agents.graph import ACCOMMODATION, build_graph, note_shown_reply, run_turn
from agents.reply import QUESTIONS, ROOMS_QUESTION, describe_rooms
from core.cache import TTLCache
from core.config import Settings
from schemas.chat import ChatRequest, ChatResponse
from schemas.country import get_country_code
from schemas.trip import TripSpec, ALLOWED_CURRENCIES
from services import hotel_recommendations
from services.hotel_recommendations import (
    HOTELS_SEARCHED,
    CitySelectionError,
    HotelSearchError,
    HotelSearchOutcome,
    find_hotels,
    room_occupancies,
)
from services.llm_client import OllamaClient
from services.session_store import SessionStore

logger = logging.getLogger(__name__)

# a "thanks" after confirming shows the same offers instead of searching again
SEARCH_CACHE_SECONDS = 10 * 60

# LiteAPI sometimes says "no availability" by mistake, so ask once more
EMPTY_SEARCH_DELAY = 1.0  # seconds

ERROR_REPLY = "Sorry, something went wrong on my side. Please try again."

ROOMS_NEEDED_REPLY = (
    f"Trip confirmed. Before I search for hotels: {ROOMS_QUESTION}"
)

SEARCH_FAILED_REPLIES = {
    "timeout": (
        "Trip confirmed, but the hotel provider timed out. "
        "Please try again in a moment."
    ),
    "rejected": (
        "Trip confirmed, but the hotel provider couldn't process this search. "
        "Please check your destination, dates, currency and room setup."
    ),
    "provider": (
        "Trip confirmed, but I couldn't complete the hotel search."
    ),
}


@lru_cache(maxsize=2)
def _supported_hotel_currencies(day: int) -> frozenset[str]:
    """Retrieve and cache currencies supported by LiteAPI."""

    response = hotel_recommendations.call_liteapi(
        "/data/currencies"
    )

    if not isinstance(response, dict) or response.get("error"):
        raise HotelSearchError(
            "provider",
            "Could not retrieve supported currencies."
        )

    rows = response.get("data")

    if not isinstance(rows, list) or not rows:
        raise HotelSearchError(
            "provider",
            "The currency directory is unavailable."
        )

    currencies = set()

    for item in rows:
        if not isinstance(item, dict):
            raise HotelSearchError(
                "provider",
                "Invalid currency directory."
            )

        code = item.get("code")

        if not isinstance(code, str):
            raise HotelSearchError(
                "provider",
                "Invalid currency code."
            )

        code = code.strip().upper()

        if (
            len(code) != 3
            or not code.isascii()
            or not code.isalpha()
        ):
            raise HotelSearchError(
                "provider",
                "Invalid currency code."
            )

        currencies.add(code)

    supported = currencies.intersection(ALLOWED_CURRENCIES)

    if not supported:
        raise HotelSearchError(
            "provider",
            "No compatible hotel currencies were found."
        )

    return frozenset(supported)


def get_supported_hotel_currencies() -> frozenset[str]:
    return _supported_hotel_currencies(
        int(monotonic() // 86400)
    )


def unsupported_currency_reply(
    currency: str,
    city: str,
    supported: frozenset[str],
) -> str:
    """Ask the traveller for a supported currency."""

    preferred = ["USD", "EUR", "GBP", "EGP", "AED", "JPY"]

    examples = [
        code for code in preferred
        if code in supported
    ][:3]

    if not examples:
        examples = sorted(supported)[:3]

    suggestions = ", ".join(examples)

    return (
        f"I can help you find hotels in {city}, but hotel prices "
        f"are currently unavailable in {currency}. "
        f"Please provide your total trip budget and accommodation "
        f"budget in a supported currency, such as {suggestions}. "
        "I won't automatically convert your budget."
    )


def search_reply(outcome: HotelSearchOutcome, spec: TripSpec) -> str:
    rooms = describe_rooms(spec.rooms)

    left_out = (
        f" {outcome.unverified} other hotel(s) were left out because I couldn't verify "
        "a complete price for all your rooms."
        if outcome.unverified
        else ""
    )

    if outcome.missing_details:
        left_out += (
            f" {outcome.missing_details} more hotel(s) fit your budget, "
            "but I couldn't load their details."
        )

    if outcome.hotels:
        return (
            f"Trip confirmed. I found {len(outcome.hotels)} matching hotel offer(s). "
            f"Each price is the full-stay total for {rooms}, including any charges "
            f"paid at the hotel.{left_out}"
        )

    if outcome.verified:
        return (
            f"Trip confirmed. I found no hotel offers "
            f"that fit your filters.{left_out}"
        )

    if outcome.unverified:
        return (
            "Trip confirmed. Some hotels returned offers for your rooms, "
            "but I couldn't verify a complete price for them "
            "(every room covered, a known currency and all charges "
            "paid at the hotel), so I haven't listed them."
        )

    return (
        f"Trip confirmed. I found no hotels with availability "
        f"for {rooms} on these dates."
    )


class ChatService:
    def __init__(self, graph, store: SessionStore | None = None) -> None:
        self.graph = graph
        self.store = store

        # one lock per session; a lock goes away once nobody holds it
        self._locks: WeakValueDictionary[str, asyncio.Lock] = (
            WeakValueDictionary()
        )

        self._searches = TTLCache(ttl=SEARCH_CACHE_SECONDS, max_size=200)

    async def handle(
        self,
        request: ChatRequest,
        owner: str | None = None
    ) -> ChatResponse:
        """Answer one message. The same session ID from another owner is another chat."""

        thread_id = (
            f"{owner}:{request.session_id}"
            if owner
            else request.session_id
        )

        lock = self._locks.setdefault(thread_id, asyncio.Lock())

        async with lock:
            response = await self._answer(request, thread_id)

            if response.status != "error":
                await self._remember(thread_id, response)

            return response

    async def _remember(self, thread_id: str, response: ChatResponse) -> None:
        spec = response.trip_spec

        try:
            state = await self.graph.aget_state(
                {"configurable": {"thread_id": thread_id}}
            )

            # the graph already knows its own replies
            if state.values.get("reply") != response.reply:
                asked_budget = (
                    spec is not None
                    and spec.accommodation_budget_amount is None
                )

                await note_shown_reply(
                    self.graph,
                    thread_id,
                    response.reply,
                    pending=ACCOMMODATION if asked_budget else None
                )

            if self.store is not None:
                await self.store.touch(thread_id)

        except Exception:
            # the traveller still gets the answer that is ready
            logger.exception("could not save the last reply")

    async def _search(self, search_request: dict, **filters) -> HotelSearchOutcome:
        key = json.dumps([search_request, filters], sort_keys=True, default=str)
        outcome = self._searches.get(key)

        if outcome is None:
            outcome = await asyncio.to_thread(
                find_hotels,
                search_request,
                **filters
            )

            if outcome.no_availability:
                logger.info("no availability; searching once more")
                await asyncio.sleep(EMPTY_SEARCH_DELAY)
                outcome = await asyncio.to_thread(
                    find_hotels,
                    search_request,
                    **filters
                )

            # an empty or incomplete answer may be better next time
            if not outcome.no_availability and not outcome.missing_details:
                self._searches.set(key, outcome)

        return outcome

    def forget_offer(self, offer_id: str) -> None:
        """The offer is gone, so the next "yes" has to search again."""
        self._searches.discard_if(
            lambda outcome: any(h.get("offer_id") == offer_id for h in outcome.hotels)
        )

    async def _answer(
        self,
        request: ChatRequest,
        thread_id: str
    ) -> ChatResponse:
        try:
            state = await run_turn(
                self.graph,
                thread_id,
                request.message,
                user_id=request.user_id
            )

        except Exception:
            logger.exception(
                "chat turn failed for session %s",
                request.session_id
            )

            return ChatResponse(
                reply=ERROR_REPLY,
                trip_spec=None,
                status="error"
            )

        spec = TripSpec(**state["spec"])
        confirmed = bool(state.get("confirmed"))
        reply = state["reply"]
        hotels = []

        if confirmed:
            if spec.accommodation_budget_amount is None:
                reply = (
                    "Trip confirmed. How much can you "
                    "spend on accommodation?"
                )

            elif not spec.country:
                reply = "Which country would you like to visit?"
                confirmed = False

            elif not spec.region:
                reply = (
                    f"Which city in {spec.country} "
                    "would you like to stay in?"
                )
                confirmed = False

            elif not spec.budget_currency:
                reply = (
                    "Which currency would you like "
                    "to use for your budget?"
                )
                confirmed = False

            elif spec.start_date is None:
                reply = "When would you like to check in?"
                confirmed = False

            elif spec.num_days is None or spec.num_days < 2:
                reply = (
                    "Hotel searches require at least two travel "
                    "days to include one overnight stay."
                )

            elif spec.rooms is None:
                reply = ROOMS_NEEDED_REPLY

            elif spec.room_issue():
                reply = (
                    f"Trip confirmed. {spec.room_issue()} "
                    f"{ROOMS_QUESTION}"
                )

            elif not spec.guest_nationality:
                reply = QUESTIONS["guest_nationality"]
                confirmed = False

            else:
                try:
                    country_code = get_country_code(spec.country)

                except ValueError:
                    return ChatResponse(
                        reply=(
                            "I couldn't identify your destination "
                            "country. Could you provide its full name?"
                        ),
                        trip_spec=spec,
                        status="collecting",
                        hotels=[],
                    )

                checkout = spec.start_date + timedelta(
                    days=spec.num_days - 1
                )

                search_request = {
                    "countryCode": country_code,
                    "cityName": spec.region.strip(),
                    "limit": HOTELS_SEARCHED,
                    "occupancies": room_occupancies(spec.rooms),
                    "currency": spec.budget_currency,
                    "checkin": spec.start_date.isoformat(),
                    "checkout": checkout.isoformat(),
                    "roomMapping": True,
                    "includeHotelData": True,
                }

                if spec.guest_nationality:
                    search_request["guestNationality"] = spec.guest_nationality

                try:
                    supported = await asyncio.to_thread(
                        get_supported_hotel_currencies
                    )

                    if spec.budget_currency not in supported:
                        return ChatResponse(
                            reply=unsupported_currency_reply(
                                spec.budget_currency,
                                spec.region,
                                supported,
                            ),
                            trip_spec=spec,
                            status="collecting",
                            hotels=[],
                        )

                    outcome = await self._search(
                        search_request,
                        required_stars=spec.hotel_stars,
                        min_guest_score=spec.min_review_score,
                        budget=Decimal(
                            str(spec.accommodation_total())
                        ),
                    )

                except CitySelectionError as exc:
                    reply = str(exc)
                    confirmed = False

                except HotelSearchError as exc:
                    logger.warning(
                        "hotel search failed for session %s (%s): %s",
                        request.session_id,
                        exc.kind,
                        exc,
                    )

                    reply = SEARCH_FAILED_REPLIES.get(
                        exc.kind,
                        SEARCH_FAILED_REPLIES["provider"]
                    )

                except (
                    OSError,
                    RuntimeError,
                    ValueError,
                    KeyError,
                    IndexError,
                    TypeError,
                    ArithmeticError,
                ):
                    logger.exception(
                        "hotel search failed for session %s",
                        request.session_id
                    )

                    reply = SEARCH_FAILED_REPLIES["provider"]

                else:
                    hotels = outcome.hotels
                    reply = search_reply(outcome, spec)

        return ChatResponse(
            reply=reply,
            trip_spec=spec,
            status="confirmed" if confirmed else "collecting",
            hotels=hotels,
        )


def build_chat_service(
    settings: Settings,
    store: SessionStore | None = None
) -> ChatService:
    store = store or SessionStore(ttl_seconds=settings.chat_ttl_days * 24 * 3600)

    return ChatService(
        build_graph(OllamaClient(settings), checkpointer=store.saver),
        store
    )
