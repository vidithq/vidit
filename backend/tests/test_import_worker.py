"""The worker pass: queue errors stay isolated, fast queues stay unblocked by archive jobs,
hourly reapers run together on the hourly tick, and mentions catch-up runs only when due."""

from __future__ import annotations

import logging
import threading
from datetime import UTC, datetime, timedelta

import pytest

from app.services import worker


class _DummySession:
    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


def _mentions(processed: int):
    """A ``bot.drain_mentions`` stand-in reporting ``processed`` mentions."""
    return lambda _db: worker.bot.BotRunOutcome(mentions_processed=processed)


@pytest.fixture
def idle(monkeypatch):
    """Every collaborator of a pass finds no work; a test overrides the ones it exercises."""
    monkeypatch.setattr(worker.bot, "is_configured", lambda: False)
    monkeypatch.setattr(worker.bluesky_bot, "is_configured", lambda: False)
    monkeypatch.setattr(worker, "reap_expired_uploads", lambda _db: 0)
    monkeypatch.setattr(worker, "reap_password_reset_tokens", lambda _db: {})
    monkeypatch.setattr(worker, "reap_pending_registrations", lambda _db: {})
    monkeypatch.setattr(worker, "drain_notification_emails", lambda _db: 0)
    monkeypatch.setattr(worker.bot, "drain_mentions", _mentions(0))
    monkeypatch.setattr(
        worker.bluesky_bot,
        "drain_mentions",
        lambda _db: worker.bluesky_bot.BlueskyBotRunOutcome(),
    )
    monkeypatch.setattr(worker, "run_archive_jobs", lambda _db, **_kw: 0)


def test_a_failing_notification_drain_leaves_the_rest_of_the_pass(idle, monkeypatch, caplog):
    ran: list[str] = []

    def broken(_db):
        raise RuntimeError("notification queue broke")

    def mentions(_db):
        ran.append("mentions")
        return worker.bot.BotRunOutcome(mentions_processed=2)

    monkeypatch.setattr(worker, "drain_notification_emails", broken)
    monkeypatch.setattr(worker.bot, "drain_mentions", mentions)

    with caplog.at_level(logging.ERROR, logger="app.services.worker"):
        assert worker._drain(reap=False, catch_up=False) == 2

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert ran == ["mentions"]
    assert len(errors) == 1
    assert errors[0].exc_info is not None


def test_the_catch_up_runs_only_when_configured_and_due(idle, monkeypatch):
    pulled: list[str] = []

    def catch_up(_db):
        pulled.append("pulled")
        return worker.bot.BotRunOutcome(mentions_seen=3, queued=2)

    monkeypatch.setattr(worker.bot, "catch_up", catch_up)

    assert worker._drain(reap=True, catch_up=True) == 0
    assert pulled == []

    monkeypatch.setattr(worker.bot, "is_configured", lambda: True)
    monkeypatch.setattr(worker.bot, "catch_up_due", lambda _db: True)
    assert worker._drain(reap=False, catch_up=False) == 0
    assert pulled == []
    assert worker._drain(reap=True, catch_up=True) == 2
    assert pulled == ["pulled"]


def test_a_recent_pull_skips_the_catch_up_unless_forced(idle, monkeypatch):
    pulled: list[str] = []

    def catch_up(_db):
        pulled.append("pulled")
        return worker.bot.BotRunOutcome(mentions_seen=1, queued=1)

    monkeypatch.setattr(worker.bot, "is_configured", lambda: True)
    monkeypatch.setattr(worker.bot, "catch_up_due", lambda _db: False)
    monkeypatch.setattr(worker.bot, "catch_up", catch_up)

    # A restart after today's pull: the start-up check reads no mentions.
    assert worker._drain(reap=True, catch_up=True) == 0
    assert pulled == []
    # ``IMPORT_WORKER_ONCE`` forces one.
    assert worker._drain(reap=True, catch_up=True, force_catch_up=True) == 1
    assert pulled == ["pulled"]


