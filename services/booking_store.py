import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiosqlite

from schemas.booking import Stay
from services.session_store import sqlite_path

QUOTE_TTL = 24 * 3600  # seconds; LiteAPI drops an unused quote long before this
KEEP_AFTER_CHECKOUT_DAYS = 30

COLUMNS = (
    "id, status, prebook_id, stay, claimed_at, provider_id, confirmation_code, "
    "cancellation_fee, refund_amount"
)


@dataclass
class SavedBooking:
    id: str
    status: str  # quoted, pending, confirmed, cancelled or failed
    prebook_id: str
    stay: Stay
    claimed_at: float | None
    provider_id: str | None
    confirmation_code: str | None
    cancellation_fee: str | None
    refund_amount: str | None


def _saved(row) -> SavedBooking:
    booking = SavedBooking(*row)
    booking.stay = Stay.model_validate_json(row[3])
    return booking


class BookingStore:
    """Quotes and bookings per browser. Guest names and emails are never saved here."""

    def __init__(self, conn: aiosqlite.Connection, clock: Callable[[], float] = time.time) -> None:
        self._conn = conn
        self.clock = clock

    async def _write(self, sql: str, values: tuple) -> int:
        cursor = await self._conn.execute(sql, values)
        await self._conn.commit()
        return cursor.rowcount

    async def add_quote(self, quote_id: str, owner: str, prebook_id: str, stay: Stay) -> None:
        await self._purge()
        await self._write(
            "INSERT INTO bookings (id, owner, status, prebook_id, stay, checkout, created_at) "
            "VALUES (?, ?, 'quoted', ?, ?, ?, ?)",
            (
                quote_id,
                owner,
                prebook_id,
                stay.model_dump_json(),
                stay.checkout.isoformat() if stay.checkout else None,
                self.clock(),
            ),
        )

    async def get(self, booking_id: str, owner: str) -> SavedBooking | None:
        async with self._conn.execute(
            f"SELECT {COLUMNS} FROM bookings WHERE id = ? AND owner = ?", (booking_id, owner)
        ) as rows:
            row = await rows.fetchone()
        return _saved(row) if row else None

    async def list(self, owner: str) -> list[SavedBooking]:
        async with self._conn.execute(
            f"SELECT {COLUMNS} FROM bookings WHERE owner = ? AND status != 'quoted' "
            "ORDER BY claimed_at DESC",
            (owner,),
        ) as rows:
            return [_saved(row) async for row in rows]

    async def claim(self, quote_id: str) -> bool:
        """Only one request can win this, also with several server processes."""
        return 1 == await self._write(
            "UPDATE bookings SET status = 'pending', claimed_at = ? "
            "WHERE id = ? AND status = 'quoted'",
            (self.clock(), quote_id),
        )

    async def release(self, booking_id: str) -> None:
        """Nothing was booked, so the same quote may be tried again."""
        await self._write(
            "UPDATE bookings SET status = 'quoted', claimed_at = NULL "
            "WHERE id = ? AND status = 'pending'",
            (booking_id,),
        )

    async def fail(self, booking_id: str) -> None:
        await self._write(
            "UPDATE bookings SET status = 'failed' WHERE id = ? AND status = 'pending'",
            (booking_id,),
        )

    async def record(
        self, booking_id: str, status: str, provider_id: str, confirmation_code: str | None
    ) -> None:
        await self._write(
            "UPDATE bookings SET status = ?, provider_id = ?, confirmation_code = ? "
            "WHERE id = ? AND status = 'pending'",
            (status, provider_id, confirmation_code, booking_id),
        )

    async def cancel(self, booking_id: str, fee: str | None, refund: str | None) -> None:
        await self._write(
            "UPDATE bookings SET status = 'cancelled', cancellation_fee = ?, refund_amount = ? "
            "WHERE id = ? AND status = 'confirmed'",
            (fee, refund, booking_id),
        )

    async def _purge(self) -> None:
        now = self.clock()
        last_day = datetime.fromtimestamp(now, timezone.utc) - timedelta(
            days=KEEP_AFTER_CHECKOUT_DAYS
        )
        await self._write(
            "DELETE FROM bookings WHERE (status = 'quoted' AND created_at < ?) OR checkout < ?",
            (now - QUOTE_TTL, last_day.date().isoformat()),
        )


@asynccontextmanager
async def open_booking_store(database_url: str | None) -> AsyncIterator[BookingStore]:
    """Without a database, bookings are kept in memory until the app stops."""
    path = ":memory:"
    if database_url:
        path = sqlite_path(database_url)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(path) as conn:
        # wait for another server process instead of failing at once
        await conn.execute("PRAGMA busy_timeout = 5000")
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS bookings ("
            "id TEXT PRIMARY KEY, owner TEXT NOT NULL, status TEXT NOT NULL, "
            "prebook_id TEXT NOT NULL, stay TEXT NOT NULL, checkout TEXT, "
            "created_at REAL NOT NULL, claimed_at REAL, provider_id TEXT, "
            "confirmation_code TEXT, cancellation_fee TEXT, refund_amount TEXT)"
        )
        await conn.execute("CREATE INDEX IF NOT EXISTS bookings_owner ON bookings (owner)")
        await conn.commit()
        yield BookingStore(conn)
