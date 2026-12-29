# Adding booking to the frontend

The backend is ready; these are the screens and calls the website needs. Everything runs in
LiteAPI's test mode, so say clearly on the page that it is a test booking and no card is needed.

All calls go through the same `/api` base as the chat, from the same browser. Bookings are tied
to the `travel_client` cookie, so don't send requests with `credentials: 'omit'`. Amounts arrive
as strings, like `stay_total`.

## 1. A "Book" button on the selected hotel

`POST /chat` now returns `offer_id` for each hotel. `readHotel` in `src/api.ts` drops fields it
doesn't know, so add it there and to `Hotel`:

```ts
offer_id: string | null
```

Hide the button when it is `null`.

## 2. Check the price

When the traveller presses "Book", send:

```
POST /bookings/quote
{ "offer_id": "..." }
```

This can take up to two minutes, so show a waiting state. The answer:

```ts
interface Stay {
  hotel_id: string | null
  hotel_name: string | null          // fall back to the name from the chat
  checkin: string | null             // 2027-06-10
  checkout: string | null
  rooms: Array<{ number: number; adults: number | null; children: number; name: string | null; board: string | null }>
  total: string                      // pay_now + pay_at_hotel
  pay_now: string
  pay_at_hotel: string
  currency: string
  refundable: boolean | null         // null means unknown
  cancellation_rules: Array<{        // cancelling after `after` costs `amount`
    room: number; after: string; timezone: string | null
    amount: string; currency: string | null; type: string | null
  }>
  test_mode: true
}

interface Quote extends Stay {
  quote_id: string
  terms_changed: boolean
}
```

Show the total and cancellation rules. When `refundable` is `false`, say "Non-refundable" clearly
before the traveller books: `cancellation_rules` can then be empty, but cancelling costs the full
`pay_now`. If `total` differs from the hotel's `stay_total`, show
both prices. If `terms_changed` is true, say that the meals or cancellation terms changed. The
traveller must agree before going on.

## 3. Guest form

Ask for the name and email of the person booking, and one adult's name for each entry in `rooms`.

```
POST /bookings
{
  "quote_id": "...",
  "accepted_total": "620.0",         // the quote's total, unchanged
  "holder": { "first_name": "Steve", "last_name": "Doe", "email": "steve@example.com" },
  "guests": [ { "first_name": "Steve", "last_name": "Doe" } ]    // one per room, in order
}
```

Allow up to three minutes. If the request is lost, send the same one again: it never books twice.

## 4. Confirmation page

```ts
interface Booking extends Stay {
  booking_id: string
  status: 'pending' | 'confirmed' | 'cancelled' | 'failed'
  provider_booking_id: string | null
  hotel_confirmation_code: string | null
  cancellation_fee: string | null    // null means unknown
  refund_amount: string | null
}
```

- `confirmed`: show the booking number (`provider_booking_id`) and the hotel's code.
- `pending` (HTTP 202): the hotel provider hasn't answered clearly. Ask the traveller not to book
  again, and call `GET /bookings/{booking_id}` every 15 seconds or so.
- `failed`: nothing was booked. Offer a new search.

`GET /bookings` lists this browser's bookings, for a "My bookings" page.

## 5. Cancel

Show `cancellation_rules` and ask for confirmation, then `POST /bookings/{booking_id}/cancel`
without a body. The answer is the booking with status `cancelled`.

## Errors

Every error has a `detail`. It is a sentence you can show, except when the fields themselves are
invalid (also 422), where it is a list.

| Status | Meaning | What to do |
|---|---|---|
| 404 | Not this browser's booking | Go back to the hotels |
| 409 | The accepted total is wrong, or it can't be cancelled now | Show `detail` |
| 410 | The offer is gone | Send "yes" in the chat to search again |
| 422 | Guest details are missing or refused | Let the traveller correct them |
| 429 | Too many calls | Wait for the `Retry-After` seconds |
| 502, 504 | The hotel provider has a problem | Offer to try again |
| 503 | The backend has no sandbox key | Tell the backend team |
