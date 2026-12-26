"""The Bluesky bot pipeline: a mention on Bluesky becomes a detection and an in-thread reply.

Orchestrates AT Protocol mention polling, queue draining, reply caps, and reply posting while
reusing the shared extraction and persistence engine (``docs/ingestion.md``).
"""

from __future__ import annotations

import dataclasses
import logging
import re
import uuid
from collections import Counter
from collections.abc import Iterable
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.models.bot_mention import BlueskyBotCursor, BlueskyBotMention, BotMentionOutcome
from app.models.event import ORIGIN_BLUESKY_BOT
from app.models.user import User
from app.services.bluesky_api import (
    BlueskyApiError,
    BlueskyMention,
    BlueskySession,
    create_session,
    fetch_mentions,
    post_reply,
    refresh_session,
)
from app.services.detection import (
    Outcome,
    linked_bluesky_owner,
    persist_detections,
    published_event_ids,
)
from app.services.email_layout import app_url
from app.services.row_locks import claim_retryable_job
from app.services.tweet_ingest import (
    POST_UNREADABLE,
    REFUSAL_MESSAGES,
    TERMS_NOT_ACCEPTED,
    WARNING_MESSAGES,
    ParsedMedia,
    TweetNotAccessible,
    acquire_bluesky_thread,
    fetch_cdn_media,
    parse_at_uri,
)

logger = logging.getLogger(__name__)

# Bluesky post cap is 300 graphemes; ASCII/BMP length is a safe upper bound.
BLUESKY_REPLY_MAX_LEN = 300
_URL_RE = re.compile(r"https?://\S+")

_GESTURE_WINDOW = timedelta(hours=1)
_MAX_ATTEMPTS = 3
STALE_RUNNING_AFTER = timedelta(hours=1)
_ANSWERED_VERDICTS = ("no_detection", "failed")


class BlueskyBotNotConfigured(RuntimeError):
    """The Bluesky bot credentials are absent."""


@dataclass
class BlueskyGestureBudget:
    """Trailing-hour reply ceiling tracker seeded from ``bluesky_bot_mentions``."""

    replies_posted: int = 0
    _replies_by_author: dict[str, int] = dataclasses.field(default_factory=dict)

    @classmethod
    def from_ledger(cls, db: Session) -> BlueskyGestureBudget:
        cutoff = datetime.now(UTC) - _GESTURE_WINDOW
        budget = cls()
        for did, count in (
            db.query(BlueskyBotMention.author_did, func.count())
            .filter(
                BlueskyBotMention.reply_uri.isnot(None),
                BlueskyBotMention.processed_at >= cutoff,
            )
            .group_by(BlueskyBotMention.author_did)
        ):
            budget.replies_posted += count
            budget._replies_by_author[did] = count
        return budget

    def reply_allowed(self, author_did: str) -> bool:
        return (
            self.replies_posted < settings.bot_max_replies_per_hour
            and self._replies_by_author.get(author_did, 0)
            < settings.bot_max_replies_per_author_per_hour
        )

    def note_reply(self, author_did: str) -> None:
        self.replies_posted += 1
        self._replies_by_author[author_did] = self._replies_by_author.get(author_did, 0) + 1


@dataclass
class BlueskyBotRunOutcome:
    """What one Bluesky poll or drain pass did, for worker logging."""

    mentions_seen: int = 0
    queued: int = 0
    mentions_processed: int = 0
    created_event_count: int = 0
    replies_posted: int = 0
    outcomes: Counter[BotMentionOutcome] = dataclasses.field(default_factory=Counter)


# Process-local session cache so 30-second polling does not exhaust Bluesky's
# createSession daily rate limit. Cleared automatically on credential change or 401.
_cached_session: tuple[str, str, BlueskySession] | None = None


def _current_session(*, client: httpx.Client | None) -> BlueskySession:
    global _cached_session
    key = (settings.bluesky_bot_handle.strip(), settings.bluesky_pds_url.strip())
    if _cached_session is not None and _cached_session[:2] == key:
        return _cached_session[2]
    session = create_session(
        identifier=settings.bluesky_bot_handle,
        app_password=settings.bluesky_bot_app_password,
        pds_url=settings.bluesky_pds_url,
        client=client,
    )
    _cached_session = (key[0], key[1], session)
    return session


