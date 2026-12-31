"""Books hotels through LiteAPI in test mode only.

The payment method used here charges the card on the LiteAPI account that owns the key, not
the traveller. In the sandbox nothing is charged, so any other key is refused.
"""

import asyncio
import logging
import secrets
from datetime import date
from decimal import Decimal
from urllib.parse import quote as url_quote
from urllib.parse import urlencode

from core.exceptions import ApplicationError
from core.metrics import BOOKINGS, counted
from schemas.booking import (
    BookingRequest,
    BookingResponse,
    BookingRoom,
    CancellationRule,
    QuoteResponse,
    Stay,
)
from services import hotel_recommendations as liteapi
from services.booking_store import BookingStore, SavedBooking
from services.hotel_recommendations import NO_AVAILABILITY, HotelSearchError

logger = logging.getLogger(__name__)

SANDBOX_PREFIX = "sand_"
PAYMENT_METHOD = "ACC_CREDIT_CARD"

# LiteAPI says a prebook can take up to two minutes
SLOW_CALL = 130
LOOKUP_TIMEOUT = 20
# after this long, a booking LiteAPI doesn't know about was never made
GIVE_UP_AFTER = 10 * 60

PREBOOK_TIMED_OUT = 4016
DUPLICATE_REFERENCE = 4005
CANCEL_LATER = 40906

UNKNOWN_BOOKING = "This booking was not found."
OFFER_GONE = "This offer is no longer available. Please search for hotels again."
PROVIDER_DOWN = "The hotel provider is unavailable. Please try again in a moment."


class BookingError(ApplicationError):
    pass


class OfferGoneError(BookingError):
    def __init__(self) -> None:
        super().__init__(OFFER_GONE, status_code=410)


def _require_test_mode() -> None:
    key = liteapi.liteapi_key()
    if not key:
        raise BookingError("Booking is not set up: LITEAPI_KEY is missing.", 503)
    if not key.strip().startswith(SANDBOX_PREFIX):
        logger.error("booking refused: LITEAPI_KEY is not a sandbox key")
        raise BookingError("Booking only works with a LiteAPI sandbox key.", 503)


def _is(exc: HotelSearchError, code: int) -> bool:
    return str(exc.code) == str(code)


def _data(response) -> dict:
    """The answer itself. LiteAPI can also send an error with HTTP 200."""
    error = response.get("error") if isinstance(response, dict) else None
    if error:
        code = error.get("code") if isinstance(error, dict) else None
        raise HotelSearchError("provider", f"LiteAPI booking error (code {code})", code=code)
    data = response.get("data") if isinstance(response, dict) else None
    if not isinstance(data, dict):
        raise HotelSearchError("provider", "LiteAPI sent an unexpected booking answer.")
    return data


def _text(value) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _day(value) -> date | None:
    try:
        return date.fromisoformat(value[:10])
    except (TypeError, ValueError):
        return None


def _rules(rate: dict, number: int) -> list[CancellationRule]:
    policies = rate.get("cancellationPolicies")
    listed = policies.get("cancelPolicyInfos") if isinstance(policies, dict) else None
    rules = []
    for rule in listed if isinstance(listed, list) else []:
        amount = liteapi._amount(rule.get("amount")) if isinstance(rule, dict) else None
        # LiteAPI's docs: a rule of 0 is only a placeholder
        if not amount or not _text(rule.get("cancelTime")):
            continue
        rules.append(CancellationRule(
            room=number,
            after=rule["cancelTime"],
            timezone=_text(rule.get("timezone")),
            amount=amount,
            currency=_text(rule.get("currency")),
            type=_text(rule.get("type")),
        ))
    return rules


def _refundable(rates: list[dict]) -> bool | None:
    tags = {
        policies.get("refundableTag") if isinstance(policies, dict) else None
        for policies in (rate.get("cancellationPolicies") for rate in rates)
    }
    if "NRFN" in tags:
        return False
    return True if tags == {"RFN"} else None


