"""The @ViditBot pipeline: a tag on X becomes a detection and a reply (``docs/ingestion.md``).

This module is orchestration: the X API, the reply, the queue, the budget and the drain; the
grammar lives in the shared engine. The reply is the only gesture: a like would signal
nothing the reply does not.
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
from datetime import UTC, datetime, time, timedelta

import httpx
import sentry_sdk
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.models.bot_mention import BotCatchUpCursor, BotMention, BotMentionOutcome
from app.models.user import User
from app.services.detection import Outcome, linked_owner, open_request, persist_detections
from app.services.email_layout import app_url
from app.services.row_locks import claim_retryable_job
from app.services.tweet_ingest import (
    COORDS_MISSING,
    POST_UNREADABLE,
    REFUSAL_MESSAGES,
    WARNING_MESSAGES,
    ParsedMedia,
    TweetImportError,
    TweetNotAccessible,
    acquire_thread,
    fetch_cdn_media,
    record_by_id,
    tags_bot,
)
from app.services.x_api import (
    Mention,
    OAuth1Credentials,
    XApiError,
    fetch_mentions,
    post_reply,
)

logger = logging.getLogger(__name__)

# X's post length cap, in X's weighted units: an over-long reply 403s the billed
# create call. Checked by :func:`_within_reply_cap`.
REPLY_MAX_WEIGHTED_LEN = 280


# Code-point ranges X weighs as 1; everything else weighs 2 (CJK, emoji, and
# the symbol block of the composer glyphs).
_WEIGHT_ONE_RANGES = ((0x0000, 0x10FF), (0x2000, 0x200D), (0x2010, 0x201F), (0x2032, 0x2037))

# ``twitter-text`` v3 ``transformedURLLength``: X weighs every URL as 23
# characters regardless of its actual length.
_TCO_URL_WEIGHTED_LEN = 23
_URL_RE = re.compile(r"https?://\S+")


def _char_weight(ch: str) -> int:
    code = ord(ch)
    return 1 if any(lo <= code <= hi for lo, hi in _WEIGHT_ONE_RANGES) else 2


def reply_weighted_len(text: str) -> int:
    """X's weighted character count for a composed reply."""
    total = 0
    pos = 0
    for match in _URL_RE.finditer(text):
        total += sum(_char_weight(ch) for ch in text[pos : match.start()])
        total += _TCO_URL_WEIGHTED_LEN
        pos = match.end()
    total += sum(_char_weight(ch) for ch in text[pos:])
    return total


def _truncate_preserving_urls(text: str, limit: int) -> str:
    """Truncate ``text`` to ``limit`` weighted characters without splitting a URL."""
    if limit <= 0:
        return ""
    kept: list[str] = []
    spent = 0
    pos = 0
    for match in _URL_RE.finditer(text):
        for ch in text[pos : match.start()]:
            weight = _char_weight(ch)
            if spent + weight > limit:
                return "".join(kept)
            kept.append(ch)
            spent += weight
        if spent + _TCO_URL_WEIGHTED_LEN > limit:
            return "".join(kept)
        kept.append(match.group(0))
        spent += _TCO_URL_WEIGHTED_LEN
        pos = match.end()
    for ch in text[pos:]:
        weight = _char_weight(ch)
        if spent + weight > limit:
            break
        kept.append(ch)
        spent += weight
    return "".join(kept)


