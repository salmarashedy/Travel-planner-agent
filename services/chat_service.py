import asyncio
import logging
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from agents.graph import build_graph, run_turn
from agents.reply import ROOMS_QUESTION, describe_rooms
from core.config import Settings
from schemas.chat import ChatRequest, ChatResponse
from schemas.trip import TripSpec
from services.hotel_recommendations import (
    HotelSearchError,
    HotelSearchOutcome,
    find_hotels,
    room_occupancies,
)
from services.llm_client import OllamaClient

logger = logging.getLogger(__name__)

ERROR_REPLY = "Sorry, something went wrong on my side. Please try again."
DEMO_LIMITS_REPLY = (
    "Trip confirmed. This hotel demo supports New York stays "
    "of at least two days, priced in USD."
)
ROOMS_NEEDED_REPLY = f"Trip confirmed. Before I search for hotels: {ROOMS_QUESTION}"
SEARCH_FAILED_REPLIES = {
    "timeout": "Trip confirmed, but the hotel provider timed out. Please try again in a moment.",
    "rejected": (
        "Trip confirmed, but the hotel provider couldn't search for this room setup. "
        "It may not allow this many rooms or guests in one room; you can try a different split."
    ),
    "provider": "Trip confirmed, but I couldn't complete the hotel search.",
}


def search_reply(outcome: HotelSearchOutcome, spec: TripSpec) -> str:
    rooms = describe_rooms(spec.rooms)
    left_out = (
        f" {outcome.unverified} other hotel(s) were left out because I couldn't verify "
        "a complete price for all your rooms."
        if outcome.unverified
        else ""
    )
    if outcome.hotels:
        return (
            f"Trip confirmed. I found {len(outcome.hotels)} matching hotel offer(s). "
            f"Each price is the full-stay total for {rooms}, including any charges "
            f"paid at the hotel.{left_out}"
        )
    if outcome.verified:
        return f"Trip confirmed. I found no hotel offers that fit your filters.{left_out}"
    if outcome.unverified:
        return (
            "Trip confirmed. Some hotels returned offers for your rooms, but I couldn't "
            "verify a complete price for them (every room covered, a known currency and "
            "all charges paid at the hotel), so I haven't listed them."
        )
    return f"Trip confirmed. I found no hotels with availability for {rooms} on these dates."


class ChatService:
    def __init__(self, graph) -> None:
        self.graph = graph
        # one lock per session, otherwise two messages at once overwrite each other
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def handle(self, request: ChatRequest) -> ChatResponse:
        async with self._locks[request.session_id]:
            try:
                state = await run_turn(
                    self.graph, request.session_id, request.message, user_id=request.user_id
                )
            except Exception:
                logger.exception("chat turn failed for session %s", request.session_id)
                return ChatResponse(reply=ERROR_REPLY, trip_spec=None, status="error")

            spec = TripSpec(**state["spec"])
            confirmed = bool(state.get("confirmed"))
            reply = state["reply"]
            hotels = []

            if confirmed:
                if spec.accommodation_budget_amount is None:
                    reply = "Trip confirmed. How much can you spend on accommodation?"
                elif (
                    (spec.region or "").strip().casefold() != "new york"
                    or spec.budget_currency != "USD"
                    or spec.start_date is None
                    or spec.num_days is None
                    or spec.num_days < 2
                ):
                    reply = DEMO_LIMITS_REPLY
                elif spec.rooms is None:
                    reply = ROOMS_NEEDED_REPLY
                elif spec.room_issue():
                    # decide asks about this before confirming; this keeps a bad
                    # room plan from ever reaching the provider
                    reply = f"Trip confirmed. {spec.room_issue()} {ROOMS_QUESTION}"
                else:
                    checkout = spec.start_date + timedelta(days=spec.num_days - 1)
                    search_request = {
                        "countryCode": "US",
                        "cityName": spec.region,
                        "limit": 10,
                        "occupancies": room_occupancies(spec.rooms),
                        "currency": "USD",
                        "guestNationality": "US",
                        "checkin": spec.start_date.isoformat(),
                        "checkout": checkout.isoformat(),
                        "roomMapping": True,
                        "includeHotelData": True,
                    }

                    try:
                        outcome = await asyncio.to_thread(
                            find_hotels,
                            search_request,
                            required_stars=spec.hotel_stars,
                            min_guest_score=spec.min_review_score,
                            budget=Decimal(str(spec.accommodation_budget_amount)),
                        )
                    except HotelSearchError as exc:
                        logger.warning(
                            "hotel search failed for session %s (%s): %s",
                            request.session_id, exc.kind, exc,
                        )
                        reply = SEARCH_FAILED_REPLIES.get(exc.kind, SEARCH_FAILED_REPLIES["provider"])
                    except (
                        OSError, RuntimeError, ValueError, KeyError, IndexError,
                        TypeError, ArithmeticError,
                    ):
                        logger.exception(
                            "hotel search failed for session %s", request.session_id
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


def build_chat_service(settings: Settings) -> ChatService:
    return ChatService(build_graph(OllamaClient(settings)))