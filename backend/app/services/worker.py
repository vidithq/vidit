"""Import worker orchestration: fast-queue loop, isolated archive thread, and hourly reapers."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import sentry_sdk
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.services import bot
from app.services.archive_jobs import run_once as run_archive_jobs
from app.services.maintenance import reap_password_reset_tokens
from app.services.notification_delivery import drain as drain_notification_emails
from app.services.registration import reap_pending_registrations
from app.services.uploads import reap_expired_uploads

logger = logging.getLogger(__name__)

_IDLE_SLEEP_SECONDS = 5.0
_ERROR_BACKOFF_SECONDS = 15.0
_HOURLY = timedelta(hours=1)


def _isolated(drain: Callable[[Session], int], db: Session) -> int:
    """Run one queue's ``drain``; an error is captured and the pass goes on."""
    try:
        return drain(db)
    except Exception:  # noqa: BLE001
        sentry_sdk.capture_exception()
        db.rollback()
        return 0


def _catch_up(db: Session, *, force: bool) -> int:
    """Queue the mentions the webhook missed when a pull is due, or ``force``d."""
    if not bot.is_configured() or not (force or bot.catch_up_due(db)):
        return 0
    outcome = bot.catch_up(db)
    logger.info("Bot catch-up: %d mentions seen, %d queued", outcome.mentions_seen, outcome.queued)
    return outcome.queued


def _drain_mentions(db: Session) -> int:
    mentions = bot.drain_mentions(db)
    if mentions.mentions_processed:
        logger.info(
            "Bot drain: %d mentions, %d events created, %d replies posted, outcomes %s",
            mentions.mentions_processed,
            mentions.created_event_count,
            mentions.replies_posted,
            dict(mentions.outcomes),
        )
    return mentions.mentions_processed


class _Cadence:
    """Which passes reap and which check the catch-up, from the wall clock alone.

    The catch-up check reads the stored pull, so it runs on the hourly tick and
    when the clock passes the next slot, never on every pass. The hourly check
    retries a pull that failed and covers a clock that jumped.
    """

    def __init__(self, now: datetime) -> None:
        self._next_hourly = now
        self._next_slot = now

    def due(self, now: datetime) -> tuple[bool, bool]:
        """Whether this pass reaps, and whether it checks the catch-up, without advancing."""
        hourly = now >= self._next_hourly
        slot = now >= self._next_slot
        return hourly, hourly or slot

    def advance(self, now: datetime) -> None:
        """Advance schedules whose window was reached at ``now``."""
        if now >= self._next_hourly:
            self._next_hourly = now + _HOURLY
        if now >= self._next_slot:
            self._next_slot = bot.next_catch_up_slot(now)


def _drain(
    *,
    reap: bool,
    catch_up: bool,
    force_catch_up: bool = False,
    include_archives: bool = False,
) -> int:
    db = SessionLocal()
    try:
        queued = 0
        if reap:
            _isolated(reap_expired_uploads, db)
            _isolated(lambda session: sum(reap_password_reset_tokens(session).values()), db)
            _isolated(lambda session: sum(reap_pending_registrations(session).values()), db)
        if catch_up:
            queued = _isolated(lambda session: _catch_up(session, force=force_catch_up), db)
        handled = queued + _isolated(drain_notification_emails, db) + _isolated(_drain_mentions, db)
        if include_archives:
            handled += _isolated(run_archive_jobs, db)
        return handled
    finally:
        db.close()


def _drain_archives(stop: threading.Event | None = None) -> int:
    db = SessionLocal()
    try:
        return run_archive_jobs(db, stop=stop)
    finally:
        db.close()


def _archive_worker_loop(stop: threading.Event) -> None:
    """Drain multi-minute archive imports on a dedicated session and thread."""
    while not stop.is_set():
        try:
            handled = _drain_archives(stop)
        except Exception:  # noqa: BLE001
            sentry_sdk.capture_exception()
            stop.wait(_ERROR_BACKOFF_SECONDS)
            continue
        if handled == 0:
            stop.wait(_IDLE_SLEEP_SECONDS)


def run_worker(*, once: bool = False, stop: threading.Event | None = None) -> int:
    """Run one pass when ``once`` is true, else poll forever with isolated archive execution."""
    if once:
        return _drain(reap=True, catch_up=True, force_catch_up=True, include_archives=True)

    stop_event = stop if stop is not None else threading.Event()
    archive_thread = threading.Thread(
        target=_archive_worker_loop,
        args=(stop_event,),
        daemon=True,
        name="archive-import-worker",
    )
    archive_thread.start()
    cadence = _Cadence(datetime.now(UTC))
    try:
        while not stop_event.is_set():
            tick_now = datetime.now(UTC)
            reap, catch_up = cadence.due(tick_now)
            # A pass dying outside _isolated (DB outage, session construction) must
            # not kill the service: capture, back off, retry without skipping slots.
            try:
                handled = _drain(reap=reap, catch_up=catch_up)
            except Exception:  # noqa: BLE001
                sentry_sdk.capture_exception()
                stop_event.wait(_ERROR_BACKOFF_SECONDS)
                continue
            cadence.advance(tick_now)
            if handled == 0:
                stop_event.wait(_IDLE_SLEEP_SECONDS)
    finally:
        stop_event.set()
        archive_thread.join(timeout=5)
    return 0
