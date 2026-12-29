# Travel Agent Backend

A FastAPI backend for an AI travel-planning agent. Feature 1 is in place: the
bot chats with the traveller, fills in a trip form (country, dates, budget,
people...), and asks for a final "yes" before handing the trip on.

## Run locally

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install --require-hashes -r requirements.lock
cp .env.example .env               # then fill in LITEAPI_KEY and GEOAPIFY_API_KEY
uvicorn main:app --reload
```

The API is at `http://127.0.0.1:8000`, with docs at `/docs` and health at `/health`.

The chat needs [Ollama](https://ollama.com) running with the model from `.env`:

```bash
ollama pull qwen3:4b-thinking-2507-q4_K_M
```

The app and `/health` start fine without Ollama; only chat replies need it.
`/health/ready` says whether Ollama has the model and both API keys are set.

`requirements.txt` lists what we need, and `requirements.lock` the exact versions
that are installed. After changing the first, update the second with
`uv pip compile requirements.txt --universal --python-version 3.12 --generate-hashes -o requirements.lock`
(add `--upgrade` to move to newer versions).

## Before it goes public

- **Access:** set `API_ACCESS_KEY`, and every call except `/health` and `/health/ready`
  needs the same value in an `X-API-Key` header. It is one shared key, not user accounts,
  and a web page can't keep it secret, so let the server that hosts the page add the header.
- **Limits:** each IP address gets 20 chat messages a minute, and 5 plans a minute and 10
  a day (`CHAT_LIMIT_PER_MINUTE`, `PLAN_LIMIT_PER_MINUTE`, `PLAN_LIMIT_PER_DAY`). They are
  counted per server process. Behind a proxy, start uvicorn with `--proxy-headers` and
  `--forwarded-allow-ips`, or all visitors share one limit.
- **HTTPS:** set `COOKIE_SECURE=true`.
- **Saved chats:** `DATABASE_URL=sqlite:///chats.db` keeps chats across restarts and shares
  them between processes on one machine. Several machines would need another database.
  Chats unused for `CHAT_TTL_DAYS` (30) are deleted.

## Chat API

`POST /chat`

```json
{ "session_id": "session_12345", "message": "7 days in Italy, 1500 euros", "user_id": "user_123" }
```

```json
{
  "reply": "What day would you like the trip to start? How many people are travelling, counting children?",
  "trip_spec": { "country": "Italy", "num_days": 7, "budget_amount": 1500.0, "budget_currency": "EUR", "...": "..." },
  "status": "collecting"
}
```

`status` is `collecting` while the form is being filled, `confirmed` once the
traveller says yes to the summary, and `error` (with `trip_spec: null`) if
something unexpected went wrong.

Each `session_id` is its own chat, and it belongs to the browser that started it: the first
reply sets a `travel_client` cookie, and the same `session_id` without that cookie starts an
empty chat. Browsers handle this on their own; with curl, use `-c cookies.txt -b cookies.txt`.

Hotel search works for any city and currency that LiteAPI supports. The accommodation budget
is for the whole stay, and "per person" amounts are multiplied by the group size.

## Daily plan API

`POST /plan` with a city, country, `num_days` (up to 14) and either the hotel's coordinates or
its name. Optional: `start_date` (skips places that are closed at that time), `interests`, and
`activity_preferences` with `preferred_categories`, `excluded_categories`, `max_walking_meters`
per day and `pace: "relaxed"` (free mornings).

Each day starts with one of the city's famous sights, up to 15 km from the hotel and most
famous first. Two top sights in one area, such as St Peter's Basilica and the Sistine Chapel,
share a day. OpenStreetMap has no measure of fame, so the app counts how many languages a place's
name is translated into, and prefers sights near the hotel. The first plan in an area can take
20 seconds longer and uses up to about 75 Geoapify credits; the result is kept for a week. Send `famous_sights: false` to leave them out. If the search for them
fails, the plan is made without them and says so in `warnings`.

The rest of the day alternates activities and restaurants, with walking and driving times that include the
way back to the hotel. Without interests, the activities are malls. `status` is `partial`, with
the reason in `warnings`, when some days could not be filled; finding nothing at all is a 404.

`POST /chat/plan/test` runs chat, hotels and plan in one call. It is for development, and only
exists with `ENABLE_TEST_ENDPOINTS=true`.

## Booking API

Books the hotels from `POST /chat` through LiteAPI, **in test mode only**: nothing is reserved
and no money moves. It needs a LiteAPI sandbox key (`sand_...`). With any other key every
booking call answers 503, because the payment method used here would charge the card on the
LiteAPI account that owns the key.

1. `POST /bookings/quote` with a hotel's `offer_id` returns today's price, rooms and
   cancellation terms.
2. `POST /bookings` with the `quote_id`, the total the traveller accepted, and the guest names
   makes the booking. Sending it again returns the same booking.
3. `GET /bookings`, `GET /bookings/{booking_id}` and `POST /bookings/{booking_id}/cancel`
   show and cancel bookings.

[docs/booking-frontend.md](docs/booking-frontend.md) has the screens, fields and errors.

Bookings belong to the browser that made them, like chats, and are saved in `DATABASE_URL`
until 30 days after check-out. Guest names and emails go to LiteAPI and are not saved here.
The limit is `BOOKING_LIMIT_PER_MINUTE` (10) calls per IP address.

## How a message is handled

```
extract --(model failed)--> fail
   |
 merge --> decide --> reply
```

- `agents/extract.py` - Qwen3 reads the message and reports what it found (the only AI step).
- `agents/merge.py` + `agents/grounding.py` - Python checks each value is really in the message and valid, then saves it.
- `agents/decide.py` - Python picks the next move: ask, clarify, show the summary, or confirm.
- `agents/reply.py` - the reply, from fixed templates.
- `agents/graph.py` - LangGraph wiring; chats are saved per session (see `services/session_store.py`).

The prompt is in `agents/prompts/` so it can be improved without touching code.

## Test

```bash
python -m pytest
```

Tests use a fake model, so they need no Ollama, GPU, or network. They also run
on GitHub Actions on every push.

Real-model checks are kept apart and skipped by default. With Ollama running:

```bash
python -m pytest -m llm                                  # golden-set checks with the real model
python -m scripts.chat                                   # chat in the terminal
python -m scripts.try_extract "10 days in Greece"        # see what the model finds
python -m scripts.compare_models qwen3:4b-thinking-2507-q4_K_M --merge        # score it on the dev messages
python -m scripts.compare_models qwen3:4b-thinking-2507-q4_K_M --merge --cases heldout --log
mlflow ui --backend-store-uri sqlite:///mlflow.db        # compare saved runs
```

The golden messages are in `tests/golden/`: `extract_dev.json` is for working
on the prompt, `extract_heldout.json` is only for measuring, never for tuning.