def _within_reply_cap(text: str) -> str:
    """Return a composed reply, truncated to the cap if it outgrew it.

    Inputs are this module's own literals, so overflow means a code change
    slipped past the length tests. This is the backstop against X's billed
    over-length 403; the warning names the composer to shorten.
    """
    weighted = reply_weighted_len(text)
    if weighted <= REPLY_MAX_WEIGHTED_LEN:
        return text
    logger.warning(
        "Composed reply weighs %d, cap is %d; truncating: %r",
        weighted,
        REPLY_MAX_WEIGHTED_LEN,
        text,
    )
    lines = text.split("\n")
    while reply_weighted_len("\n".join(lines)) > REPLY_MAX_WEIGHTED_LEN:
        for idx in range(len(lines) - 1, -1, -1):
            if lines[idx].startswith("⚠"):
                del lines[idx]
                break
        else:
            break
    candidate = "\n".join(lines)
    if reply_weighted_len(candidate) <= REPLY_MAX_WEIGHTED_LEN:
        return candidate
    if len(lines) > 1 and _URL_RE.fullmatch(lines[-1]) is not None:
        link_line = lines[-1]
        prefix = _truncate_preserving_urls(
            "\n".join(lines[:-1]), REPLY_MAX_WEIGHTED_LEN - 1 - _TCO_URL_WEIGHTED_LEN
        )
        return f"{prefix}\n{link_line}" if prefix else link_line
    return _truncate_preserving_urls(candidate, REPLY_MAX_WEIGHTED_LEN)


# Trailing window for the billed-reply ceilings (``settings.bot_max_replies_per_hour``
# and ``bot_max_replies_per_author_per_hour``); wall-clock, read from the ledger.
_GESTURE_WINDOW = timedelta(hours=1)

# The time of day the worker pulls the mentions timeline behind the webhook (:func:`catch_up`).
CATCH_UP_SLOT = time(12, tzinfo=UTC)

# With no stored cursor, the pull starts one day behind the table's newest
# mention, in snowflake id space (timestamp above bit 22): the webhook feeds the
# table too, so starting at its max would skip a mention it dropped before a
# newer one it delivered.
_FALLBACK_LOOKBACK = int(timedelta(days=1).total_seconds() * 1000) << 22

# Attempts per mention before it lands ``failed`` (poison-pill guard, like the
# archive jobs). Separate from the outcome ``failed``, which means the pipeline
# ran and raised.
_MAX_ATTEMPTS = 3

# A claimed mention left ``running`` this long belongs to a worker that died; the
# drain claims it again.
STALE_RUNNING_AFTER = timedelta(hours=1)


class BotNotConfigured(RuntimeError):
    """The mentions-read credentials are absent."""


@dataclass
class GestureBudget:
    """Windowed spend tracker for billed replies.

    Seeded from the ledger's trailing hour (:meth:`from_ledger`), so caps
    survive restarts and span passes.
    """

    replies_posted: int = 0
    _replies_by_author: dict[str, int] = dataclasses.field(default_factory=dict)

    @classmethod
    def from_ledger(cls, db: Session) -> GestureBudget:
        """A budget pre-charged with the trailing window's ledgered replies."""
        cutoff = datetime.now(UTC) - _GESTURE_WINDOW
        budget = cls()
        for handle, count in (
            db.query(BotMention.author_x_handle, func.count())
            .filter(BotMention.reply_post_id.isnot(None), BotMention.processed_at >= cutoff)
            .group_by(BotMention.author_x_handle)
        ):
            budget.replies_posted += count
            budget._replies_by_author[handle] = count
        return budget

    def reply_allowed(self, author_handle: str) -> bool:
        return (
            self.replies_posted < settings.bot_max_replies_per_hour
            and self._replies_by_author.get(author_handle, 0)
            < settings.bot_max_replies_per_author_per_hour
        )

    def note_reply(self, author_handle: str) -> None:
        self.replies_posted += 1
        self._replies_by_author[author_handle] = self._replies_by_author.get(author_handle, 0) + 1


@dataclass
class BotRunOutcome:
    """What one catch-up or drain did, for the worker's log line."""

    # Mentions the catch-up pulled, and those it inserted into the queue.
    mentions_seen: int = 0
    queued: int = 0
    # Mentions the drain ran through the pipeline.
    mentions_processed: int = 0
    created_event_count: int = 0
    replies_posted: int = 0
    outcomes: Counter[BotMentionOutcome] = dataclasses.field(default_factory=Counter)