def _refresh_or_relogin(session: BlueskySession, *, client: httpx.Client | None) -> BlueskySession:
    global _cached_session
    key = (settings.bluesky_bot_handle.strip(), settings.bluesky_pds_url.strip())
    try:
        refreshed = refresh_session(
            session.refresh_jwt,
            pds_url=settings.bluesky_pds_url,
            client=client,
        )
    except BlueskyApiError:
        refreshed = create_session(
            identifier=settings.bluesky_bot_handle,
            app_password=settings.bluesky_bot_app_password,
            pds_url=settings.bluesky_pds_url,
            client=client,
        )
    _cached_session = (key[0], key[1], refreshed)
    return refreshed


def _is_expired_token(exc: BlueskyApiError) -> bool:
    return exc.status_code in (400, 401) and exc.error_code in ("ExpiredToken", "InvalidToken")


def is_configured() -> bool:
    return bool(settings.bluesky_bot_handle.strip() and settings.bluesky_bot_app_password.strip())


def _within_reply_cap(text: str) -> str:
    """Keep a reply within Bluesky's 300-grapheme cap, dropping warning lines before the link."""
    if len(text) <= BLUESKY_REPLY_MAX_LEN:
        return text
    lines = text.split("\n")
    while len("\n".join(lines)) > BLUESKY_REPLY_MAX_LEN:
        for idx in range(len(lines) - 1, -1, -1):
            if lines[idx].startswith("⚠"):
                del lines[idx]
                break
        else:
            break
    candidate = "\n".join(lines)
    if len(candidate) <= BLUESKY_REPLY_MAX_LEN:
        return candidate
    if len(lines) > 1 and _URL_RE.fullmatch(lines[-1]) is not None:
        link_line = lines[-1]
        budget = BLUESKY_REPLY_MAX_LEN - 1 - len(link_line)
        if budget > 0:
            prefix = "\n".join(lines[:-1])[:budget].rstrip()
            return f"{prefix}\n{link_line}" if prefix else link_line
        return link_line[:BLUESKY_REPLY_MAX_LEN]
    return candidate[:BLUESKY_REPLY_MAX_LEN].rstrip()


def compose_reply(
    created_id: str, *, detections: int, warnings: Iterable[str], updated: bool = False
) -> str:
    """The in-thread Bluesky reply for a mention that saved or updated detections."""
    plural = "s" if detections > 1 else ""
    verb = "updated" if updated else "saved"
    raised = set(warnings)
    lines = [f"✅ {detections} draft{plural} {verb}"]
    lines.extend(f"⚠ {message}" for code, message in WARNING_MESSAGES.items() if code in raised)
    lines.append(app_url(f"/events/{created_id}"))
    return _within_reply_cap("\n".join(lines))


def compose_already_published_reply(event_id: str, *, count: int) -> str:
    """In-thread Bluesky reply when a mention deduplicates against an already-published event."""
    head = (
        f"✅ {count} events already published on Vidit"
        if count > 1
        else "✅ Already published on Vidit"
    )
    return _within_reply_cap(f"{head}\n{app_url(f'/events/{event_id}')}")


def compose_failure_reply(reason: str | None = None) -> str:
    """The in-thread Bluesky reply for a linked author whose mention produced nothing."""
    diagnosis = REFUSAL_MESSAGES.get(reason or "")
    warning = f"⚠ {diagnosis}" if diagnosis else "⚠ Unexpected error. Contact the site admins"
    return _within_reply_cap("\n".join(["❌ Nothing saved", warning, app_url("/import#detection")]))


def _post_reply_failsoft(
    mention: BlueskyMention,
    text: str,
    *,
    client: httpx.Client | None,
) -> str | None:
    """Post an in-thread reply when configured; return its AT URI, or ``None`` on failure."""
    if not is_configured():
        return None
    try:
        session = _current_session(client=client)
        try:
            return post_reply(
                session,
                text=text,
                parent_uri=mention.uri,
                parent_cid=mention.cid,
                root_uri=mention.root_uri,
                root_cid=mention.root_cid,
                pds_url=settings.bluesky_pds_url,
                client=client,
            )
        except BlueskyApiError as exc:
            if not _is_expired_token(exc):
                raise
            session = _refresh_or_relogin(session, client=client)
            return post_reply(
                session,
                text=text,
                parent_uri=mention.uri,
                parent_cid=mention.cid,
                root_uri=mention.root_uri,
                root_cid=mention.root_cid,
                pds_url=settings.bluesky_pds_url,
                client=client,
            )
    except BlueskyApiError as exc:
        logger.error("Bluesky bot reply failed for mention %s: %s", mention.uri, exc)
        return None