def read_stay(data: dict) -> Stay:
    """What the prebook really holds: rooms, dates, terms and the full price."""
    room_types = data.get("roomTypes")
    rates = [
        rate
        for room_type in (room_types if isinstance(room_types, list) else [])
        if isinstance(room_type, dict) and isinstance(room_type.get("rates"), list)
        for rate in room_type["rates"]
        if isinstance(rate, dict)
    ]
    currency = _text(data.get("currency"))
    occupancies = [
        {"adults": rate.get("adultCount"),
         "children": rate.get("childrenAges") or [None] * (rate.get("childCount") or 0)}
        for rate in sorted(rates, key=lambda r: str(r.get("occupancyNumber")).zfill(4))
    ]
    check = liteapi.evaluate_offer({"rates": rates}, occupancies, currency or "")
    if not currency or check.status != "complete":
        logger.warning("prebook price not verifiable: %s", check.reason or "no currency")
        raise BookingError("The full price of this offer could not be checked.", 502)

    rates.sort(key=lambda rate: rate["occupancyNumber"])
    at_hotel = sum(
        (liteapi._pay_at_hotel(rate["retailRate"], currency) for rate in rates), Decimal(0)
    )
    rooms_total = check.total - at_hotel
    # `price` is what LiteAPI charges for the prebook
    pay_now = liteapi._amount(data.get("price")) or rooms_total
    if pay_now != rooms_total:
        logger.warning("prebook price %s differs from its rooms %s", pay_now, rooms_total)

    return Stay(
        hotel_id=_text(data.get("hotelId")),
        hotel_name=None,
        checkin=_day(data.get("checkin")),
        checkout=_day(data.get("checkout")),
        rooms=[
            BookingRoom(
                number=rate["occupancyNumber"],
                adults=rate.get("adultCount"),
                children=rate.get("childCount") or 0,
                name=_text(rate.get("name")),
                board=_text(rate.get("boardName")),
            )
            for rate in rates
        ],
        total=pay_now + at_hotel,
        pay_now=pay_now,
        pay_at_hotel=at_hotel,
        currency=currency,
        refundable=_refundable(rates),
        cancellation_rules=[
            rule for rate in rates for rule in _rules(rate, rate["occupancyNumber"])
        ],
    )


def _hotel_name(hotel_id: str | None) -> str | None:
    if hotel_id is None:
        return None
    try:
        return _text(liteapi.hotel_details(hotel_id).get("name"))
    except (OSError, RuntimeError, ValueError):
        logger.warning("could not fetch the name of hotel %s", hotel_id)
        return None


def _quote_error(exc: HotelSearchError) -> BookingError:
    if _is(exc, PREBOOK_TIMED_OUT) or exc.kind == "timeout" and exc.http_status is None:
        return BookingError("Checking the price took too long. Please try again.", 504)
    if _is(exc, NO_AVAILABILITY) or exc.http_status in (400, 404, 408, 409, 410):
        return OfferGoneError()
    return BookingError(PROVIDER_DOWN, 502)


def _response(booking: SavedBooking) -> BookingResponse:
    return BookingResponse(
        **booking.stay.model_dump(),
        booking_id=booking.id,
        status=booking.status,
        provider_booking_id=booking.provider_id,
        hotel_confirmation_code=booking.confirmation_code,
        cancellation_fee=booking.cancellation_fee,
        refund_amount=booking.refund_amount,
    )


def _how_it_went(booking: BookingResponse) -> str:
    # a failed one was counted when we gave up on it
    return "unclear" if booking.status in ("pending", "failed") else "ok"