def _parent_carries_tag(parent_id: str, handle: str, *, client: httpx.Client | None) -> bool:
    """Whether the post ``parent_id`` mentions the bot, or cannot be read.

    One free syndication read, only for a reply whose sole ``@ViditBot`` sits
    in X's prefix (:func:`_tag_is_inherited`). An unreadable parent (deleted,
    protected, withheld) answers ``True``: silence beats a spurious failure
    reply on someone else's thread.
    """
    try:
        parent = record_by_id(parent_id, handle=handle, client=client)
    except TweetImportError:
        return True
    return tags_bot(parent.text, settings.x_bot_handle, inherits_prefix=False)


def _tag_in_prefix_only(mention: Mention) -> bool:
    """Whether the reply's only ``@ViditBot`` sits in X's reply prefix (:func:`tags_bot`).

    The text decides; nothing is read. Only meaningful for a reply.
    """
    return not tags_bot(mention.text, settings.x_bot_handle, inherits_prefix=True)


def _settled_before_queue(mention: Mention) -> bool:
    """Whether the mention needs no processing, decided without a network call.

    True for the bot's own post, and for a reply to the bot's post whose only
    tag sits in X's prefix: the bot's post carried the analyst's handle, never
    a typed tag, so the tag is inherited without reading the parent.
    """
    return mention.author_id == settings.x_bot_user_id or (
        mention.in_reply_to_user_id == settings.x_bot_user_id
        and mention.in_reply_to_status_id is not None
        and _tag_in_prefix_only(mention)
    )


def _tag_is_inherited(mention: Mention, *, client: httpx.Client | None) -> bool:
    """Whether X wrote this mention's ``@ViditBot`` rather than its author.

    A mention that is not a reply, or whose tag sits past the prefix, is typed
    (:func:`_tag_in_prefix_only`). Otherwise the parent decides: if it mentions
    the bot, the tag was inherited.

    An inherited tag is ledgered ``inherited`` with no acquisition or reply. A
    parent that mentions no bot leaves the tag typed, so a bare ``@ViditBot``
    under the analyst's own coordinate post still works.
    """
    parent_id = mention.in_reply_to_status_id
    if parent_id is None or not _tag_in_prefix_only(mention):
        return False
    return _parent_carries_tag(parent_id, mention.author_handle, client=client)


def _reply(header: str, warnings: Iterable[str], *, link: str) -> str:
    """The success reply's shape: header, one warning line each, link."""
    raised = set(warnings)
    lines = [header]
    lines.extend(f"⚠ {message}" for code, message in WARNING_MESSAGES.items() if code in raised)
    lines.append(link)
    return _within_reply_cap("\n".join(lines))


def compose_reply(
    created_id: str, *, detections: int, warnings: Iterable[str], updated: bool = False
) -> str:
    """The in-thread reply for a mention that wrote its detections.

    Links the first written event page. X bills every reply to a post that
    tagged the bot as a summoned reply at one rate with or without a URL, and
    the URL keeps each reply unique against X's duplicate-content 403.
    """
    plural = "s" if detections > 1 else ""
    verb = "updated" if updated else "saved"
    return _reply(
        f"✅ {detections} detection{plural} {verb}",
        warnings,
        link=app_url(f"/events/{created_id}"),
    )


def compose_request_reply(event_id: str, *, warnings: Iterable[str]) -> str:
    """The in-thread reply for a mention that opened a request.

    Links the request page (``/requests/{id}``) and stays unique via the URL.
    """
    return _reply(
        "✅ Geolocation request opened",
        warnings,
        link=app_url(f"/requests/{event_id}"),
    )


# Where to go when there is nothing to diagnose.
_ADMIN_CONTACT = "@vidithq"


