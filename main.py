import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from api.router import api_router
from api.v1.plan import test_router
from core.config import Settings, get_settings
from core.exceptions import register_exception_handlers
from core.logging import configure_logging
from core.security import RateLimiter
from services.booking_service import BookingService
from services.booking_store import open_booking_store
from services.chat_service import ChatService, build_chat_service
from services.place_recommendations import GeoapifyPlanService, build_plan_service
from services.session_store import open_sqlite_store, sqlite_path

logger = logging.getLogger(__name__)


def create_app(
    chat_service: ChatService | None = None,
    plan_service: GeoapifyPlanService | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    use_database = chat_service is None and bool(settings.database_url)
    if use_database:
        sqlite_path(settings.database_url)  # a wrong URL should stop the app here, not mid-chat

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not settings.api_access_key:
            logger.warning("API_ACCESS_KEY is not set, so anyone who can reach this API can use it.")
        if not use_database:
            if chat_service is None:
                logger.warning("DATABASE_URL is not set, so chats and bookings are lost when the app restarts.")
            async with open_booking_store(None) as bookings:
                app.state.booking_service = BookingService(bookings)
                yield
            return
        ttl = settings.chat_ttl_days * 24 * 3600
        async with (
            open_sqlite_store(settings.database_url, ttl) as store,
            open_booking_store(settings.database_url) as bookings,
        ):
            app.state.chat_service = build_chat_service(settings, store)
            app.state.booking_service = BookingService(bookings)
            yield

    app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)
    app.state.settings = settings
    app.state.rate_limiter = RateLimiter()
    if not use_database:
        app.state.chat_service = chat_service or build_chat_service(settings)
    app.state.plan_service = plan_service or build_plan_service(settings)
    app.include_router(api_router)
    if settings.enable_test_endpoints:
        app.include_router(test_router)
    register_exception_handlers(app)
    return app


app = create_app()