def _success_reply(assembled: Outcome) -> str:
    written = assembled.created or assembled.updated
    return compose_reply(
        str(written[0]),
        detections=len(written),
        warnings=assembled.warnings,
        updated=not assembled.created,
    )


def _process_mention(
    db: Session,
    mention: BlueskyMention,
    *,
    owner: User | None,
    public_client: httpx.Client | None,
    pds_client: httpx.Client | None,
    reply_allowed: bool,
) -> tuple[BotMentionOutcome, int, str | None, str | None]:
    if owner is not None and owner.needs_terms_acceptance:
        return "no_detection", 0, None, TERMS_NOT_ACCEPTED
    parsed = parse_at_uri(mention.uri)
    if parsed is None:
        return "no_detection", 0, None, POST_UNREADABLE
    repo_did, _, rkey = parsed
    try:
        acquired = acquire_bluesky_thread(repo_did, rkey, client=public_client)
    except TweetNotAccessible:
        return "no_detection", 0, None, POST_UNREADABLE
    resolution = acquired.resolve()
    if owner is None:
        if resolution.detections:
            return "no_account", 0, None, None
        return "no_detection", 0, None, resolution.reason

    def _fetch_media(media_item: ParsedMedia) -> tuple[bytes, str] | None:
        return fetch_cdn_media(media_item, client=public_client)

    assembled = persist_detections(
        db,
        owner=owner,
        resolution=resolution,
        origin=ORIGIN_BLUESKY_BOT,
        fetch_media=_fetch_media,
    )
    if assembled.reason is not None:
        return "no_detection", 0, None, assembled.reason
    reply_uri: str | None = None
    if not assembled.created and not assembled.updated:
        if assembled.failed:
            return "failed", 0, None, None
        published_ids = published_event_ids(db, assembled.skipped)
        if published_ids:
            if reply_allowed:
                reply_uri = _post_reply_failsoft(
                    mention,
                    compose_already_published_reply(
                        str(published_ids[0]), count=len(published_ids)
                    ),
                    client=pds_client,
                )
            else:
                logger.warning(
                    "Bluesky reply budget reached; already-published detection without reply for %s",
                    mention.uri,
                )
        return "skipped", 0, reply_uri, None
    if reply_allowed:
        reply_uri = _post_reply_failsoft(mention, _success_reply(assembled), client=pds_client)
    else:
        logger.warning(
            "Bluesky reply budget reached; detection written without reply for %s", mention.uri
        )
    if assembled.created:
        return "created", len(assembled.created), reply_uri, None
    return "updated", 0, reply_uri, None


def _finish(
    db: Session,
    row_id: uuid.UUID,
    *,
    outcome: BotMentionOutcome,
    created_event_count: int = 0,
    reply_uri: str | None = None,
) -> None:
    row = db.get(BlueskyBotMention, row_id)
    assert row is not None
    row.status = "done"
    row.outcome = outcome
    row.created_event_count = created_event_count
    row.reply_uri = reply_uri
    row.payload = None
    row.processed_at = datetime.now(UTC)
    db.commit()


def enqueue_mentions(
    db: Session, mentions: list[BlueskyMention], *, bot_did: str | None = None
) -> list[BlueskyMention]:
    """Insert each mention as a ``queued`` row unless already present; one commit."""
    kept = [m for m in mentions if bot_did is None or m.author_did != bot_did]
    if not kept:
        return []
    inserted = set(
        db.scalars(
            insert(BlueskyBotMention)
            .values(
                [
                    {
                        "id": uuid.uuid4(),
                        "mention_uri": m.uri,
                        "author_did": m.author_did,
                        "author_handle": m.author_handle,
                        "payload": dataclasses.asdict(m),
                        "status": "queued",
                        "attempt_count": 0,
                        "created_event_count": 0,
                        "created_at": datetime.now(UTC),
                    }
                    for m in kept
                ]
            )
            .on_conflict_do_nothing(index_elements=["mention_uri"])
            .returning(BlueskyBotMention.mention_uri)
        ).all()
    )
    db.commit()
    return [m for m in kept if m.uri in inserted]


def _parse_iso_utc(raw: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _advance_cursor(db: Session, newest_indexed_at: datetime | None, polled_at: datetime) -> None:
    stmt = insert(BlueskyBotCursor).values(
        id=1, newest_indexed_at=newest_indexed_at, polled_at=polled_at
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["id"],
            set_={
                "newest_indexed_at": func.greatest(
                    BlueskyBotCursor.newest_indexed_at, stmt.excluded.newest_indexed_at
                ),
                "polled_at": stmt.excluded.polled_at,
            },
        )
    )
    db.commit()