def test_a_failing_catch_up_leaves_the_rest_of_the_pass(idle, monkeypatch, caplog):
    def broken(_db):
        raise RuntimeError("mentions pull failed")

    monkeypatch.setattr(worker.bot, "is_configured", lambda: True)
    monkeypatch.setattr(worker.bot, "catch_up_due", lambda _db: True)
    monkeypatch.setattr(worker.bot, "catch_up", broken)
    monkeypatch.setattr(worker.bot, "drain_mentions", _mentions(1))

    with caplog.at_level(logging.ERROR, logger="app.services.worker"):
        assert worker._drain(reap=True, catch_up=True) == 1

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert errors[0].exc_info is not None


def test_hourly_tick_runs_and_isolates_all_three_reapers(idle, monkeypatch, caplog):
    reaped: list[str] = []

    monkeypatch.setattr(worker.bot, "drain_mentions", _mentions(1))
    monkeypatch.setattr(worker, "reap_expired_uploads", lambda _db: reaped.append("uploads") or 4)
    monkeypatch.setattr(
        worker,
        "reap_password_reset_tokens",
        lambda _db: reaped.append("reset_tokens") or {"expired": 2, "old_consumed": 1},
    )
    monkeypatch.setattr(
        worker,
        "reap_pending_registrations",
        lambda _db: reaped.append("pending_registrations") or {"expired": 3},
    )

    assert worker._drain(reap=False, catch_up=False) == 1
    assert reaped == []
    # Reaped rows are not work handled: the count stays the mentions'.
    assert worker._drain(reap=True, catch_up=True) == 1
    assert reaped == ["uploads", "reset_tokens", "pending_registrations"]

    reaped.clear()

    def broken(_db):
        raise RuntimeError("reaper broke")

    monkeypatch.setattr(worker, "reap_expired_uploads", broken)
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger="app.services.worker"):
        assert worker._drain(reap=True, catch_up=True) == 1

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    assert errors[0].exc_info is not None
    assert reaped == ["reset_tokens", "pending_registrations"]


def test_the_loop_checks_the_catch_up_at_start_hourly_and_at_the_slot_only(idle, monkeypatch):
    checked: list[datetime] = []
    clock = [datetime(2026, 11, 10, 11, 58, 30, tzinfo=UTC)]

    def due(_db):
        checked.append(clock[0])
        return False

    monkeypatch.setattr(worker.bot, "is_configured", lambda: True)
    monkeypatch.setattr(worker.bot, "catch_up_due", due)

    cadence = worker._Cadence(clock[0])
    # One pass every 5 seconds, as an idle worker runs, until 12:01.
    while clock[0] < datetime(2026, 11, 10, 12, 1, tzinfo=UTC):
        reap, catch_up, poll_bluesky = cadence.due(clock[0])
        worker._drain(reap=reap, catch_up=catch_up, poll_bluesky=poll_bluesky)
        cadence.advance(clock[0])
        clock[0] += timedelta(seconds=5)

    assert checked == [
        datetime(2026, 11, 10, 11, 58, 30, tzinfo=UTC),
        datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC),
    ]


def test_the_cadence_reaps_hourly_and_checks_at_the_next_slot():
    start = datetime(2026, 11, 10, 9, 30, tzinfo=UTC)
    cadence = worker._Cadence(start)

    def step(at: datetime) -> tuple[bool, bool, bool]:
        due = cadence.due(at)
        cadence.advance(at)
        return due

    assert step(start) == (True, True, True)
    assert step(start + timedelta(seconds=10)) == (False, False, False)
    assert step(start + timedelta(seconds=30)) == (False, False, True)
    assert step(start + timedelta(minutes=59)) == (False, False, True)
    assert step(start + timedelta(hours=1)) == (True, True, True)
    assert step(start + timedelta(hours=2, minutes=1)) == (True, True, True)
    # 11:59 then 12:00: the slot fires off the hourly tick.
    assert step(datetime(2026, 11, 10, 11, 59, tzinfo=UTC)) == (False, False, True)
    assert step(datetime(2026, 11, 10, 12, 0, tzinfo=UTC)) == (False, True, True)
    assert step(datetime(2026, 11, 10, 12, 0, 5, tzinfo=UTC)) == (False, False, False)


