from fastapi import APIRouter, Depends, Request, Response

from core.security import booking_owner, limit_booking, require_access_key
from schemas.booking import BookingRequest, BookingResponse, QuoteRequest, QuoteResponse
from services.booking_service import BookingService, OfferGoneError

router = APIRouter(
    prefix="/bookings",
    tags=["bookings"],
    dependencies=[Depends(require_access_key), Depends(limit_booking)],
)


def get_booking_service(request: Request) -> BookingService:
    return request.app.state.booking_service


def _with_status(response: Response, booking: BookingResponse) -> BookingResponse:
    if booking.status == "pending":
        response.status_code = 202
    return booking


@router.post(
    "/quote",
    response_model=QuoteResponse,
    summary="Check the current price and terms of a hotel offer before booking",
)
async def create_quote(
    body: QuoteRequest,
    request: Request,
    owner: str = Depends(booking_owner),
    service: BookingService = Depends(get_booking_service),
) -> QuoteResponse:
    try:
        return await service.quote(body.offer_id, owner)
    except OfferGoneError:
        request.app.state.chat_service.forget_offer(body.offer_id)
        raise


@router.post(
    "",
    response_model=BookingResponse,
    summary="Book a quote in test mode; repeating the call never books twice",
)
async def create_booking(
    body: BookingRequest,
    response: Response,
    owner: str = Depends(booking_owner),
    service: BookingService = Depends(get_booking_service),
) -> BookingResponse:
    return _with_status(response, await service.book(body, owner))


@router.get("", response_model=list[BookingResponse], summary="This browser's bookings")
async def list_bookings(
    owner: str = Depends(booking_owner),
    service: BookingService = Depends(get_booking_service),
) -> list[BookingResponse]:
    return await service.list(owner)


@router.get("/{booking_id}", response_model=BookingResponse)
async def get_booking(
    booking_id: str,
    response: Response,
    owner: str = Depends(booking_owner),
    service: BookingService = Depends(get_booking_service),
) -> BookingResponse:
    return _with_status(response, await service.get(booking_id, owner))


@router.post("/{booking_id}/cancel", response_model=BookingResponse)
async def cancel_booking(
    booking_id: str,
    owner: str = Depends(booking_owner),
    service: BookingService = Depends(get_booking_service),
) -> BookingResponse:
    return await service.cancel(booking_id, owner)