def poll_mentions(db: Session, *, pds_client: httpx.Client | None = None) -> BlueskyBotRunOutcome:
    """Poll AT Protocol notifications for new mentions of the bot account and queue them."""
    if not is_configured():
        raise BlueskyBotNotConfigured(
            "BLUESKY_BOT_HANDLE and BLUESKY_BOT_APP_PASSWORD must be set to poll Bluesky"
        )
    outcome = BlueskyBotRunOutcome()
    polled_at = datetime.now(UTC)
    cursor_row = db.get(BlueskyBotCursor, 1)
    since_indexed_at = cursor_row.newest_indexed_at if cursor_row is not None else None

    session = _current_session(client=pds_client)
    try:
        mentions = fetch_mentions(
            session,
            since_indexed_at=since_indexed_at,
            pds_url=settings.bluesky_pds_url,
            client=pds_client,
        )
    except BlueskyApiError as exc:
        if not _is_expired_token(exc):
            raise
        session = _refresh_or_relogin(session, client=pds_client)
        mentions = fetch_mentions(
            session,
            since_indexed_at=since_indexed_at,
            pds_url=settings.bluesky_pds_url,
            client=pds_client,
        )

    outcome.mentions_seen = len(mentions)
    fresh = enqueue_mentions(db, mentions, bot_did=session.did)
    outcome.queued = len(fresh)
    parsed_times = [dt for m in mentions if (dt := _parse_iso_utc(m.indexed_at)) is not None]
    newest = max(parsed_times, default=since_indexed_at)
    _advance_cursor(db, newest, polled_at)
    return outcome


def _claim(db: Session) -> BlueskyBotMention | None:
    return claim_retryable_job(
        db,
        BlueskyBotMention,
        timestamp_col=BlueskyBotMention.processed_at,
        stale_after=STALE_RUNNING_AFTER,
        max_attempts=_MAX_ATTEMPTS,
    )


def _mention_from_payload(payload: dict | None) -> BlueskyMention | None:
    try:
        return BlueskyMention(**(payload or {}))
    except TypeError:
        return None


def drain_mentions(
    db: Session,
    *,
    public_client: httpx.Client | None = None,
    pds_client: httpx.Client | None = None,
) -> BlueskyBotRunOutcome:
    """Process every claimable Bluesky mention through the shared engine, oldest first."""
    outcome = BlueskyBotRunOutcome()
    budget = BlueskyGestureBudget.from_ledger(db)
    bot_did = _cached_session[2].did if _cached_session is not None else None
    with ExitStack() as stack:
        pub_client = public_client or stack.enter_context(
            httpx.Client(timeout=20.0, follow_redirects=False)
        )
        write_client = pds_client or stack.enter_context(httpx.Client(timeout=15.0))
        while (row := _claim(db)) is not None:
            row_id = row.id
            mention = _mention_from_payload(row.payload)
            if mention is None:
                logger.warning("Dropping malformed Bluesky mention %s: %r", row_id, row.payload)
                row.status = "failed"
                db.commit()
                continue
            outcome.mentions_processed += 1
            created = 0
            reply_uri: str | None = None
            verdict: BotMentionOutcome
            owner = linked_bluesky_owner(db, did=mention.author_did, handle=mention.author_handle)
            try:
                verdict, created, reply_uri, failure_reason = _process_mention(
                    db,
                    mention,
                    owner=owner,
                    public_client=pub_client,
                    pds_client=write_client,
                    reply_allowed=budget.reply_allowed(mention.author_did),
                )
            except Exception:
                db.rollback()
                logger.exception("Bluesky bot mention %s failed", mention.uri)
                verdict, created, reply_uri = "failed", 0, None
            else:
                if (
                    verdict in _ANSWERED_VERDICTS
                    and owner is not None
                    and (bot_did is None or mention.in_reply_to_did != bot_did)
                    and budget.reply_allowed(mention.author_did)
                ):
                    reply_uri = _post_reply_failsoft(
                        mention,
                        compose_failure_reply(failure_reason),
                        client=write_client,
                    )
            _finish(
                db,
                row_id,
                outcome=verdict,
                created_event_count=created,
                reply_uri=reply_uri,
            )
            outcome.created_event_count += created
            if reply_uri is not None:
                budget.note_reply(mention.author_did)
                outcome.replies_posted += 1
            outcome.outcomes[verdict] += 1
    return outcome
