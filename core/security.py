"""Who may call the API, how often, and whose chat is whose."""

import hashlib
import re
import secrets
import time
from collections import deque
from collections.abc import Callable

from fastapi import Request, Response

from core.config import Settings
from core.exceptions import ApplicationError

CLIENT_COOKIE = "travel_client"
CLIENT_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
COOKIE_MAX_AGE = 30 * 24 * 3600
# the longest browsers allow, so a traveller still finds a stay booked months ahead
BOOKING_COOKIE_MAX_AGE = 400 * 24 * 3600
MINUTE = 60
DAY = 24 * 3600
MAX_TRACKED_CLIENTS = 10_000


class RateLimitError(ApplicationError):
    def __init__(self, retry_after: int) -> None:
        super().__init__("Too many requests. Please wait and try again.", status_code=429)
        self.headers = {"Retry-After": str(retry_after)}


class RateLimiter:
    """Sliding-window limits kept in memory, so each server process counts on its own."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._hits: dict[tuple[str, str, int], deque[float]] = {}

    def check(self, name: str, client: str, limits: list[tuple[int, int]]) -> None:
        """Raise when any (allowed, seconds) limit is used up; otherwise count this call."""
        now = self._clock()
        windows = []
        for allowed, seconds in limits:
            hits = self._hits.get((name, client, seconds)) or deque()
            while hits and hits[0] <= now - seconds:
                hits.popleft()
            if len(hits) >= allowed:
                raise RateLimitError(max(1, int(hits[0] + seconds - now) + 1))
            windows.append(((name, client, seconds), hits))
        for key, hits in windows:
            hits.append(now)
            self._hits[key] = hits
        if len(self._hits) > MAX_TRACKED_CLIENTS:
            self._forget_idle(now)

    def _forget_idle(self, now: float) -> None:
        for key in [k for k, hits in self._hits.items() if hits[-1] <= now - k[2]]:
            del self._hits[key]


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def require_access_key(request: Request) -> None:
    expected = _settings(request).api_access_key
    if not expected:
        return
    given = request.headers.get("X-API-Key", "")
    if not secrets.compare_digest(given.encode(), expected.encode()):
        raise ApplicationError("A valid X-API-Key header is required.", status_code=401)


def limit_chat(request: Request) -> None:
    settings = _settings(request)
    request.app.state.rate_limiter.check(
        "chat", _client_address(request), [(settings.chat_limit_per_minute, MINUTE)]
    )


def limit_plan(request: Request) -> None:
    settings = _settings(request)
    request.app.state.rate_limiter.check(
        "plan",
        _client_address(request),
        [(settings.plan_limit_per_minute, MINUTE), (settings.plan_limit_per_day, DAY)],
    )


def limit_booking(request: Request) -> None:
    settings = _settings(request)
    request.app.state.rate_limiter.check(
        "booking", _client_address(request), [(settings.booking_limit_per_minute, MINUTE)]
    )


def _keep_client(request: Request, response: Response, token: str, max_age: int) -> None:
    response.set_cookie(
        CLIENT_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        samesite="lax",
        secure=_settings(request).cookie_secure or request.url.scheme == "https",
    )


def _owner_id(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:32]


def chat_owner(request: Request, response: Response) -> str:
    """Tie chats to the browser that started them, so a session ID alone opens nothing.

    The browser keeps a random token in a cookie. Chats are stored under its hash, so
    the same session ID sent from elsewhere starts an empty chat of its own.
    """
    token = request.cookies.get(CLIENT_COOKIE, "")
    if not CLIENT_TOKEN.fullmatch(token):
        token = secrets.token_urlsafe(32)
        _keep_client(request, response, token, COOKIE_MAX_AGE)
    return _owner_id(token)


def booking_owner(request: Request, response: Response) -> str:
    """The same owner as in the chat, remembered for longer."""
    token = request.cookies.get(CLIENT_COOKIE, "")
    if not CLIENT_TOKEN.fullmatch(token):
        token = secrets.token_urlsafe(32)
    _keep_client(request, response, token, BOOKING_COOKIE_MAX_AGE)
    return _owner_id(token)
