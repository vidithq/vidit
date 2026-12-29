"""Import worker orchestration: fast-queue loop, isolated archive thread, and hourly reapers."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.services import assist as assist_service
from app.services import bluesky_bot, bot, x_stream
from app.services.archive_jobs import run_once as run_archive_jobs
from app.services.maintenance import reap_password_reset_tokens, reap_report_contacts
from app.services.notification_delivery import drain as drain_notification_emails
from app.services.registration import reap_pending_registrations
from app.services.uploads import reap_expired_uploads

logger = logging.getLogger(__name__)

_IDLE_SLEEP_SECONDS = 5.0
_ERROR_BACKOFF_SECONDS = 15.0
_HOURLY = timedelta(hours=1)
_BLUESKY_POLL_INTERVAL = timedelta(seconds=30)


def _isolated(drain: Callable[[Session], int], db: Session) -> int:
    """Run one queue's ``drain``; an error is logged and the pass goes on."""
    try:
        return drain(db)
    except Exception:
        logger.exception("Worker queue drain failed")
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


def _poll_bluesky(db: Session) -> int:
    if not bluesky_bot.is_configured():
        return 0
    outcome = bluesky_bot.poll_mentions(db)
    if outcome.queued:
        logger.info(
            "Bluesky poll: %d mentions seen, %d queued", outcome.mentions_seen, outcome.queued
        )
    return outcome.queued


def _drain_bluesky_mentions(db: Session) -> int:
    mentions = bluesky_bot.drain_mentions(db)
    if mentions.mentions_processed:
        logger.info(
            "Bluesky drain: %d mentions, %d events created, %d replies posted, outcomes %s",
            mentions.mentions_processed,
            mentions.created_event_count,
            mentions.replies_posted,
            dict(mentions.outcomes),
        )
    return mentions.mentions_processed


def _sync_assist_runs(db: Session) -> int:
    if not assist_service.is_configured():
        return 0
    return assist_service.sync_active_runs(db)


class _Cadence:
    """Which passes reap and which check the catch-up, from the wall clock alone.

    The catch-up check reads the stored pull, so it runs on the hourly tick and
    when the clock passes the next slot, never on every pass. The hourly check
    retries a pull that failed and covers a clock that jumped.
    """

    def __init__(self, now: datetime) -> None:
        self._next_hourly = now
        self._next_slot = now
        self._next_bluesky_poll = now

    def due(self, now: datetime) -> tuple[bool, bool, bool]:
        """Whether this pass reaps, checks X catch-up, and polls Bluesky, without advancing."""
        hourly = now >= self._next_hourly
        slot = now >= self._next_slot
        bluesky_poll = now >= self._next_bluesky_poll
        return hourly, hourly or slot, bluesky_poll

    def advance(self, now: datetime) -> None:
        """Advance schedules whose window was reached at ``now``."""
        if now >= self._next_hourly:
            self._next_hourly = now + _HOURLY
        if now >= self._next_slot:
            self._next_slot = bot.next_catch_up_slot(now)
        if now >= self._next_bluesky_poll:
            self._next_bluesky_poll = now + _BLUESKY_POLL_INTERVAL


def _drain(
    *,
    reap: bool,
    catch_up: bool,
    poll_bluesky: bool = False,
    force_catch_up: bool = False,
    include_archives: bool = False,
) -> int:
    db = SessionLocal()
    try:
        queued = 0
        if reap:
            _isolated(reap_expired_uploads, db)
            _isolated(lambda session: sum(reap_password_reset_tokens(session).values()), db)
            _isolated(reap_report_contacts, db)
            _isolated(lambda session: sum(reap_pending_registrations(session).values()), db)
            _isolated(assist_service.reap_stale_runs, db)
        if catch_up:
            queued += _isolated(lambda session: _catch_up(session, force=force_catch_up), db)
        if poll_bluesky:
            queued += _isolated(_poll_bluesky, db)
        handled = (
            queued
            + _isolated(drain_notification_emails, db)
            + _isolated(_drain_mentions, db)
            + _isolated(_drain_bluesky_mentions, db)
            + _isolated(_sync_assist_runs, db)
        )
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
        except Exception:
            logger.exception("Archive worker loop failed")
            stop.wait(_ERROR_BACKOFF_SECONDS)
            continue
        if handled == 0:
            stop.wait(_IDLE_SLEEP_SECONDS)


def run_worker(*, once: bool = False, stop: threading.Event | None = None) -> int:
    """Run one pass when ``once`` is true, else poll forever with isolated archive execution."""
    if once:
        return _drain(
            reap=True,
            catch_up=True,
            poll_bluesky=True,
            force_catch_up=True,
            include_archives=True,
        )

    stop_event = stop if stop is not None else threading.Event()
    archive_thread = threading.Thread(
        target=_archive_worker_loop,
        args=(stop_event,),
        daemon=True,
        name="archive-import-worker",
    )
    archive_thread.start()
    stream_thread: threading.Thread | None = None
    if settings.x_stream_enabled and bot.is_configured():
        stream_thread = threading.Thread(
            target=x_stream.run_stream_loop,
            args=(stop_event,),
            daemon=True,
            name="x-stream-worker",
        )
        stream_thread.start()
    cadence = _Cadence(datetime.now(UTC))
    try:
        while not stop_event.is_set():
            tick_now = datetime.now(UTC)
            reap, catch_up, poll_bluesky = cadence.due(tick_now)
            # A pass dying outside _isolated (DB outage, session construction) must
            # not kill the service: log, back off, retry without skipping slots.
            try:
                handled = _drain(
                    reap=reap,
                    catch_up=catch_up,
                    poll_bluesky=poll_bluesky,
                )
            except Exception:
                logger.exception("Import worker pass failed")
                stop_event.wait(_ERROR_BACKOFF_SECONDS)
                continue
            cadence.advance(tick_now)
            if handled == 0:
                stop_event.wait(_IDLE_SLEEP_SECONDS)
    finally:
        stop_event.set()
        archive_thread.join(timeout=5)
        if stream_thread is not None:
            stream_thread.join(timeout=5)
    return 0
