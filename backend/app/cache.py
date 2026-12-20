"""In-memory TTL+LRU cache. Thread-safe, for single-process deployments (use
Redis across processes)."""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


class TTLCache:
    """TTL cache with LRU eviction and a hard size cap, a defence against
    cache-key flooding (many distinct values of a free-form filter like `author`)."""

    def __init__(self, ttl: float, max_size: int):
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()
        self._ttl = ttl
        self._max_size = max_size

    def get(self, key: str) -> Any | None:
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if time.monotonic() > expires_at:
                del self._store[key]
                return None
            self._store.move_to_end(key)
            return value

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = (time.monotonic() + self._ttl, value)
            while len(self._store) > self._max_size:
                self._store.popitem(last=False)

    def invalidate(self) -> None:
        with self._lock:
            self._store.clear()


@dataclass(frozen=True)
class _Built[T]:
    value: T
    built_at: float
    generation: int


class SnapshotCache[T]:
    """Cache for a value that is costly to build and may be read a few seconds late.

    ``invalidate`` marks every entry stale without dropping it. A stale entry is still served
    while it is younger than ``min_age``, and while another thread rebuilds it. A burst of writes
    costs one build per ``min_age``, and concurrent readers never build the same key twice.
    """

    def __init__(self, min_age: float, max_age: float, max_size: int):
        self._store: OrderedDict[str, _Built[T]] = OrderedDict()
        self._build_locks: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()
        self._generation = 0
        self._min_age = min_age
        self._max_age = max_age
        self._max_size = max_size

    def invalidate(self) -> None:
        with self._lock:
            self._generation += 1

    def get_or_build(self, key: str, build: Callable[[], T]) -> tuple[T, str]:
        """Return the value of ``key`` and how it was served: ``HIT``, ``STALE`` or ``MISS``."""
        with self._lock:
            entry = self._store.get(key)
            if entry is not None:
                self._store.move_to_end(key)
                age = time.monotonic() - entry.built_at
                if entry.generation == self._generation and age < self._max_age:
                    return entry.value, "HIT"
                if age < self._min_age:
                    return entry.value, "STALE"
            build_lock = self._build_locks.setdefault(key, threading.Lock())

        # A reader with nothing to fall back on waits for the thread that builds the key.
        if entry is None:
            build_lock.acquire()
        elif not build_lock.acquire(blocking=False):
            return entry.value, "STALE"
        try:
            with self._lock:
                generation = self._generation
                current = self._store.get(key)
            if current is not None and current is not entry:
                return current.value, "HIT"
            value = build()
            with self._lock:
                self._store[key] = _Built(value, time.monotonic(), generation)
                self._store.move_to_end(key)
                while len(self._store) > self._max_size:
                    evicted, _ = self._store.popitem(last=False)
                    self._build_locks.pop(evicted, None)
            return value, "MISS"
        finally:
            build_lock.release()


@dataclass(frozen=True)
class PointSnapshot:
    """Every map point of one filter set, as two gzip-compressed JSON bodies that list the same
    events in the same order: ``columns`` (``PointColumnsRead``) and ``ids`` (``PointIdsRead``).
    ``version`` names their content."""

    version: str
    columns: bytes
    ids: bytes


points_cache = TTLCache(ttl=60, max_size=512)

# One entry per filter set: a write shows on the map within ``min_age`` seconds. The size cap
# bounds memory, since an entry grows with the catalog.
point_snapshots: SnapshotCache[PointSnapshot] = SnapshotCache(min_age=10, max_age=60, max_size=32)


def invalidate_points() -> None:
    """Drop what the map reads from memory. Every write that changes a map point calls it."""
    points_cache.invalidate()
    point_snapshots.invalidate()
