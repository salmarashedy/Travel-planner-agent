"""Numbers for Prometheus. Never put a name, a place or a message in a label."""

import logging
import time
from functools import wraps

from prometheus_client import Counter, Histogram, start_http_server

from core.exceptions import ApplicationError

logger = logging.getLogger(__name__)

# the model needs seconds, so the usual buckets would all be full
SLOW = (1, 2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 300)

HTTP_REQUESTS = Counter("travel_http_requests", "API calls", ["method", "route", "status"])
HTTP_SECONDS = Histogram(
    "travel_http_request_seconds", "How long an API call took", ["route"],
    buckets=(0.01, 0.05, 0.1, 0.5, *SLOW),
)

CHAT_MESSAGES = Counter("travel_chat_messages", "Answered chat messages", ["status"])
CHAT_SECONDS = Histogram("travel_chat_reply_seconds", "How long a traveler waits for an answer", buckets=SLOW)
TRIPS_CONFIRMED = Counter("travel_trips_confirmed", "Trips that travelers confirmed")

LLM_CALLS = Counter("travel_llm_calls", "Calls to the AI model", ["task", "result"])
LLM_SECONDS = Histogram("travel_llm_seconds", "How long the AI model took", ["task"], buckets=SLOW)
LLM_TOKENS = Counter("travel_llm_tokens", "Tokens read and written by the AI model", ["kind"])

BAD_JSON = Counter("travel_llm_bad_json", "Answers of the AI model that could not be read")
DROPPED = Counter("travel_ai_values_dropped", "Values the AI reported that the traveler never said", ["field"])
MESSAGES_WITH_DROPPED = Counter(
    "travel_ai_messages_with_dropped_values", "Messages with at least one value that the traveler never said"
)

HOTEL_SEARCHES = Counter("travel_hotel_searches", "Hotel searches", ["result"])
HOTEL_SECONDS = Histogram("travel_hotel_search_seconds", "How long a hotel search took", buckets=SLOW)

BOOKINGS = Counter("travel_bookings", "Price checks, bookings and cancellations", ["step", "result"])
PLANS = Counter("travel_plans", "Itineraries", ["result"])
GEOAPIFY = Counter("travel_geoapify_requests", "Requests to Geoapify, which finds places and routes", ["api", "result"])
GEOAPIFY_CREDITS = Counter("travel_geoapify_credits", "Geoapify credits used, estimated from its price list")

MEMORY = Counter("travel_memory_events", "What happened with Long-Term Memory", ["event"])

_TASKS = {"Extraction": "read_message", "SideAnswer": "write_answer"}


# a counter that starts at 1 looks as if nothing happened, so the known ones start at 0
for _status in ("collecting", "confirmed", "error"):
    CHAT_MESSAGES.labels(_status)
for _task in (*_TASKS.values(), "rank_hotels"):
    for _result in ("ok", "timeout", "error"):
        LLM_CALLS.labels(_task, _result)
for _result in ("found", "nothing", "unclear_city", "timeout", "error"):
    HOTEL_SEARCHES.labels(_result)
for _step in ("quote", "book", "cancel"):
    for _result in ("ok", "refused", "error", *(["unclear"] if _step == "book" else [])):
        BOOKINGS.labels(_step, _result)
for _result in ("ready", "partial", "refused", "error"):
    PLANS.labels(_result)
for _api in ("geocode", "places", "routing"):
    for _result in ("ok", "refused", "limit", "timeout", "error"):
        GEOAPIFY.labels(_api, _result)
for _event in ("question", "fact_saved", "made_up_answer", "deleted"):
    MEMORY.labels(_event)
for _field in ("start_date", "num_days", "party_size", "budget_amount", "guest_nationality", "interest"):
    DROPPED.labels(_field)
for _kind in ("read", "written"):
    LLM_TOKENS.labels(_kind)


def llm_task(schema: dict) -> str:
    return _TASKS.get(schema.get("title"), "rank_hotels")


def counted(counter: Counter, *labels: str, result=lambda answer: "ok"):
    """Counts how each call of an async function ended.

    "refused" is an answer the traveler can act on, such as an offer that is gone; "error" is our
    fault or a provider's. `result` names the good endings.
    """

    def decorate(function):
        @wraps(function)
        async def wrapper(*args, **kwargs):
            try:
                answer = await function(*args, **kwargs)
            except Exception as exc:
                refused = isinstance(exc, ApplicationError) and exc.status_code < 500
                counter.labels(*labels, "refused" if refused else "error").inc()
                raise
            counter.labels(*labels, result(answer)).inc()
            return answer

        return wrapper

    return decorate


class HTTPMetrics:
    """Counts and times every API call under its route, so "/bookings/42" and "/bookings/43" are one."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        status = 500
        start = time.perf_counter()

        async def watch(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, watch)
        finally:
            route = getattr(scope.get("route"), "path", None) or "unknown"
            HTTP_REQUESTS.labels(scope["method"], route, status).inc()
            HTTP_SECONDS.labels(route).observe(time.perf_counter() - start)


def serve_metrics(port: int, host: str):
    """A port of its own, so that the metrics never go online with the API. Returns a stop function."""
    try:
        server, thread = start_http_server(port, addr=host)
    except OSError as exc:
        logger.warning("no metrics, because port %d can't be used: %s", port, exc)
        return lambda: None

    logger.info("metrics on http://%s:%d/metrics", host, port)

    def stop() -> None:
        server.shutdown()
        server.server_close()
        thread.join()

    return stop
