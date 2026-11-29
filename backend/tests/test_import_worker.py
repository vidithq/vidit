"""The worker pass: queue errors stay isolated, fast queues stay unblocked by archive jobs,
hourly reapers run together on the hourly tick, and mentions catch-up runs only when due."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

from app.services import worker


def test_a_failing_notification_drain_leaves_the_rest_of_the_pass(monkeypatch):
    captured: list[BaseException | None] = []
    ran: list[str] = []

    def broken(_db):
        raise RuntimeError("notification queue broke")

    def mentions(_db):
        ran.append("mentions")
        return 2

    monkeypatch.setattr(worker, "drain_notification_emails", broken)
    monkeypatch.setattr(worker, "_drain_mentions", mentions)
    monkeypatch.setattr(worker.sentry_sdk, "capture_exception", lambda: captured.append(None))

    assert worker._drain(reap=False, catch_up=False) == 2
    assert ran == ["mentions"]
    assert len(captured) == 1


def test_the_catch_up_runs_only_when_configured_and_due(monkeypatch):
    pulled: list[str] = []

    def catch_up(_db):
        pulled.append("pulled")
        return worker.bot.BotRunOutcome(mentions_seen=3, queued=2)

    monkeypatch.setattr(worker.bot, "catch_up", catch_up)
    monkeypatch.setattr(worker, "drain_notification_emails", lambda _db: 0)
    monkeypatch.setattr(worker, "_drain_mentions", lambda _db: 0)

    monkeypatch.setattr(worker.bot, "is_configured", lambda: False)
    assert worker._drain(reap=True, catch_up=True) == 0
    assert pulled == []

    monkeypatch.setattr(worker.bot, "is_configured", lambda: True)
    monkeypatch.setattr(worker.bot, "catch_up_due", lambda _db: True)
    assert worker._drain(reap=False, catch_up=False) == 0
    assert pulled == []
    assert worker._drain(reap=True, catch_up=True) == 2
    assert pulled == ["pulled"]


def test_a_recent_pull_skips_the_catch_up_unless_forced(monkeypatch):
    pulled: list[str] = []

    def catch_up(_db):
        pulled.append("pulled")
        return worker.bot.BotRunOutcome(mentions_seen=1, queued=1)

    monkeypatch.setattr(worker.bot, "is_configured", lambda: True)
    monkeypatch.setattr(worker.bot, "catch_up_due", lambda _db: False)
    monkeypatch.setattr(worker.bot, "catch_up", catch_up)
    monkeypatch.setattr(worker, "drain_notification_emails", lambda _db: 0)
    monkeypatch.setattr(worker, "_drain_mentions", lambda _db: 0)

    # A restart after today's pull: the start-up check reads no mentions.
    assert worker._drain(reap=True, catch_up=True) == 0
    assert pulled == []
    # ``IMPORT_WORKER_ONCE`` forces one.
    assert worker._drain(reap=True, catch_up=True, force_catch_up=True) == 1
    assert pulled == ["pulled"]


def test_a_failing_catch_up_leaves_the_rest_of_the_pass(monkeypatch):
    captured: list[BaseException | None] = []

    def broken(_db):
        raise RuntimeError("mentions pull failed")

    monkeypatch.setattr(worker.bot, "is_configured", lambda: True)
    monkeypatch.setattr(worker.bot, "catch_up_due", lambda _db: True)
    monkeypatch.setattr(worker.bot, "catch_up", broken)
    monkeypatch.setattr(worker, "drain_notification_emails", lambda _db: 0)
    monkeypatch.setattr(worker, "_drain_mentions", lambda _db: 1)
    monkeypatch.setattr(worker.sentry_sdk, "capture_exception", lambda: captured.append(None))

    assert worker._drain(reap=True, catch_up=True) == 1
    assert len(captured) == 1


def test_hourly_tick_runs_and_isolates_all_three_reapers(monkeypatch):
    reaped: list[str] = []
    captured: list[BaseException | None] = []

    monkeypatch.setattr(worker.bot, "is_configured", lambda: False)
    monkeypatch.setattr(worker, "drain_notification_emails", lambda _db: 0)
    monkeypatch.setattr(worker, "_drain_mentions", lambda _db: 1)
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
    monkeypatch.setattr(worker.sentry_sdk, "capture_exception", lambda: captured.append(None))

    assert worker._drain(reap=False, catch_up=False) == 1
    assert reaped == []
    # Reaped rows are not work handled: the count stays the mentions'.
    assert worker._drain(reap=True, catch_up=True) == 1
    assert reaped == ["uploads", "reset_tokens", "pending_registrations"]

    reaped.clear()

    def broken(_db):
        raise RuntimeError("reaper broke")

    monkeypatch.setattr(worker, "reap_expired_uploads", broken)
    assert worker._drain(reap=True, catch_up=True) == 1
    assert len(captured) == 1
    assert reaped == ["reset_tokens", "pending_registrations"]


def test_the_loop_checks_the_catch_up_at_start_hourly_and_at_the_slot_only(monkeypatch):
    checked: list[datetime] = []
    clock = [datetime(2026, 11, 10, 11, 58, 30, tzinfo=UTC)]

    def due(_db):
        checked.append(clock[0])
        return False

    monkeypatch.setattr(worker.bot, "is_configured", lambda: True)
    monkeypatch.setattr(worker.bot, "catch_up_due", due)
    monkeypatch.setattr(worker, "reap_expired_uploads", lambda _db: 0)
    monkeypatch.setattr(worker, "reap_password_reset_tokens", lambda _db: {})
    monkeypatch.setattr(worker, "reap_pending_registrations", lambda _db: {})
    monkeypatch.setattr(worker, "drain_notification_emails", lambda _db: 0)
    monkeypatch.setattr(worker, "_drain_mentions", lambda _db: 0)

    cadence = worker._Cadence(clock[0])
    # One pass every 5 seconds, as an idle worker runs, until 12:01.
    while clock[0] < datetime(2026, 11, 10, 12, 1, tzinfo=UTC):
        reap, catch_up = cadence.due(clock[0])
        worker._drain(reap=reap, catch_up=catch_up)
        cadence.advance(clock[0])
        clock[0] += timedelta(seconds=5)

    assert checked == [
        datetime(2026, 11, 10, 11, 58, 30, tzinfo=UTC),
        datetime(2026, 11, 10, 12, 0, 0, tzinfo=UTC),
    ]


def test_the_cadence_reaps_hourly_and_checks_at_the_next_slot():
    start = datetime(2026, 11, 10, 9, 30, tzinfo=UTC)
    cadence = worker._Cadence(start)

    def step(at: datetime) -> tuple[bool, bool]:
        due = cadence.due(at)
        cadence.advance(at)
        return due

    assert step(start) == (True, True)
    assert step(start + timedelta(minutes=59)) == (False, False)
    assert step(start + timedelta(hours=1)) == (True, True)
    assert step(start + timedelta(hours=2, minutes=1)) == (True, True)
    # 11:59 then 12:00: the slot fires off the hourly tick.
    assert step(datetime(2026, 11, 10, 11, 59, tzinfo=UTC)) == (False, False)
    assert step(datetime(2026, 11, 10, 12, 0, tzinfo=UTC)) == (False, True)
    assert step(datetime(2026, 11, 10, 12, 0, 5, tzinfo=UTC)) == (False, False)


def test_run_worker_once_includes_archives(monkeypatch):
    seen: dict[str, object] = {}

    def fake_drain(**kwargs):
        seen.update(kwargs)
        return 3

    monkeypatch.setattr(worker, "_drain", fake_drain)
    assert worker.run_worker(once=True) == 3
    assert seen == {
        "reap": True,
        "catch_up": True,
        "force_catch_up": True,
        "include_archives": True,
    }


def test_run_worker_runs_archive_jobs_without_blocking_fast_queues(monkeypatch):
    class _DummySession:
        def rollback(self) -> None:
            pass

        def close(self) -> None:
            pass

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
    monkeypatch.setattr(worker, "reap_expired_uploads", lambda _db: 0)
    monkeypatch.setattr(worker, "reap_password_reset_tokens", lambda _db: {})
    monkeypatch.setattr(worker, "reap_pending_registrations", lambda _db: {})
    monkeypatch.setattr(worker.bot, "is_configured", lambda: False)
    monkeypatch.setattr(worker, "drain_notification_emails", fast_emails)
    monkeypatch.setattr(worker, "_drain_mentions", lambda _db: 0)

    worker.run_worker(once=False, stop=stop)

    assert archive_started.is_set()
    assert fast_passes["count"] >= 2


def test_run_worker_does_not_advance_cadence_when_drain_fails(monkeypatch):
    class _DummySession:
        def rollback(self) -> None:
            pass

        def close(self) -> None:
            pass

    stop = threading.Event()
    calls: list[tuple[bool, bool]] = []

    def flaky_drain(*, reap: bool, catch_up: bool) -> int:
        calls.append((reap, catch_up))
        if len(calls) == 1:
            raise RuntimeError("db outage")
        stop.set()
        return 0

    monkeypatch.setattr(worker, "SessionLocal", _DummySession)
    monkeypatch.setattr(worker, "_IDLE_SLEEP_SECONDS", 0.001)
    monkeypatch.setattr(worker, "_ERROR_BACKOFF_SECONDS", 0.001)
    monkeypatch.setattr(worker, "run_archive_jobs", lambda _db, **_kw: 0)
    monkeypatch.setattr(worker, "_drain", flaky_drain)
    monkeypatch.setattr(worker.sentry_sdk, "capture_exception", lambda: None)

    worker.run_worker(once=False, stop=stop)

    assert calls == [(True, True), (True, True)]


def test_archive_worker_loop_forwards_stop_event(monkeypatch):
    class _DummySession:
        def close(self) -> None:
            pass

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
