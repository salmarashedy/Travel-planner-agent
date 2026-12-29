import logging

from fastapi import APIRouter, Depends, Request

from core.security import chat_owner, limit_chat, limit_plan, require_access_key
from schemas.chat import ChatRequest
from schemas.plan import (
    ChatPlanTestRequest,
    ChatPlanTestResponse,
    FrontendTripPlanResponse,
    PlanRequest,
)
from services.chat_service import ChatService
from services.place_recommendations import GeoapifyPlanService, PlanServiceError

logger = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_access_key), Depends(limit_plan)])
# left out of the app unless ENABLE_TEST_ENDPOINTS is on
test_router = APIRouter(dependencies=[Depends(require_access_key), Depends(limit_chat)])


def get_chat_service(request: Request) -> ChatService:
    return request.app.state.chat_service


def get_plan_service(request: Request) -> GeoapifyPlanService:
    return request.app.state.plan_service


@test_router.post(
    "/chat/plan/test",
    response_model=ChatPlanTestResponse,
    tags=["plan-testing"],
    summary="Testing endpoint: chat -> trip spec + hotel recommendations + daily plan",
    description=(
        "Full end-to-end testing endpoint. Sends the message through the chat agent, "
        "fetches verified hotel recommendations once confirmed, and builds a daily plan "
        "(restaurants & malls) anchored on the chosen hotel's latitude/longitude "
        "(falling back to geocoding hotel_name if coordinates are missing), complete with "
        "walking and car travel times plus next-phase placeholders."
    ),
)
async def chat_plan_test(
    body: ChatPlanTestRequest,
    owner: str = Depends(chat_owner),
    chat_service: ChatService = Depends(get_chat_service),
    plan_service: GeoapifyPlanService = Depends(get_plan_service),
) -> ChatPlanTestResponse:
    chat_result = await chat_service.handle(
        ChatRequest(
            session_id=body.session_id,
            message=body.message,
            user_id=body.user_id,
        ),
        owner=owner,
    )

    if chat_result.status != "confirmed" or chat_result.trip_spec is None:
        return ChatPlanTestResponse(
            reply=chat_result.reply,
            status=chat_result.status,
            trip_spec=chat_result.trip_spec,
            hotels=chat_result.hotels,
            plan_status="collecting" if chat_result.status == "collecting" else "unavailable",
            plan_message=None if chat_result.status == "collecting" else "Chat turn failed.",
            trip_plan=None,
        )

    if not chat_result.hotels:
        return ChatPlanTestResponse(
            reply=chat_result.reply,
            status=chat_result.status,
            trip_spec=chat_result.trip_spec,
            hotels=[],
            plan_status="unavailable",
            plan_message="No matching hotel offers were returned to anchor the daily plan.",
            trip_plan=None,
        )

    chosen_hotel = next(
        (h for h in chat_result.hotels if body.selected_hotel_id and h.hotel_id == body.selected_hotel_id),
        chat_result.hotels[0],
    )
    spec = chat_result.trip_spec
    city = (spec.region or spec.country or "").strip()
    country = (spec.country or "").strip()

    try:
        plan = await plan_service.build_plan(
            city=city,
            country=country,
            num_days=spec.num_days or 1,
            start_date=spec.start_date,
            hotel_id=chosen_hotel.hotel_id,
            hotel_name=chosen_hotel.name,
            latitude=chosen_hotel.latitude,
            longitude=chosen_hotel.longitude,
            radius_meters=body.radius_meters,
            interests=spec.interests,
            budget_direction=body.budget_direction,
            activity_preferences=body.activity_preferences,
        )
    except PlanServiceError as exc:
        logger.warning("daily plan failed for session %s: %s", body.session_id, exc.message)
        return ChatPlanTestResponse(
            reply=chat_result.reply,
            status=chat_result.status,
            trip_spec=chat_result.trip_spec,
            hotels=chat_result.hotels,
            plan_status="unavailable",
            plan_message=exc.message,
            trip_plan=None,
        )

    return ChatPlanTestResponse(
        reply=chat_result.reply,
        status=chat_result.status,
        trip_spec=chat_result.trip_spec,
        hotels=chat_result.hotels,
        plan_status=plan.status,
        plan_message=" ".join(plan.warnings) or None,
        trip_plan=plan,
    )


@router.post(
    "/plan",
    response_model=FrontendTripPlanResponse,
    tags=["plan"],
    summary="Frontend endpoint: clean daily plan only",
    description=(
        "Clean, frontend-ready endpoint returning ONLY the day-by-day plan with "
        "a famous sight each day, restaurants and activities that match the interests (malls when none are given), "
        "walking & car travel times between every stop and back to the hotel, and "
        "next-phase placeholders. `status` is partial when some days could not be filled. Counts on latitude/longitude directly; falls back "
        "to geocoding hotel_name if coordinates are omitted."
    ),
)
async def create_plan(
    body: PlanRequest,
    plan_service: GeoapifyPlanService = Depends(get_plan_service),
) -> FrontendTripPlanResponse:
    testing_plan = await plan_service.build_plan(
        city=body.city,
        country=body.country,
        num_days=body.num_days,
        start_date=body.start_date,
        hotel_id=body.hotel_id,
        hotel_name=body.hotel_name,
        latitude=body.latitude,
        longitude=body.longitude,
        radius_meters=body.radius_meters,
        interests=body.interests,
        famous_sights=body.famous_sights,
        budget_direction=body.budget_direction,
        activity_preferences=body.activity_preferences,
    )
    return plan_service.to_frontend_response(testing_plan)