def compose_failure_reply(reason: str | None = None, *, mention_id: str) -> str:
    """The in-thread reply for a linked author whose tag produced nothing.

    The ``mention_id`` tail makes each reply unique (X 403s a repeat) and is greppable in the
    ledger.
    """
    head = "❌ Nothing saved"
    ref = f" (m{mention_id[-5:]})"
    diagnosis = REFUSAL_MESSAGES.get(reason or "")
    # No code: the write path raised on every detection, which the analyst
    # can't fix, so point them at the maintainers.
    warning = f"⚠ {diagnosis}" if diagnosis else f"⚠ Unexpected case. Reach out to {_ADMIN_CONTACT}"
    return _within_reply_cap("\n".join([head, warning, f"Guide in bio{ref}"]))


def bot_credentials() -> OAuth1Credentials:
    """The bot account's OAuth 1.0a user context, read from settings."""
    return OAuth1Credentials(
        consumer_key=settings.x_api_consumer_key,
        consumer_secret=settings.x_api_consumer_secret,
        access_token=settings.x_bot_access_token,
        access_token_secret=settings.x_bot_access_token_secret,
    )


def _post_reply_failsoft(mention: Mention, text: str, *, client: httpx.Client | None) -> str | None:
    """Post the reply if write credentials are set; ``None`` otherwise or on failure.

    The detection is already durable, so a lost reply never fails the mention.
    """
    if not settings.x_api_consumer_key:
        return None
    try:
        return post_reply(
            text=text,
            in_reply_to_tweet_id=mention.tweet_id,
            credentials=bot_credentials(),
            client=client,
        )
    except XApiError as exc:
        logger.warning("Bot reply failed for mention %s: %s", mention.tweet_id, exc)
        # Duplicate-content 403 (e.g. re-processing after a restore) is expected.
        if "duplicate content" not in str(exc).lower():
            sentry_sdk.capture_exception(exc)
        return None


def _reply_within_budget(
    mention: Mention, text: str, *, allowed: bool, written: str, client: httpx.Client | None
) -> str | None:
    """Post the success reply when the budget allows it, else log what landed unanswered."""
    if allowed:
        return _post_reply_failsoft(mention, text, client=client)
    logger.warning(
        "Reply budget reached; %s without reply for mention %s", written, mention.tweet_id
    )
    return None


def _process_mention(
    db: Session,
    mention: Mention,
    *,
    owner: User | None,
    syndication_client: httpx.Client | None,
    x_write_client: httpx.Client | None,
    reply_allowed: bool,
) -> tuple[BotMentionOutcome, int, str | None, str | None]:
    try:
        acquired = acquire_thread(
            mention.tweet_id,
            handle=mention.author_handle,
            client=syndication_client,
        )
    except TweetNotAccessible:
        # Deleted, protected, age-restricted or withheld posts (conflict footage
        # is often age-gated). Not an outage: ledger ``no_detection`` so the
        # failure reply answers, instead of ``failed`` + a false Sentry alert.
        return "no_detection", 0, None, POST_UNREADABLE
    # Only the bot asks for the engine's request-draft exit.
    resolution = acquired.resolve(with_requests=True)
    if owner is None:
        # The engine runs, writing nothing, so ``no_account`` marks only
        # mentions where a link would have produced a detection or request.
        if resolution.detections or resolution.requests:
            return "no_account", 0, None, None
        return "no_detection", 0, None, resolution.reason

    def _fetch_media(parsed: ParsedMedia) -> tuple[bytes, str] | None:
        return fetch_cdn_media(parsed, client=syndication_client)

    assembled = persist_detections(
        db,
        owner=owner,
        resolution=resolution,
        via="bot",
        fetch_media=_fetch_media,
    )
    if assembled.reason == COORDS_MISSING and resolution.requests:
        # Footage and a source but no coordinate: open a request. A draft that
        # writes nothing falls through to the failure reply below.
        opened = open_request(
            db,
            owner=owner,
            draft=resolution.requests[0],
            fetch_media=_fetch_media,
        )
        if opened is not None and opened.created is not None:
            # Same budget as a detection's reply; a second allowance would
            # exceed the cap the ledger reads back.
            request_reply_id = _reply_within_budget(
                mention,
                compose_request_reply(str(opened.created), warnings=opened.warnings),
                allowed=reply_allowed,
                written="request opened",
                client=x_write_client,
            )
            return "requested", 0, request_reply_id, None
        if opened is not None and opened.existing is not None:
            # The analyst already holds a row for it; silent like other dedups.
            return "skipped", 0, None, None
        if opened is not None and opened.refusal is not None:
            # Name the footage refusal (size cap, unreadable bytes), or "no
            # coordinate" would send the analyst after the wrong fix.
            return "no_detection", 0, None, opened.refusal
    if assembled.reason is not None:
        if assembled.reason == COORDS_MISSING and resolution.request_reason is not None:
            # Source but no footage: "attach the clip" rather than "add the
            # coordinate". Other coordinate-less threads keep ``coords_missing``.
            return "no_detection", 0, None, resolution.request_reason
        return "no_detection", 0, None, assembled.reason
    if not assembled.created and not assembled.updated:
        # ``skipped`` is dedup; a persist that raised on every detection is
        # ``failed``, which stays on the operator's retry path (delete the row).
        return ("failed" if assembled.failed else "skipped"), 0, None, None
    reply_id = _reply_within_budget(
        mention,
        _success_reply(assembled),
        allowed=reply_allowed,
        written="detection written",
        client=x_write_client,
    )
    if assembled.created:
        return "created", len(assembled.created), reply_id, None
    # An edited, already-imported post: the newer parse landed on the open
    # detection, which earns the success reply and its own verdict.
    return "updated", 0, reply_id, None


