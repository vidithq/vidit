"""``SnapshotCache``: one build per key, a stale value served instead of a second build."""

from __future__ import annotations

import threading

from app.cache import SnapshotCache


def _counter():
    calls = []

    def build() -> int:
        calls.append(None)
        return len(calls)

    return build, calls


def test_a_value_is_built_once_and_then_hit():
    cache: SnapshotCache[int] = SnapshotCache(min_age=0, max_age=60, max_size=4)
    build, calls = _counter()

    assert cache.get_or_build("k", build) == (1, "MISS")
    assert cache.get_or_build("k", build) == (1, "HIT")
    assert len(calls) == 1


def test_an_invalidated_value_is_rebuilt_once_past_its_minimum_age():
    cache: SnapshotCache[int] = SnapshotCache(min_age=0, max_age=60, max_size=4)
    build, _ = _counter()
    cache.get_or_build("k", build)

    cache.invalidate()

    assert cache.get_or_build("k", build) == (2, "MISS")
    assert cache.get_or_build("k", build) == (2, "HIT")


def test_an_invalidated_value_is_served_stale_within_its_minimum_age():
    cache: SnapshotCache[int] = SnapshotCache(min_age=60, max_age=120, max_size=4)
    build, calls = _counter()
    cache.get_or_build("k", build)

    cache.invalidate()

    assert cache.get_or_build("k", build) == (1, "STALE")
    assert len(calls) == 1


def test_a_value_past_its_maximum_age_is_rebuilt_without_a_write():
    cache: SnapshotCache[int] = SnapshotCache(min_age=0, max_age=0, max_size=4)
    build, _ = _counter()
    cache.get_or_build("k", build)

    assert cache.get_or_build("k", build) == (2, "MISS")


def test_the_least_recently_read_key_is_evicted_past_the_size_cap():
    cache: SnapshotCache[int] = SnapshotCache(min_age=0, max_age=60, max_size=2)
    build, calls = _counter()
    cache.get_or_build("a", build)
    cache.get_or_build("b", build)
    cache.get_or_build("a", build)

    cache.get_or_build("c", build)

    assert cache.get_or_build("a", build)[1] == "HIT"
    assert cache.get_or_build("b", build)[1] == "MISS"
    assert len(calls) == 4


def _slow_build(started: threading.Event, release: threading.Event, value: int):
    def build() -> int:
        started.set()
        assert release.wait(timeout=5)
        return value

    return build


def test_readers_of_a_key_under_its_first_build_wait_for_it():
    cache: SnapshotCache[int] = SnapshotCache(min_age=0, max_age=60, max_size=4)
    started, release = threading.Event(), threading.Event()
    builder = threading.Thread(
        target=cache.get_or_build, args=("k", _slow_build(started, release, 7))
    )
    builder.start()
    assert started.wait(timeout=5)

    results: list[tuple[int, str]] = []
    second_build, second_calls = _counter()
    reader = threading.Thread(target=lambda: results.append(cache.get_or_build("k", second_build)))
    reader.start()
    release.set()
    builder.join(timeout=5)
    reader.join(timeout=5)

    assert results == [(7, "HIT")]
    assert second_calls == []


def test_readers_of_a_key_under_rebuild_get_the_stale_value():
    cache: SnapshotCache[int] = SnapshotCache(min_age=0, max_age=60, max_size=4)
    cache.get_or_build("k", lambda: 1)
    cache.invalidate()
    started, release = threading.Event(), threading.Event()
    builder = threading.Thread(
        target=cache.get_or_build, args=("k", _slow_build(started, release, 2))
    )
    builder.start()
    assert started.wait(timeout=5)

    assert cache.get_or_build("k", lambda: 3) == (1, "STALE")

    release.set()
    builder.join(timeout=5)
    assert cache.get_or_build("k", lambda: 3) == (2, "HIT")
