# Travel Planner Agent

An AI travel planner. Travelers describe a trip in their own words, the agent fills in the trip
details and asks only for what is missing, and after a "yes" the app finds real hotel offers, books
them in test mode and builds a day-by-day itinerary.

**Contents:** [Features](#features) · [Technology](#technology) · [Architecture](#architecture) ·
[Project structure](#project-structure) · [Getting started](#getting-started) ·
[Configuration](#configuration) · [Accounts](#accounts) · [How a chat works](#how-a-chat-works) ·
[Hotel search](#hotel-search) · [Booking](#booking-test-mode-only) · [Itinerary](#itinerary) ·
[API](#api) · [Tests](#tests) · [Long-Term Memory](#long-term-memory) · [Monitoring](#monitoring) ·
[Deployment](#deployment) · [Before it goes public](#before-it-goes-public) · [Limitations](#current-limitations)

## Features

- Sign up, log in and log out. Every chat and booking belongs to one account.
- A chat and a form that fill in the same trip: destination, dates, days, travelers, rooms, budget
  with currency, hotel budget, nationality, stars, review score and interests.
- Live hotel offers from LiteAPI for that exact trip, with filters, comparison and an AI order that
  explains why a hotel fits the traveler's interests.
- Hotel booking and cancellation in LiteAPI's test mode. Nothing is reserved and nobody pays.
- A daily itinerary of up to 14 days from Geoapify, with famous sights, restaurants, activities and
  travel times from the selected hotel.
- Long-Term Memory: the app remembers earlier trips, food, pace and hotel preferences, and uses them in
  the next chat and itinerary.
- Trip overview, budget and booking pages for desktop, tablet and phone.
- A Grafana dashboard with waiting times, AI errors and hotel searches.

## Technology

| Part | Used |
|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind CSS 4 |
| Backend | Python 3.12, FastAPI, Pydantic |
| Conversation | LangGraph, a local model in Ollama |
| Database | SQLite through aiosqlite |
| Providers | LiteAPI (hotels and bookings), Geoapify (places and routes) |
| Tests | pytest, Vitest, Testing Library, GitHub Actions |
| Model evaluation | MLflow, only for the scripts in `scripts/` |
| Monitoring | Prometheus and Grafana, in Docker |

## Architecture

```
Browser (React)
   |  /api/*  with the login cookie
   v
Vite or hosting proxy, removes /api
   v
FastAPI -- core/security.py: access key, rate limits, login -> user_id
   |
   +- /auth      services/auth_service.py ---------- SQLite: users, logins
   +- /chat      services/chat_service.py
   |                +- agents/ (LangGraph) --------- Ollama
   |                |                               SQLite: chats by user_id
   |                +- services/hotel_recommendations.py -- LiteAPI
   |                +- services/hotel_reranker.py -- Ollama
   |                +- services/memory.py ---------- SQLite: memories by user_id
   +- /memory    services/memory.py
   +- /bookings  services/booking_service.py ------- LiteAPI sandbox
   |                                                SQLite: bookings by user_id
   +- /plan      services/place_recommendations.py - Geoapify

core/metrics.py, on port 9464  <--  Prometheus  <--  Grafana
```

The AI only reads messages, answers side questions, tells travelers what is remembered and orders hotels. Python checks every value it
finds, and hotel names, prices and places only ever come from the providers.

## Project structure

```
main.py              creates the app and opens the database
api/v1/              routes: auth, chat, plan, bookings, memory, health
core/                settings, login and rate limits, passwords, errors, logging, metrics
schemas/             request, response and trip models
agents/              the conversation: extract, merge, decide, reply, memory, and the prompts
services/            accounts, chats, hotels, bookings, itinerary, memory
scripts/             terminal chat, live checks and model evaluation
tests/               backend tests and golden messages
frontend/            the website, see frontend/README.md
monitoring/          Prometheus, its alerts and the Grafana dashboard
```

## Getting started

This runs the app on your own computer. For a server, see [Deployment](#deployment).

### Prerequisites

- Git and Python 3.12
- Node.js 24, the version the tests run on (22.13 or a later 22 also works)
- [Ollama](https://ollama.com), for the chat
- A [LiteAPI](https://dashboard.liteapi.travel) sandbox key, for hotels and bookings
- A [Geoapify](https://myprojects.geoapify.com) key, for itineraries
- Docker Desktop, only for [monitoring](#monitoring)

### 1. Install the backend

Windows PowerShell:

```powershell
git clone https://github.com/salmarashedy/Travel-planner-agent.git
cd Travel-planner-agent
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements.lock
Copy-Item .env.example .env
```

macOS or Linux:

```bash
git clone https://github.com/salmarashedy/Travel-planner-agent.git
cd Travel-planner-agent
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
cp .env.example .env
```

The install can take several minutes. If you already have a `.env`, keep it.

Then open `.env` and fill in `LITEAPI_KEY` and `GEOAPIFY_API_KEY`. The keys are not in the repository:
make your own on the two websites above, or ask the team. Git ignores `.env`; never put keys in
`.env.example`.

### 2. Get the AI model

Start Ollama and pull the model that `OLLAMA_MODEL` in `.env` names:

```bash
ollama pull qwen3:4b-thinking-2507-q4_K_M
```

To use another one, change `OLLAMA_MODEL` and pull that instead. The
[real-model tests](#tests) show whether it reads messages well enough; `qwen3.5:4b` passes them.

### 3. Start the backend

In the main folder, with the virtual environment active:

```bash
python -m uvicorn main:app --reload
```

The API is at http://127.0.0.1:8000, with its documentation at `/docs`. `/health` answers as soon as
the app runs, and `/health/ready` says whether Ollama has the model and both keys are set.

### 4. Start the frontend

In a second terminal:

```bash
cd frontend
npm ci
npm run dev
```

Open http://localhost:5173 and sign up. If PowerShell blocks `npm`, use `npm.cmd`.

### If something doesn't work

| Problem | What to do |
|---|---|
| `py` or `python` is not found | Install Python 3.12 from python.org |
| PowerShell blocks `Activate.ps1` | Skip it, and write `.venv\Scripts\python.exe` instead of `python` |
| `No module named ...` | The virtual environment is not active, or the install didn't finish |
| The chat says that something went wrong | Start Ollama, then look at `/health/ready` |
| `/health/ready` shows `"ollama": false` | Pull the model, and check `OLLAMA_MODEL` and `OLLAMA_BASE_URL` |
| No hotels, or no itinerary | Fill in the keys in `.env` and restart the backend |
| Port 8000 is in use | Close the other program, or an old backend that still runs |

### Database

There is nothing to set up. With `DATABASE_URL=sqlite:///chats.db` the backend creates the file and
its tables when it starts, and adds new columns to an older file without touching its data. Without
`DATABASE_URL`, everything is lost when the backend stops.

| Table | Holds | Kept |
|---|---|---|
| `users` | `user_id`, email, name, scrypt hash of the password | always |
| `logins` | SHA-256 hash of the login token, `user_id`, expiry | `LOGIN_DAYS` |
| `chat_sessions`, `checkpoints`, `writes` | conversations, by user | `CHAT_TTL_DAYS` after last use |
| `bookings` | test bookings, by user | 30 days after check-out |
| `memories` | what is remembered about each user | until the traveler deletes it |

## Configuration

Everything is in `.env`. Only the two keys have to be filled in.

| Variable | In `.env.example` | Meaning |
|---|---|---|
| `LITEAPI_KEY` | empty | Hotel search. Booking needs a sandbox key (`sand_...`) |
| `GEOAPIFY_API_KEY` | empty | Itineraries |
| `DATABASE_URL` | `sqlite:///chats.db` | Accounts, chats, bookings and memory |
| `CHAT_TTL_DAYS` | `30` | Unused chats are deleted after this |
| `LOGIN_DAYS` | `30` | How long a login lasts |
| `COOKIE_SECURE` | off | Set to `true` behind HTTPS |
| `API_ACCESS_KEY` | off | One shared key for the whole API, see [below](#before-it-goes-public) |
| `CHAT_LIMIT_PER_MINUTE` | `20` | Calls per IP address |
| `PLAN_LIMIT_PER_MINUTE`, `PLAN_LIMIT_PER_DAY` | `5`, `10` | Calls per IP address |
| `BOOKING_LIMIT_PER_MINUTE` | `10` | Calls per IP address |
| `AUTH_LIMIT_PER_MINUTE` | `10` | Sign-ups and logins together, per IP address |
| `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | local Ollama | Where the model runs, and which one |
| `OLLAMA_TIMEOUT` | `300` | Seconds to wait for the model |
| `OLLAMA_TEMPERATURE`, `OLLAMA_SEED`, `OLLAMA_NUM_CTX` | `0`, `42`, `8192` | Model settings |
| `GEOAPIFY_TIMEOUT` | `20` | Seconds to wait for Geoapify |
| `ENABLE_HOTEL_RERANKER`, `HOTEL_RERANKER_TIMEOUT` | `true`, `30` | AI order of hotels, and its seconds |
| `ENABLE_TEST_ENDPOINTS` | off | Adds `POST /chat/plan/test`, for development only |
| `MLFLOW_TRACKING_URI` | `sqlite:///mlflow.db` | Where the evaluation scripts save their runs |
| `METRICS_PORT` | `9464` | Port for the [monitoring](#monitoring) numbers; off without it |
| `METRICS_HOST` | not in it | Who can reach that port; `127.0.0.1`, this computer, by default |
| `APP_NAME`, `APP_VERSION`, `LOG_LEVEL` | | Title of the API documentation, and logging |

The frontend needs no configuration for local use. [frontend/README.md](frontend/README.md) has its
two optional settings.

## Accounts

1. Signing up creates a permanent, random `user_id` and logs in. Passwords have 8 to 128 characters
   and can't be one of the most common ones. Only a salted scrypt hash is saved.
2. The login is a random token in the `travel_login` cookie, which scripts can't read (`HttpOnly`)
   and other websites can't send with a POST (`SameSite=Lax`). The database holds only its hash.
3. `current_user` in `core/security.py` turns the cookie into a user. Everything private is saved
   and looked up under that `user_id`. An ID in a request body is ignored, and a `session_id` from
   another user opens another, empty chat.
4. The login ends on logout or after `LOGIN_DAYS`.

Everything except `/health` and `/auth` answers 401 without a login. A wrong password and an unknown
email get the same answer. In new routes, use `user: User = Depends(current_user)`.

## How a chat works

```
extract --(model failed)--> fail
   |
 merge --> decide --> (side answer) --> reply
```

- `agents/extract.py`: the model reads the message and reports what it found. Messages from the
  form have fixed wording, so `agents/form_note.py` reads those without the model.
- `agents/merge.py` and `agents/grounding.py`: Python checks that each value is really in the message
  and valid, then saves it.
- `agents/decide.py`: Python picks the next move: ask, clarify, show the summary, or confirm.
- `agents/side_answer.py`: the model answers a question that isn't about the trip details.
- `agents/memory.py`: the model answers questions about what is remembered, only from what is saved.
- `agents/reply.py`: the reply, from fixed templates.
- `agents/graph.py`: connects the steps. The prompts are in `agents/prompts/`.

The bot asks for everything that is still missing in one question. Country, dates, budget with its
currency, and group size are required. The city, hotel budget, rooms and nationality are only needed
for hotels, so they never hold up the summary and can be sent before or after confirming. Changing a
confirmed trip shows the summary again.

## Hotel search

Hotels are searched as soon as the trip is confirmed and has a city, nationality, rooms and a hotel
budget. It works for the cities and currencies that LiteAPI supports. The hotel budget is for the
whole stay, and "per person" amounts are multiplied by the group size. Each price is the full-stay
total for all rooms, including charges paid at the hotel; hotels without a complete price are left
out. When the traveler named interests, the model orders the offers and gives a reason for each. If
that fails, the original order is used.

## Booking (test mode only)

The backend refuses to check prices, book or cancel with a LiteAPI key that doesn't start with
`sand_` (503), because the payment
method used here would charge the LiteAPI account that owns a live key. It also refuses a price check
that LiteAPI doesn't mark as sandbox, and the website refuses an answer without `test_mode`. The
pages say that it is a test booking.

1. `POST /bookings/quote` with a hotel's `offer_id` returns today's price, rooms and cancellation
   terms.
2. `POST /bookings` with the `quote_id`, the total the traveler accepted and the guest names books.
   Sending it again returns the same booking.
3. `GET /bookings`, `GET /bookings/{booking_id}` and `POST /bookings/{booking_id}/cancel` show and
   cancel bookings.

Guest names and emails go to LiteAPI and are not saved here. The fields are on http://localhost:8000/docs
while the backend runs.

## Itinerary

`POST /plan` needs a city, country, `num_days` (up to 14) and either the hotel's coordinates or its
name. Optional: `start_date` (skips places that are closed at that time), `interests`, and
`activity_preferences` with `preferred_categories`, `excluded_categories`, `max_walking_meters`
per day and `pace: "relaxed"` (free mornings).

Each day starts with one of the city's famous sights, up to 15 km from the hotel and most famous
first. Two top sights in one area, such as St Peter's Basilica and the Sistine Chapel, share a day.
OpenStreetMap has no measure of fame, so the app counts how many languages a place's name is
translated into, and prefers sights near the hotel. The rest of the day alternates activities and
restaurants, with walking and driving times that include the way back. Without interests, the
activities are malls.

The first plan in an area can take 20 seconds longer and uses up to about 75 Geoapify credits; the
result is kept for a week. `famous_sights: false` leaves the sights out. `status` is `partial`, with
the reason in `warnings`, when some days could not be filled; finding nothing at all is a 404.

## API

`/docs` has every field. The website calls the same routes under `/api`.

| Method and path | Body | Answer |
|---|---|---|
| `POST /auth/signup` | `full_name`, `email`, `password` | 201 and logged in; 409 if the email has an account |
| `POST /auth/login` | `email`, `password` | 200; 401 for a wrong email or password |
| `POST /auth/logout` | | 200, also when nobody was logged in |
| `GET /auth/session` | | who is logged in, or `null` |
| `POST /chat` | `session_id`, `message` | `reply`, `trip_spec`, `status`, `hotels` |
| `POST /plan` | see [Itinerary](#itinerary) | the daily plan |
| `POST /bookings/quote` | `offer_id` | price and terms |
| `POST /bookings` | `quote_id`, `accepted_total`, `holder`, `guests` | the booking; 202 while it is unclear |
| `GET /bookings`, `GET /bookings/{booking_id}` | | the user's own bookings |
| `POST /bookings/{booking_id}/cancel` | | the cancelled booking |
| `GET /memory` | | `enabled`, `preferences`, `trips` |
| `PATCH /memory` | `preferences`, `enabled` | what is remembered now; 409 while memory is off |
| `DELETE /memory` | | 204, and memory is off |
| `GET /health`, `GET /health/ready` | | whether the app runs, and whether it has all it needs |

The `/auth` routes answer `{"user": {"user_id", "full_name", "email"}}`, or `{"user": null}`. Errors
have a `detail`; 429 also has a `Retry-After` header.

An example with curl, which keeps the login cookie in a file:

```bash
curl -c cookies.txt -H "Content-Type: application/json" http://127.0.0.1:8000/auth/signup \
  -d '{"full_name": "Maya Test", "email": "maya@example.com", "password": "choose-your-own"}'
curl -b cookies.txt -H "Content-Type: application/json" http://127.0.0.1:8000/chat \
  -d '{"session_id": "session_12345", "message": "7 days in Italy, 1500 euros"}'
```

```json
{
  "reply": "Sure! To plan your trip, could you tell me your start date and the number of travellers?",
  "trip_spec": { "country": "Italy", "num_days": 7, "budget_amount": 1500.0, "budget_currency": "EUR", "...": "..." },
  "status": "collecting",
  "hotels": []
}
```

`status` is `collecting` while the form is being filled, `confirmed` once the traveler says yes to
the summary, and `error` (with `trip_spec: null`) if something unexpected went wrong.

## Tests

```bash
python -m pytest                 # backend, from the main folder
cd frontend
npm test                         # website
npm run typecheck
npm run build                    # type check and production build
```

These use a fake model and fake providers, so they need no Ollama, keys or network. GitHub Actions
runs them on every push. No linter is configured.

Checks with the real model are skipped by default. With Ollama running:

```bash
python -m pytest -m llm                                  # golden messages
python -m scripts.chat                                   # chat in the terminal
python -m scripts.try_extract "10 days in Greece"        # see what the model finds
python -m scripts.compare_models qwen3:4b-thinking-2507-q4_K_M --merge        # score a model
python -m scripts.compare_models qwen3:4b-thinking-2507-q4_K_M --merge --cases heldout --log
python -m scripts.evaluate_hotel_reranker                # score the AI order of hotels, needs LITEAPI_KEY
mlflow ui --backend-store-uri sqlite:///mlflow.db        # compare saved runs
```

The golden messages are in `tests/golden/`: `extract_dev.json` is for working on the prompt,
`extract_heldout.json` is only for measuring, never for tuning.

`requirements.txt` lists what we need, and `requirements.lock` the exact versions that are installed.
After changing the first, update the second with
`uv pip compile requirements.txt --universal --python-version 3.12 --generate-hashes -o requirements.lock`
(add `--upgrade` to move to newer versions).

## Long-Term Memory

The app remembers, without being asked:

- **Earlier trips**, once confirmed: place, start date and number of days.
- **Food**: vegetarian, vegan, halal, kosher or gluten-free, and favorite cuisines.
- **Pace**: relaxed or packed.
- **Anything else about the traveler** that the model finds worth keeping, such as "scared of flying".
- **Trip preferences**, once the trip is confirmed: nationality, hotel stars, minimum review score and
  interests.

Budget, currency and group are never kept. What travelers say about themselves is saved as soon as they
mention it, and the reply says so. After the first confirmed trip the chat explains how to delete it all.
The last 20 trips and 20 notes are kept.

| In the chat | API | What happens |
|---|---|---|
| Any question about it, such as "what do I like?" or "where did I go last time?" | `GET /memory` | The model answers from what is saved |
| "any hotel is fine" | `PATCH /memory` `{"preferences": {"hotel_stars": null}}` | Drops a preference; in the chat once the trip is confirmed |
| "forget my data" | `DELETE /memory` | Deletes everything and stops remembering |
| "remember my preferences" | `PATCH /memory` `{"enabled": true}` | Starts remembering again |

A new chat starts with the saved preferences and marks them "(assumed from your last trip)" until the
traveler gives their own. What they say in the chat always wins. The itinerary puts restaurants marked
for the traveler's diet first, and warns when there are too few. Allergies are not handled.

Memory belongs to the account, so it works in every browser, and it needs `DATABASE_URL`. "Forget my
data" doesn't delete earlier chats; those go after `CHAT_TTL_DAYS`.

How it is built:

| | Short-term memory | Long-Term Memory |
|---|---|---|
| Holds | One conversation | What is known about the traveler |
| Saved by | LangGraph checkpoints | `services/sqlite_memory.py`, one row per user in `memories` |
| Found by | User and `session_id` | User |

- `agents/extract.py`: the model notes what travelers say about themselves and notices questions about
  memory, in the same call that reads the trip.
- `agents/traveller_facts.py`: Python reads food and pace, so those can't be made up.
- `services/memory.py`: decides what is kept and saves it.
- `agents/memory.py`: the model answers from the saved facts, and Python replaces an answer that says
  something else. Deleting everything is read by Python only, so a misread message never does it.

## Monitoring

Prometheus and Grafana show the waiting time, AI errors, hotel searches, bookings,
itineraries and memory use on a dashboard. Its Risks row turns red when a limit is crossed.

1. Put `METRICS_PORT=9464` in `.env` and start the backend.
2. Open Docker Desktop, then run `docker compose -f monitoring/docker-compose.yml up -d`.
3. Open http://localhost:3000 for the dashboard, without a login. The alerts are on http://localhost:9090/alerts.

If the dashboard says DOWN, http://localhost:9090/targets shows why Prometheus can't reach the backend.
`docker compose -f monitoring/docker-compose.yml down` stops both. The numbers are kept for 15 days.

| Metrics | What they show |
|---|---|
| `travel_chat_...`, `travel_trips_confirmed_total` | Answers, how long travelers wait, confirmed trips |
| `travel_llm_...` | Calls to the model, failures, time and tokens |
| `travel_ai_values_dropped_total` | Values the model reported although the traveler never said them |
| `travel_ai_messages_with_dropped_values_total` | Messages with at least one such value |
| `travel_bookings_total` | Price checks, bookings and cancellations, and how they ended |
| `travel_plans_total`, `travel_geoapify_...` | Itineraries, requests to Geoapify and an estimate of its credits |
| `travel_memory_events_total` | Memory: questions, saved facts, made-up answers, deletions |
| `travel_hotel_...`, `travel_http_...` | Hotel searches, and API calls by route |

They are defined in `core/metrics.py` and never hold a name, place, message or ID. Their port only
answers on this computer, so the website never shows them. On Linux, Docker needs
`METRICS_HOST=0.0.0.0` and a firewall in front of it. Run one uvicorn worker, because only one can use
the port.

`monitoring/alerts.yml` has nine alerts. They only show up in Prometheus and as a number on the
dashboard; nobody gets a message. The limits are starting points, to be tuned with real traffic.

| Alert | Limit |
|---|---|
| `BackendDown` | No answer for 1 minute |
| `AIFailing` | More than 3 failed calls to the model in 10 minutes |
| `SlowAnswers` | 5% of the answers take over 60 seconds, for 5 minutes |
| `HotelSearchFailing` | More than 3 failed searches in 15 minutes |
| `ChatFailing` | More than 5% of the messages in 10 minutes get an error |
| `AIInventingValues` | A made-up value in more than 20% of the messages in 1 hour |
| `BookingFailing` | Any failed price check, booking or cancellation in 15 minutes |
| `ItineraryFailing` | More than 3 failed itineraries in 15 minutes |
| `GeoapifyCreditsLow` | More than 80% of the 3,000 free credits in 24 hours |

Prometheus can't see when the model misses or misreads a detail. The [golden messages](#tests) check
that, so run them before each release: they fail below 90% (85% on the held-out messages) correct
message types or 70% found values, and on any made-up value.

## Deployment

These steps are for one Linux server, such as Ubuntu 24.04, and a domain that points to it. nginx serves
the website and passes `/api` to the backend. Change `trips.example.com` and `YOUR_USER` to your own.

The server needs Git, Python 3.12, Node.js 24, nginx and [Ollama](https://ollama.com/download/linux).
The model is a download of about 2.5 GB. It also runs without a graphics card, but answers are much slower.

**1. Get the code and install it**

```bash
sudo mkdir /opt/travel-planner
sudo chown $USER /opt/travel-planner
git clone https://github.com/salmarashedy/Travel-planner-agent.git /opt/travel-planner
cd /opt/travel-planner
python3.12 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.lock
cp .env.example .env
ollama pull qwen3:4b-thinking-2507-q4_K_M
```

**2. Fill in `.env`**: the two keys, and `COOKIE_SECURE=true`. With it, logging in only works over HTTPS.

**3. Build the website**

```bash
cd /opt/travel-planner/frontend
npm ci
npm run build
```

**4. Keep the backend running.** Save this as `/etc/systemd/system/travel-planner.service`:

```ini
[Unit]
Description=Travel Planner backend
After=network-online.target ollama.service

[Service]
User=YOUR_USER
WorkingDirectory=/opt/travel-planner
ExecStart=/opt/travel-planner/.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now travel-planner
```

**5. Put nginx in front.** Save this as `/etc/nginx/conf.d/travel-planner.conf`:

```nginx
server {
    listen 80;
    server_name trips.example.com;

    root /opt/travel-planner/frontend/dist;

    location / {
        try_files $uri /index.html;
    }

    location /api/ {
        proxy_pass http://127.0.0.1:8000/;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 180s;
    }
}
```

```bash
sudo nginx -t
sudo systemctl reload nginx
```

**6. Turn on HTTPS**, for example with [Certbot](https://certbot.eff.org), which changes the nginx file for you:

```bash
sudo certbot --nginx -d trips.example.com
```

**7. Check it.** https://trips.example.com/api/health/ready should say `ready`. Then sign up and plan a trip.
In the firewall, open only ports 80, 443 and the one for SSH.

| Later | Command |
|---|---|
| See the backend's log | `journalctl -u travel-planner -f` |
| Back up | Stop the service, copy `chats.db`, start it again |
| Update | `git pull`, repeat the `pip install` and step 3, then `sudo systemctl restart travel-planner` |

[Monitoring](#monitoring) works on the server too. Open its dashboard from your own computer with
`ssh -L 3000:localhost:3000 YOUR_USER@trips.example.com`, then http://localhost:3000.

## Before it goes public

The [deployment](#deployment) steps already take care of HTTPS, the proxy and the same origin.

- **HTTPS:** set `COOKIE_SECURE=true`.
- **Proxy:** limits are counted per IP address and per server process. Behind a proxy, start uvicorn
  with `--proxy-headers` and `--forwarded-allow-ips`, or all visitors share one limit.
- **Access key:** with `API_ACCESS_KEY`, every call except `/health` and `/health/ready` needs the
  same value in an `X-API-Key` header. The API documentation at `/docs` stays readable. A web page can't
  keep the key secret, so let the server that hosts the page add the header.
- **Same origin:** the backend sends no CORS headers, so serve the website and `/api` from one origin.
- **Monitoring:** keep the metrics port, Prometheus and Grafana private. Grafana has no login.
- **Database:** SQLite works for several processes on one machine. Several machines need another
  database.

## Current limitations

- Booking is a simulation in LiteAPI's sandbox. There are no real reservations or payments.
- Long-Term Memory works in the chat and the API; the website has no page for it yet.
- There is no email check, password reset, password change or account deletion. No email provider has
  been chosen yet.
- Earlier conversations and trips can't be listed or reopened. Bookings can.
- Chats and bookings from before accounts existed stay in the database, but belong to nobody.
- Itineraries cover trips of up to 14 days. The chat and hotel search accept longer trips, up to 60
  days, and the itinerary page says so.
- Groups have at most 50 people, and the conversation is in English.
- Answers take as long as the local model needs, which depends on the computer.