def _success_reply(assembled: Outcome) -> str:
    """The composed success reply for one mention's outcome.

    The link targets the first row written, created before updated; the
    ``several_coordinates`` warning covers multi-row threads.
    """
    written = assembled.created or assembled.updated
    return compose_reply(
        str(written[0]),
        detections=len(written),
        warnings=assembled.warnings,
        updated=not assembled.created,
    )


# Verdicts that earn a linked author a failure reply: ``no_detection`` (named by
# code) and ``failed`` (the unexpected case). ``created`` / ``updated`` post the
# success reply, ``requested`` posts its own inside the pipeline, and
# ``skipped`` is a dedup, not a failure.
_ANSWERED_VERDICTS = ("no_detection", "failed")


def _finish(
    db: Session,
    row_id: uuid.UUID,
    *,
    outcome: BotMentionOutcome,
    created_event_count: int = 0,
    reply_post_id: str | None = None,
) -> None:
    """Land a processed mention ``done`` with its outcome, and clear its payload."""
    row = db.get(BotMention, row_id)
    assert row is not None  # the claim committed it; nothing deletes a running row
    row.status = "done"
    row.outcome = outcome
    row.created_event_count = created_event_count
    row.reply_post_id = int(reply_post_id) if reply_post_id is not None else None
    row.payload = None
    row.processed_at = datetime.now(UTC)
    db.commit()


def _process_claimed(
    db: Session,
    row_id: uuid.UUID,
    mention: Mention,
    *,
    syndication_client: httpx.Client | None,
    x_write_client: httpx.Client | None,
    budget: GestureBudget,
    outcome: BotRunOutcome,
) -> BotMentionOutcome:
    """Run one claimed mention through the pipeline and response model, and land its row.

    A processing exception lands ``failed`` (captured to Sentry) so the drain moves on.
    """
    created: int = 0
    reply_id: str | None = None
    verdict: BotMentionOutcome
    if _tag_is_inherited(mention, client=syndication_client):
        # Unanswered, since a failure reply would refuse a tag nobody made.
        verdict = "inherited"
    else:
        # The one handle-to-account read: the detections' owner and the failure-reply gate.
        owner = linked_owner(db, mention.author_handle)
        try:
            verdict, created, reply_id, failure_reason = _process_mention(
                db,
                mention,
                owner=owner,
                syndication_client=syndication_client,
                x_write_client=x_write_client,
                reply_allowed=budget.reply_allowed(mention.author_handle),
            )
        except Exception as exc:
            db.rollback()
            logger.exception("Bot mention %s failed", mention.tweet_id)
            sentry_sdk.capture_exception(exc)
            verdict, created, reply_id = "failed", 0, None
        else:
            if (
                verdict in _ANSWERED_VERDICTS
                and owner is not None
                and mention.in_reply_to_user_id != settings.x_bot_user_id
                and budget.reply_allowed(mention.author_handle)
            ):
                # The ``in_reply_to_user_id`` guard breaks the loop where a courtesy
                # answer to the bot's own reply (which auto-mentions it) earns another.
                reply_id = _post_reply_failsoft(
                    mention,
                    compose_failure_reply(failure_reason, mention_id=mention.tweet_id),
                    client=x_write_client,
                )
    _finish(db, row_id, outcome=verdict, created_event_count=created, reply_post_id=reply_id)
    outcome.created_event_count += created
    if reply_id is not None:
        budget.note_reply(mention.author_handle)
        outcome.replies_posted += 1
    outcome.outcomes[verdict] += 1
    return verdict


