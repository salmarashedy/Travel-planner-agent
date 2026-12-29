import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import Any


class TTLCache:
    """Small in-memory cache: entries expire, and the oldest goes when it is full."""

    def __init__(self, ttl: float, max_size: int = 500, clock: Callable[[], float] = time.monotonic):
        self.ttl = ttl
        self.max_size = max_size
        self._clock = clock
        self._items: OrderedDict[Hashable, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()  # hotel lookups run in threads

    def get(self, key: Hashable) -> Any | None:
        with self._lock:
            entry = self._items.get(key)
            if entry is None:
                return None
            expires, value = entry
            if expires <= self._clock():
                del self._items[key]
                return None
            return value

    def set(self, key: Hashable, value: Any) -> None:
        with self._lock:
            self._items.pop(key, None)
            self._items[key] = (self._clock() + self.ttl, value)
            while len(self._items) > self.max_size:
                self._items.popitem(last=False)

    def discard_if(self, matches: Callable[[Any], bool]) -> None:
        with self._lock:
            for key in [k for k, (_, value) in self._items.items() if matches(value)]:
                del self._items[key]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
