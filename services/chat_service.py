import asyncio
import logging
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from agents.graph import build_graph, run_turn
from core.config import Settings
from schemas.chat import ChatRequest, ChatResponse
from schemas.trip import TripSpec
from services.hotel_recommendations import find_hotels
from services.llm_client import OllamaClient

logger = logging.getLogger(__name__)

ERROR_REPLY = "Sorry, something went wrong on my side. Please try again."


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
                    or spec.party_size != 2
                    or spec.budget_currency != "USD"
                    or spec.start_date is None
                    or spec.num_days is None
                    or spec.num_days < 2
                ):
                    reply = (
                        "Trip confirmed. This hotel demo supports New York stays "
                        "of at least two days for two adults in one room, priced in USD."
                    )
                else:
                    checkout = spec.start_date + timedelta(days=spec.num_days - 1)
                    search_request = {
                        "countryCode": "US",
                        "cityName": spec.region,
                        "limit": 10,
                        "occupancies": [{"rooms": 1, "adults": 2, "children": []}],
                        "currency": "USD",
                        "guestNationality": "US",
                        "checkin": spec.start_date.isoformat(),
                        "checkout": checkout.isoformat(),
                        "roomMapping": True,
                        "includeHotelData": True,
                    }

                    try:
                        hotels = await asyncio.to_thread(
                            find_hotels,
                            search_request,
                            required_stars=spec.hotel_stars,
                            min_guest_score=spec.min_review_score,
                            budget=Decimal(str(spec.accommodation_budget_amount)),
                        )
                    except (OSError, RuntimeError, ValueError, KeyError, IndexError):
                        logger.exception(
                            "hotel search failed for session %s", request.session_id
                        )
                        reply = (
                            "Trip confirmed, but I couldn't complete the hotel search."
                        )
                    else:
                        reply = (
                            f"Trip confirmed. I found {len(hotels)} matching hotel offer(s)."
                            if hotels
                            else "Trip confirmed. I found no hotel offers that fit your filters."
                        )

            return ChatResponse(
                reply=reply,
                trip_spec=spec,
                status="confirmed" if confirmed else "collecting",
                hotels=hotels,
            )


def build_chat_service(settings: Settings) -> ChatService:
    return ChatService(build_graph(OllamaClient(settings)))