def _since_id(db: Session) -> int | None:
    """The stored cursor, else one interval behind the table's newest mention."""
    cursor = db.get(BotCatchUpCursor, 1)
    if cursor is not None and cursor.newest_post_id is not None:
        return cursor.newest_post_id
    latest = db.query(func.max(BotMention.mention_post_id)).scalar()
    return max(int(latest) - _FALLBACK_LOOKBACK, 1) if latest is not None else None


def _advance_cursor(db: Session, newest_post_id: int | None, pulled_at: datetime) -> None:
    stmt = insert(BotCatchUpCursor).values(id=1, newest_post_id=newest_post_id, pulled_at=pulled_at)
    # GREATEST keeps the cursor monotonic when two workers pull concurrently.
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["id"],
            set_={
                "newest_post_id": func.greatest(
                    BotCatchUpCursor.newest_post_id, stmt.excluded.newest_post_id
                ),
                "pulled_at": stmt.excluded.pulled_at,
            },
        )
    )
    db.commit()


def _latest_catch_up_slot(now: datetime) -> datetime:
    slot = datetime.combine(now.astimezone(UTC).date(), CATCH_UP_SLOT)
    return slot if now >= slot else slot - timedelta(days=1)


def next_catch_up_slot(now: datetime) -> datetime:
    """The first :data:`CATCH_UP_SLOT` strictly after ``now``."""
    return _latest_catch_up_slot(now) + timedelta(days=1)


def catch_up_due(db: Session, *, now: datetime | None = None) -> bool:
    """Whether no pull is stored, or the last one started before the latest
    :data:`CATCH_UP_SLOT` at or before ``now``."""
    cursor = db.get(BotCatchUpCursor, 1)
    latest = _latest_catch_up_slot(now if now is not None else datetime.now(UTC))
    return cursor is None or cursor.pulled_at < latest


def is_configured() -> bool:
    return bool(settings.x_bot_bearer_token and settings.x_bot_user_id)


def enqueue_mentions(db: Session, mentions: list[Mention]) -> list[Mention]:
    """Insert each mention as a ``queued`` row unless its post is already in the table; one
    commit. Returns the mentions inserted.

    Shared by the webhook, which must answer X fast, and the catch-up. A mention
    :func:`_settled_before_queue` writes no row. ``ON CONFLICT DO NOTHING`` makes a
    redelivery, or a mention both paths saw, a no-op.
    """
    kept = [m for m in mentions if not _settled_before_queue(m)]
    if len(kept) < len(mentions):
        logger.info("Dropped %d mentions settled before the queue", len(mentions) - len(kept))
    mentions = kept
    if not mentions:
        return []
    inserted = set(
        db.scalars(
            insert(BotMention)
            .values(
                [
                    {
                        "id": uuid.uuid4(),
                        "mention_post_id": int(m.tweet_id),
                        "author_x_handle": m.author_handle,
                        "payload": dataclasses.asdict(m),
                        "status": "queued",
                        "attempt_count": 0,
                        "created_event_count": 0,
                        "created_at": datetime.now(UTC),
                    }
                    for m in mentions
                ]
            )
            .on_conflict_do_nothing(index_elements=["mention_post_id"])
            .returning(BotMention.mention_post_id)
        ).all()
    )
    db.commit()
    return [m for m in mentions if int(m.tweet_id) in inserted]