class BookingService:
    def __init__(self, store: BookingStore) -> None:
        self.store = store

    @counted(BOOKINGS, "quote")
    async def quote(self, offer_id: str, owner: str) -> QuoteResponse:
        """Hold the offer for a moment and say what it costs now."""
        _require_test_mode()
        try:
            response = await asyncio.to_thread(
                liteapi.call_booking_api,
                "/rates/prebook",
                {"offerId": offer_id, "usePaymentSdk": False},
                timeout=SLOW_CALL,
            )
            data = _data(response)
        except HotelSearchError as exc:
            logger.warning("prebook failed: %s", exc)
            raise _quote_error(exc) from exc
        except OSError as exc:
            logger.warning("prebook failed: %s", exc)
            raise BookingError(PROVIDER_DOWN, 502) from exc

        if response.get("sandbox") is not True:
            logger.error("booking refused: LiteAPI does not mark this prebook as a test")
            raise BookingError("Booking only works in LiteAPI's test mode.", 503)

        prebook_id = _text(data.get("prebookId"))
        if prebook_id is None:
            raise BookingError(PROVIDER_DOWN, 502)

        stay = read_stay(data)
        stay.hotel_name = await asyncio.to_thread(_hotel_name, stay.hotel_id)
        quote_id = secrets.token_hex(16)
        await self.store.add_quote(quote_id, owner, prebook_id, stay)
        return QuoteResponse(
            **stay.model_dump(),
            quote_id=quote_id,
            terms_changed=bool(data.get("cancellationChanged") or data.get("boardChanged")),
        )

    @counted(BOOKINGS, "book", result=_how_it_went)
    async def book(self, request: BookingRequest, owner: str) -> BookingResponse:
        """Book a quote. Sending the same quote again returns the same booking."""
        _require_test_mode()
        booking = await self._get(request.quote_id, owner)
        if booking.status == "failed":
            raise OfferGoneError()
        if booking.status != "quoted":
            return _response(await self._refresh(booking, owner))

        stay = booking.stay
        if request.accepted_total != stay.total:
            raise BookingError(
                f"The price is {stay.total} {stay.currency}. "
                "The traveller has to accept it before booking.",
                409,
            )
        if len(request.guests) != len(stay.rooms):
            raise BookingError(f"Send one lead guest for each of the {len(stay.rooms)} rooms.", 422)

        if not await self.store.claim(booking.id):
            # another click was faster
            return _response(await self._refresh(await self._get(booking.id, owner), owner))

        body = {
            "prebookId": booking.prebook_id,
            # LiteAPI refuses a second booking with the same reference
            "clientReference": booking.id,
            "holder": {
                "firstName": request.holder.first_name,
                "lastName": request.holder.last_name,
                "email": request.holder.email,
            },
            "guests": [
                {
                    "occupancyNumber": room.number,
                    "firstName": guest.first_name,
                    "lastName": guest.last_name,
                    "email": request.holder.email,
                }
                for room, guest in zip(stay.rooms, request.guests)
            ],
            "payment": {"method": PAYMENT_METHOD},
        }
        try:
            data = _data(await asyncio.to_thread(
                liteapi.call_booking_api, "/rates/book", body, timeout=SLOW_CALL
            ))
        except HotelSearchError as exc:
            logger.warning("booking %s failed: %s", booking.id, exc)
            await self._handle_refusal(booking.id, exc)
        except Exception:
            # it may have been booked all the same, so look it up instead of failing
            logger.exception("booking %s got no usable answer", booking.id)
        else:
            await self._record(booking.id, data)

        return _response(await self._refresh(await self._get(booking.id, owner), owner))

    async def _handle_refusal(self, booking_id: str, exc: HotelSearchError) -> None:
        """Raise when LiteAPI surely booked nothing; return when that is not certain."""
        if _is(exc, DUPLICATE_REFERENCE):
            return
        if _is(exc, NO_AVAILABILITY) or exc.http_status == 410:
            await self.store.fail(booking_id)
            raise OfferGoneError() from exc
        if exc.http_status in (400, 422):
            await self.store.release(booking_id)
            raise BookingError(
                "The hotel provider refused this booking. "
                "Please check the guest names and email, or get a new quote.",
                422,
            ) from exc
        if exc.http_status in (401, 403, 404, 429, 503):
            await self.store.release(booking_id)
            raise BookingError(PROVIDER_DOWN, 502) from exc

    async def _record(self, booking_id: str, data: dict) -> bool:
        provider_id = data.get("bookingId")
        if isinstance(provider_id, bool) or not isinstance(provider_id, (str, int)) or not provider_id:
            return False
        said = str(data.get("status")).upper()
        if said == "CONFIRMED":
            status = "confirmed"
        elif said.startswith("CANCEL"):
            status = "cancelled"
        else:
            logger.warning("booking %s has status %s at LiteAPI", booking_id, said)
            status = "pending"
        await self.store.record(
            booking_id, status, str(provider_id), _text(data.get("hotelConfirmationCode"))
        )
        return True

    async def list(self, owner: str) -> list[BookingResponse]:
        return [_response(booking) for booking in await self.store.list(owner)]

    async def get(self, booking_id: str, owner: str) -> BookingResponse:
        booking = await self._get(booking_id, owner)
        if booking.status == "quoted":
            raise BookingError(UNKNOWN_BOOKING, 404)
        return _response(await self._refresh(booking, owner))

    async def _get(self, booking_id: str, owner: str) -> SavedBooking:
        booking = await self.store.get(booking_id, owner)
        if booking is None:
            raise BookingError(UNKNOWN_BOOKING, 404)
        return booking

    async def _refresh(self, booking: SavedBooking, owner: str) -> SavedBooking:
        """Ask LiteAPI how a booking without a clear answer ended."""
        if booking.status != "pending":
            return booking
        try:
            found = await self._look_up(booking)
        except (HotelSearchError, OSError) as exc:
            logger.warning("could not look up booking %s: %s", booking.id, exc)
            return booking
        if found is not None:
            await self._record(booking.id, found)
        elif self.store.clock() - booking.claimed_at > GIVE_UP_AFTER:
            await self.store.fail(booking.id)
            BOOKINGS.labels("book", "error").inc()
        return await self._get(booking.id, owner)

    async def _look_up(self, booking: SavedBooking) -> dict | None:
        if booking.provider_id is not None:
            return await self._provider_booking(booking.provider_id)
        response = await asyncio.to_thread(
            liteapi.call_booking_api,
            "/bookings?" + urlencode({"clientReference": booking.id}),
            timeout=LOOKUP_TIMEOUT,
        )
        if not isinstance(response, dict) or response.get("error"):
            raise HotelSearchError("provider", "LiteAPI booking lookup failed.")
        found = response.get("data") or []
        for item in found if isinstance(found, list) else [found]:
            # never trust the filter alone: another booking must not be shown as this one
            if isinstance(item, dict) and item.get("clientReference") == booking.id:
                return item
        return None

    async def _provider_booking(self, provider_id: str) -> dict:
        return _data(await asyncio.to_thread(
            liteapi.call_booking_api,
            f"/bookings/{url_quote(provider_id, safe='')}",
            timeout=LOOKUP_TIMEOUT,
        ))

    @counted(BOOKINGS, "cancel")
    async def cancel(self, booking_id: str, owner: str) -> BookingResponse:
        _require_test_mode()
        booking = await self._refresh(await self._get(booking_id, owner), owner)
        if booking.status == "cancelled":
            return _response(booking)
        if booking.status == "quoted":
            raise BookingError(UNKNOWN_BOOKING, 404)
        if booking.status != "confirmed":
            raise BookingError("Only a confirmed booking can be cancelled.", 409)

        try:
            # LiteAPI waits only 4 seconds for the hotel unless told otherwise
            data = _data(await asyncio.to_thread(
                liteapi.call_booking_api,
                f"/bookings/{url_quote(booking.provider_id, safe='')}?timeout=60",
                method="PUT",
                timeout=SLOW_CALL,
            ))
        except (HotelSearchError, OSError) as exc:
            logger.warning("cancelling booking %s failed: %s", booking.id, exc)
            if isinstance(exc, HotelSearchError) and exc.http_status == 409:
                raise BookingError(
                    "The hotel is still updating this booking. Please cancel again in a few minutes."
                    if _is(exc, CANCEL_LATER)
                    else "The hotel refused the cancellation. The booking is still confirmed.",
                    409,
                ) from exc
            data = {}

        if not str(data.get("status")).upper().startswith("CANCEL"):
            # no clear answer: the booking itself says whether it is cancelled
            try:
                data = await self._provider_booking(booking.provider_id)
            except (HotelSearchError, OSError) as exc:
                logger.warning("could not look up booking %s: %s", booking.id, exc)
                data = {}
            if not str(data.get("status")).upper().startswith("CANCEL"):
                raise BookingError(
                    "The cancellation could not be confirmed. Please try again in a moment.", 502
                )

        fee, refund = (
            liteapi._amount(data.get(name)) for name in ("cancellation_fee", "refund_amount")
        )
        await self.store.cancel(
            booking.id,
            None if fee is None else str(fee),
            None if refund is None else str(refund),
        )
        return _response(await self._get(booking.id, owner))