def test_run_worker_once_reaps_forces_the_catch_up_and_drains_archives(idle, monkeypatch):
    reaped: list[str] = []

    monkeypatch.setattr(worker, "reap_expired_uploads", lambda _db: reaped.append("uploads") or 0)
    monkeypatch.setattr(worker.bot, "is_configured", lambda: True)
    monkeypatch.setattr(worker.bot, "catch_up_due", lambda _db: False)
    monkeypatch.setattr(
        worker.bot, "catch_up", lambda _db: worker.bot.BotRunOutcome(mentions_seen=2, queued=2)
    )
    monkeypatch.setattr(worker, "run_archive_jobs", lambda _db, **_kw: 1)

    assert worker.run_worker(once=True) == 3
    assert reaped == ["uploads"]


def test_run_worker_runs_archive_jobs_without_blocking_fast_queues(idle, monkeypatch):
    archive_started = threading.Event()
    release_archive = threading.Event()
    stop = threading.Event()
    fast_passes = {"count": 0}

    def slow_archive(_db, **_kwargs) -> int:
        archive_started.set()
        release_archive.wait(timeout=2.0)
        return 0

    def fast_emails(_db) -> int:
        if archive_started.is_set():
            fast_passes["count"] += 1
            if fast_passes["count"] >= 2:
                stop.set()
                release_archive.set()
        return 1  # stay non-idle so the loop keeps turning without sleeping 5s

    monkeypatch.setattr(worker, "SessionLocal", _DummySession)
    monkeypatch.setattr(worker, "_IDLE_SLEEP_SECONDS", 0.01)
    monkeypatch.setattr(worker, "run_archive_jobs", slow_archive)
    monkeypatch.setattr(worker, "drain_notification_emails", fast_emails)

    worker.run_worker(once=False, stop=stop)

    assert archive_started.is_set()
    assert fast_passes["count"] >= 2


def test_run_worker_does_not_advance_cadence_when_drain_fails(monkeypatch, caplog):
    stop = threading.Event()
    calls: list[tuple[bool, bool, bool]] = []

    def flaky_drain(*, reap: bool, catch_up: bool, poll_bluesky: bool = False) -> int:
        calls.append((reap, catch_up, poll_bluesky))
        if len(calls) == 1:
            raise RuntimeError("db outage")
        stop.set()
        return 0

    monkeypatch.setattr(worker, "SessionLocal", _DummySession)
    monkeypatch.setattr(worker, "_IDLE_SLEEP_SECONDS", 0.001)
    monkeypatch.setattr(worker, "_ERROR_BACKOFF_SECONDS", 0.001)
    monkeypatch.setattr(worker, "run_archive_jobs", lambda _db, **_kw: 0)
    monkeypatch.setattr(worker, "_drain", flaky_drain)

    with caplog.at_level(logging.ERROR, logger="app.services.worker"):
        worker.run_worker(once=False, stop=stop)

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert calls == [(True, True, True), (True, True, True)]
    assert len(errors) == 1
    assert errors[0].exc_info is not None


def test_archive_worker_loop_forwards_stop_event(monkeypatch):
    stop = threading.Event()
    seen_stops: list[threading.Event | None] = []

    def fake_run(_db, *, stop: threading.Event | None = None) -> int:
        seen_stops.append(stop)
        if stop is not None:
            stop.set()
        return 1

    monkeypatch.setattr(worker, "SessionLocal", _DummySession)
    monkeypatch.setattr(worker, "run_archive_jobs", fake_run)

    worker._archive_worker_loop(stop)

    assert seen_stops == [stop]


def test_run_worker_starts_x_stream_thread_when_enabled(idle, monkeypatch):
    stream_started = threading.Event()
    stop = threading.Event()

    def fake_stream(stop_event: threading.Event) -> None:
        stream_started.set()
        stop_event.wait(timeout=2.0)

    def fast_emails(_db) -> int:
        if stream_started.is_set():
            stop.set()
        return 1

    monkeypatch.setattr(worker.settings, "x_stream_enabled", True)
    monkeypatch.setattr(worker.bot, "is_configured", lambda: True)
    monkeypatch.setattr(worker.bot, "catch_up_due", lambda _db: False)
    monkeypatch.setattr(worker.x_stream, "run_stream_loop", fake_stream)
    monkeypatch.setattr(worker, "SessionLocal", _DummySession)
    monkeypatch.setattr(worker, "_IDLE_SLEEP_SECONDS", 0.01)
    monkeypatch.setattr(worker, "drain_notification_emails", fast_emails)

    worker.run_worker(once=False, stop=stop)

    assert stream_started.is_set()