def catch_up(db: Session, *, x_read_client: httpx.Client | None = None) -> BotRunOutcome:
    """Pull the mentions timeline since the stored cursor and queue the new ones: the net
    behind the webhook, run by the worker once a day at :data:`CATCH_UP_SLOT`.

    The cursor advances to the newest mention returned once the enqueue has committed, so a
    pull that fails reads the same mentions again. While the webhook is live
    (``X_WEBHOOK_ENABLED``) a mention this pull queues fresh means the webhook missed it, so
    a Sentry message fires (the gap detector).
    """
    if not is_configured():
        raise BotNotConfigured("X_BOT_BEARER_TOKEN and X_BOT_USER_ID must be set to run the bot")
    outcome = BotRunOutcome()
    pulled_at = datetime.now(UTC)
    since_id = _since_id(db)
    mentions = fetch_mentions(
        user_id=settings.x_bot_user_id,
        bearer_token=settings.x_bot_bearer_token,
        since_id=str(since_id) if since_id is not None else None,
        client=x_read_client,
    )
    outcome.mentions_seen = len(mentions)
    fresh = enqueue_mentions(db, mentions)
    outcome.queued = len(fresh)
    _advance_cursor(db, max((int(m.tweet_id) for m in mentions), default=since_id), pulled_at)
    if settings.x_webhook_enabled:
        for mention in fresh:
            message = f"webhook gap: mention {mention.tweet_id} arrived via the catch-up"
            logger.warning(message)
            sentry_sdk.capture_message(message, level="warning")
    return outcome


def _claim(db: Session) -> BotMention | None:
    """Claim the oldest claimable mention, or ``None`` when drained."""
    return claim_retryable_job(
        db,
        BotMention,
        timestamp_col=BotMention.processed_at,
        stale_after=STALE_RUNNING_AFTER,
        max_attempts=_MAX_ATTEMPTS,
    )


def _mention_from_payload(payload: dict | None) -> Mention | None:
    """The mention :func:`enqueue_mentions` stored with ``dataclasses.asdict``, or ``None``."""
    try:
        return Mention(**(payload or {}))
    except TypeError:
        return None


def drain_mentions(
    db: Session,
    *,
    syndication_client: httpx.Client | None = None,
    x_write_client: httpx.Client | None = None,
) -> BotRunOutcome:
    """Process every claimable mention through the pipeline, oldest first.

    Called by the import worker between archive drains. A pipeline exception
    lands the mention ``done`` with the outcome ``failed``. Any other exception
    re-queues the claimed row (bounded by the attempt budget) and propagates so
    the worker backs off.
    """
    outcome = BotRunOutcome()
    budget = GestureBudget.from_ledger(db)
    with ExitStack() as stack:
        syn_client = syndication_client or stack.enter_context(
            httpx.Client(timeout=20.0, follow_redirects=False)
        )
        write_client = x_write_client or stack.enter_context(httpx.Client(timeout=15.0))
        while (row := _claim(db)) is not None:
            row_id = row.id
            mention = _mention_from_payload(row.payload)
            if mention is None:
                logger.warning("Dropping malformed mention %s: %r", row_id, row.payload)
                row.status = "failed"
                db.commit()
                continue
            outcome.mentions_processed += 1
            try:
                _process_claimed(
                    db,
                    row_id,
                    mention,
                    syndication_client=syn_client,
                    x_write_client=write_client,
                    budget=budget,
                    outcome=outcome,
                )
            except Exception:
                db.rollback()
                fresh = db.get(BotMention, row_id)
                if fresh is not None:
                    fresh.status = "queued"
                    db.commit()
                raise
    return outcome
