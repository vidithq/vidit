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
from collections.abc import Iterable, Sequence
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from urllib.parse import urlencode

import httpx
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import settings
from app.models.assist_run import AssistStatus
from app.models.bot_mention import BotCatchUpCursor, BotMention, BotMentionOutcome
from app.models.event import ORIGIN_X_BOT
from app.models.user import User
from app.schemas.assist import AssistClipRange, AssistRelatedRunRead
from app.services.bot_assist import (
    AssistBotCommand,
    AssistCommandMode,
    format_clip_ranges_summary,
    handle_assist_mention,
    implicit_geolocate_command,
    parse_assist_command,
)
from app.services.detection import (
    Outcome,
    linked_owner,
    linked_x_handles,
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
    acquire_thread,
    fetch_cdn_media,
    record_by_id,
    tags_bot,
)
from app.services.x_api import (
    RECENT_SEARCH_QUERY_MAX_LEN,
    Mention,
    OAuth1Credentials,
    XApiError,
    build_linked_rules,
    fetch_mentions,
    post_reply,
    search_recent_mentions,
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
    survive restarts and span passes. ``no_account`` replies track their own
    ceiling so bursts from unlinked users never spend linked analysts' budget.
    """

    replies_posted: int = 0
    no_account_replies_posted: int = 0
    _replies_by_author: dict[str, int] = dataclasses.field(default_factory=dict)

    @classmethod
    def from_ledger(cls, db: Session) -> GestureBudget:
        """A budget pre-charged with the trailing window's ledgered replies."""
        cutoff = datetime.now(UTC) - _GESTURE_WINDOW
        budget = cls()
        for handle, outcome, count in (
            db.query(BotMention.author_x_handle, BotMention.outcome, func.count())
            .filter(BotMention.reply_post_id.isnot(None), BotMention.processed_at >= cutoff)
            .group_by(BotMention.author_x_handle, BotMention.outcome)
        ):
            if outcome == "no_account":
                budget.no_account_replies_posted += count
            else:
                budget.replies_posted += count
                budget._replies_by_author[handle] = budget._replies_by_author.get(handle, 0) + count
        return budget

    def reply_allowed(self, author_handle: str) -> bool:
        return (
            self.replies_posted < settings.bot_max_replies_per_hour
            and self._replies_by_author.get(author_handle, 0)
            < settings.bot_max_replies_per_author_per_hour
        )

    def no_account_reply_allowed(self) -> bool:
        return self.no_account_replies_posted < settings.bot_max_no_account_replies_per_hour

    def note_reply(self, author_handle: str) -> None:
        self.replies_posted += 1
        self._replies_by_author[author_handle] = self._replies_by_author.get(author_handle, 0) + 1

    def note_no_account_reply(self) -> None:
        self.no_account_replies_posted += 1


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
    """Whether the post ``parent_id`` mentions the bot, or X serves it to nobody.

    One billed post read, only for a reply whose sole ``@ViditBot`` sits
    in X's prefix (:func:`_tag_is_inherited`). A parent X serves to nobody
    (deleted, protected, withheld) answers ``True``: silence beats a spurious
    failure reply on someone else's thread. A read that fails upstream raises,
    so the drain re-queues the mention: an outage says nothing about the tag.
    """
    try:
        parent = record_by_id(parent_id, handle=handle, client=client)
    except TweetNotAccessible:
        return True
    return tags_bot(parent.text, settings.x_bot_handle, inherits_prefix=False)


def _tag_in_prefix_only(mention: Mention) -> bool:
    """Whether the reply's only ``@ViditBot`` sits in X's reply prefix (:func:`tags_bot`).

    The text decides; nothing is read. Only meaningful for a reply.
    """
    return not tags_bot(mention.text, settings.x_bot_handle, inherits_prefix=True)


def _settled_before_queue(mention: Mention) -> bool:
    """Whether the mention needs no processing, decided without a network call.

    True for the bot's own post, for a post whose own text does not mention
    the bot (X API v2 filtered stream and recent search also match
    quote-tweets whose quoted post mentions the bot), and for a reply to the
    bot's post whose only tag sits in X's prefix.
    """
    return (
        mention.author_id == settings.x_bot_user_id
        or (
            bool(settings.x_bot_handle)
            and not tags_bot(mention.text, settings.x_bot_handle, inherits_prefix=False)
        )
        or (
            mention.in_reply_to_user_id == settings.x_bot_user_id
            and mention.in_reply_to_status_id is not None
            and _tag_in_prefix_only(mention)
        )
    )


def _parent_in_ledger(db: Session, parent_id: str) -> bool:
    """Whether ``parent_id`` is already in ``bot_mentions`` (so it carried a bot tag)."""
    if not parent_id.isascii() or not parent_id.isdigit():
        return False
    numeric_id = int(parent_id)
    if numeric_id > 2**63 - 1:
        return False
    return (
        db.query(BotMention.id).filter(BotMention.mention_post_id == numeric_id).first() is not None
    )


def _tag_is_inherited(db: Session, mention: Mention, *, client: httpx.Client | None) -> bool:
    """Whether X wrote this mention's ``@ViditBot`` rather than its author.

    A mention that is not a reply, or whose tag sits past the prefix, is typed
    (:func:`_tag_in_prefix_only`). Otherwise the ledger answers first with zero
    X API reads; if the parent is not ledgered, the parent read decides.

    An inherited tag is ledgered ``inherited`` with no acquisition or reply. A
    parent that mentions no bot leaves the tag typed, so a bare ``@ViditBot``
    under the analyst's own coordinate post still works.
    """
    parent_id = mention.in_reply_to_status_id
    if parent_id is None or not _tag_in_prefix_only(mention):
        return False
    if _parent_in_ledger(db, parent_id):
        return True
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
        f"✅ {detections} draft{plural} {verb}",
        warnings,
        link=app_url(f"/events/{created_id}"),
    )


def compose_already_published_reply(event_id: str, *, count: int, mention_id: str) -> str:
    """In-thread reply when a mention deduplicates against an already-published event."""
    head = (
        f"✅ {count} events already published on Vidit"
        if count > 1
        else "✅ Already published on Vidit"
    )
    # Multiple mentions can point to the same published event, so the mention tail
    # keeps each reply unique against X's duplicate-content 403.
    return _within_reply_cap(f"{head}\n{app_url(f'/events/{event_id}')} (m{mention_id[-5:]})")


_SHOTS_LINK_NOTE_MAX = 400


def _related_assist_warning(related: AssistRelatedRunRead, *, own_run: bool) -> str:
    url = app_url(f"/assist/{related.id}")
    reason = f"different {', '.join(related.differences)}" if related.differences else "same input"
    if own_run:
        if related.status == "succeeded":
            if related.outcome == "place":
                existing = (
                    "You already geolocated this source"
                    if related.mode == "geolocate"
                    else "You already verified a proof on this source"
                )
            elif related.outcome == "area":
                existing = "You already found a search area on this source"
            elif related.outcome == "multiple_locations":
                existing = "You already ran this source (multiple locations found)"
            else:
                existing = "You already ran this source with no exact match"
        else:
            existing = "Your earlier run on this source is still in progress"
    elif related.status == "succeeded":
        if related.outcome == "place":
            existing = (
                f"Already geolocated by {related.author_username}"
                if related.mode == "geolocate"
                else f"Proof already verified by {related.author_username}"
            )
        elif related.outcome == "area":
            existing = f"{related.author_username} already found a search area on this source"
        elif related.outcome == "multiple_locations":
            existing = (
                f"{related.author_username} already ran this source (multiple locations found)"
            )
        else:
            existing = f"{related.author_username} already ran this source with no exact match"
    else:
        existing = f"{related.author_username} already has a run in progress on this source"
    return f"⚠ {existing} ({reason}): {url}"


def compose_assist_reply(
    run_id: str,
    *,
    mode: AssistCommandMode,
    clip_ranges: Sequence[AssistClipRange] = (),
    related: AssistRelatedRunRead | None = None,
    related_own_run: bool = False,
) -> str:
    """Single in-thread reply when an assist run starts from an X mention."""
    label = "Public geolocation run started" if mode == "geolocate" else "Public proof run started"
    summary = format_clip_ranges_summary(clip_ranges)
    head = f"✅ {label} ({summary})" if summary else f"✅ {label}"
    run_url = app_url(f"/assist/{run_id}")
    if related is None:
        return _within_reply_cap(f"{head}\n{run_url}")
    return _within_reply_cap(
        "\n".join(
            [
                head,
                _related_assist_warning(related, own_run=related_own_run),
                f"Your run: {run_url}",
            ]
        )
    )


def compose_assist_reused_reply(
    run_id: str,
    *,
    mode: AssistCommandMode,
    status: AssistStatus | None,
    mention_id: str,
    own_run: bool = False,
    author_username: str | None = None,
    clip_ranges: Sequence[AssistClipRange] = (),
) -> str:
    """Single in-thread reply when an X mention reuses an active or verified assist run."""
    if own_run:
        if status == "succeeded":
            label = (
                "You already geolocated this source"
                if mode == "geolocate"
                else "You already verified this proof"
            )
        else:
            label = (
                "You already have a geolocation run in progress"
                if mode == "geolocate"
                else "You already have a proof run in progress"
            )
    else:
        by_clause = f" by {author_username}" if author_username else ""
        if status == "succeeded":
            label = (
                f"Already geolocated{by_clause}"
                if mode == "geolocate"
                else f"Proof already verified{by_clause}"
            )
        else:
            label = (
                f"Geolocation run already in progress{by_clause}"
                if mode == "geolocate"
                else f"Proof run already in progress{by_clause}"
            )
    summary = format_clip_ranges_summary(clip_ranges)
    head = f"⚠ {label} ({summary})" if summary else f"⚠ {label}"
    # Multiple mentions can point to the same run, so the mention tail avoids X duplicate-content 403s.
    return _within_reply_cap(f"{head}\n{app_url(f'/assist/{run_id}')} (m{mention_id[-5:]})")


def compose_assist_shots_reply(source_url: str, *, command: AssistBotCommand) -> str:
    """In-thread reply when the footage holds several shots: the assist page, prefilled."""
    # Query names mirror `AssistWorkspace` in `frontend/src/app/assist/page.tsx`.
    query: dict[str, str | float] = {"mode": command.mode, "source_url": source_url}
    if command.target is not None:
        query |= {"lat": command.target.lat, "lng": command.target.lng}
    note = command.note.strip()
    if note:
        query["note"] = note[:_SHOTS_LINK_NOTE_MAX]
    return _within_reply_cap(
        f"⚠ Several shots detected: pick the ones to {command.mode}\n"
        f"{app_url(f'/assist?{urlencode(query)}')}"
    )


# Where to go when there is nothing to diagnose.
_ADMIN_CONTACT = "@vidithq"


def _refusal_reply(head: str, warning: str, *, mention_id: str) -> str:
    """The shape of every reply for a tag that led to nothing: ``❌`` status line, one ``⚠``
    line, then the bot guide link.

    The guide link is the same in every reply, so the ``mention_id`` tail makes each reply
    unique (X 403s a repeat) and is greppable in the ledger.
    """
    footer = f"{app_url('/bot')} (m{mention_id[-5:]})"
    return _within_reply_cap("\n".join([f"❌ {head}", f"⚠ {warning}", footer]))


def compose_assist_failure_reply(detail: str, *, mention_id: str) -> str:
    """In-thread reply when a linked author's assist command cannot start."""
    return _refusal_reply("Assist run not started", detail, mention_id=mention_id)


def compose_failure_reply(reason: str | None = None, *, mention_id: str) -> str:
    """The in-thread reply for a linked author whose tag produced nothing."""
    # No code: the write path raised on every detection, which the analyst
    # can't fix, so point them at the maintainers.
    diagnosis = REFUSAL_MESSAGES.get(reason or "")
    return _refusal_reply(
        "Nothing saved",
        diagnosis or f"Unexpected case. Reach out to {_ADMIN_CONTACT}",
        mention_id=mention_id,
    )


def compose_no_account_reply(*, mention_id: str) -> str:
    """The in-thread reply for an author whose handle no Vidit account carries."""
    return _refusal_reply(
        "No Vidit account linked to this handle",
        f"DM {_ADMIN_CONTACT} to ask for one",
        mention_id=mention_id,
    )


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
        # Duplicate-content 403 (e.g. re-processing after a restore) is expected.
        if "duplicate content" in str(exc).lower():
            logger.warning("Bot reply failed for mention %s: %s", mention.tweet_id, exc)
        else:
            logger.error("Bot reply failed for mention %s: %s", mention.tweet_id, exc)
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
    ingest_client: httpx.Client | None,
    x_write_client: httpx.Client | None,
    reply_allowed: bool,
) -> tuple[BotMentionOutcome, int, str | None, str | None]:
    if owner is not None and owner.needs_terms_acceptance:
        return "no_detection", 0, None, TERMS_NOT_ACCEPTED
    assist_cmd = parse_assist_command(
        mention.text, settings.x_bot_handle
    ) or implicit_geolocate_command(mention, bot_user_id=settings.x_bot_user_id)
    if assist_cmd is not None:
        if owner is None:
            return "no_account", 0, None, None
        result = handle_assist_mention(
            db,
            mention=mention,
            command=assist_cmd,
            owner=owner,
            ingest_client=ingest_client,
        )
        if result.run_id is not None:
            reply_text = (
                compose_assist_reused_reply(
                    result.run_id,
                    mode=assist_cmd.mode,
                    status=result.reused_status,
                    mention_id=mention.tweet_id,
                    own_run=result.reused_own_run,
                    author_username=result.reused_author,
                    clip_ranges=result.clip_ranges,
                )
                if result.reused
                else compose_assist_reply(
                    result.run_id,
                    mode=assist_cmd.mode,
                    clip_ranges=result.clip_ranges,
                    related=result.related_run,
                    related_own_run=result.related_own_run,
                )
            )
            reply_id = _reply_within_budget(
                mention,
                reply_text,
                allowed=reply_allowed,
                written="assist run reused" if result.reused else "assist run started",
                client=x_write_client,
            )
            return ("skipped" if result.reused else "created"), 0, reply_id, None
        if result.shots_source_url is not None:
            reply_id = _reply_within_budget(
                mention,
                compose_assist_shots_reply(result.shots_source_url, command=assist_cmd),
                allowed=reply_allowed,
                written="assist shots to pick",
                client=x_write_client,
            )
            return "skipped", 0, reply_id, None
        if result.refusal is not None:
            reply_id = _reply_within_budget(
                mention,
                compose_assist_failure_reply(result.refusal, mention_id=mention.tweet_id),
                allowed=reply_allowed,
                written="assist run refused",
                client=x_write_client,
            )
            return "skipped", 0, reply_id, None
        return "no_account", 0, None, None

    try:
        acquired = acquire_thread(
            mention.tweet_id,
            handle=mention.author_handle,
            client=ingest_client,
            chase=owner is not None,
        )
    except TweetNotAccessible:
        # Deleted, protected, age-restricted or withheld posts (conflict footage
        # is often age-gated). Not an outage: ledger ``no_detection`` so the
        # failure reply answers, instead of ``failed`` and an error log.
        return "no_detection", 0, None, POST_UNREADABLE
    resolution = acquired.resolve()
    if owner is None:
        # The engine runs, writing nothing, so ``no_account`` marks only
        # mentions where a link would have produced a detection.
        if resolution.detections:
            return "no_account", 0, None, None
        return "no_detection", 0, None, resolution.reason

    def _fetch_media(parsed: ParsedMedia) -> tuple[bytes, str] | None:
        return fetch_cdn_media(parsed, client=ingest_client)

    assembled = persist_detections(
        db,
        owner=owner,
        resolution=resolution,
        origin=ORIGIN_X_BOT,
        fetch_media=_fetch_media,
    )
    if assembled.reason is not None:
        return "no_detection", 0, None, assembled.reason
    if not assembled.created and not assembled.updated:
        if assembled.failed:
            return "failed", 0, None, None
        published_ids = published_event_ids(db, assembled.skipped)
        reply_id = (
            _reply_within_budget(
                mention,
                compose_already_published_reply(
                    str(published_ids[0]),
                    count=len(published_ids),
                    mention_id=mention.tweet_id,
                ),
                allowed=reply_allowed,
                written="already-published detection",
                client=x_write_client,
            )
            if published_ids
            else None
        )
        return "skipped", 0, reply_id, None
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


def _no_account_reply_due(db: Session, handle: str) -> bool:
    """Whether a ``no_account`` mention from ``handle`` earns the no-account reply.

    One reply per handle, read from the ledger: X bills each reply, and these replies spend
    the hourly cap that linked analysts share. A handle a deactivated account carries earns
    none.
    """
    if db.query(User.id).filter(User.x_handle == handle.lower()).first() is not None:
        return False
    answered = (
        db.query(BotMention.id)
        .filter(
            func.lower(BotMention.author_x_handle) == handle.lower(),
            BotMention.outcome == "no_account",
            BotMention.reply_post_id.isnot(None),
        )
        .first()
    )
    return answered is None


# Verdicts that earn a linked author a failure reply: ``no_detection`` (named by
# code) and ``failed`` (the unexpected case). ``created`` / ``updated`` post the
# success reply, and ``skipped`` is a dedup, not a failure.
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
    ingest_client: httpx.Client | None,
    x_write_client: httpx.Client | None,
    budget: GestureBudget,
    outcome: BotRunOutcome,
) -> BotMentionOutcome:
    """Run one claimed mention through the pipeline and response model, and land its row.

    A processing exception logs its traceback and lands ``failed`` so the drain moves on.
    """
    created: int = 0
    reply_id: str | None = None
    verdict: BotMentionOutcome
    if _tag_is_inherited(db, mention, client=ingest_client):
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
                ingest_client=ingest_client,
                x_write_client=x_write_client,
                reply_allowed=budget.reply_allowed(mention.author_handle),
            )
        except Exception:
            db.rollback()
            logger.exception("Bot mention %s failed", mention.tweet_id)
            verdict, created, reply_id = "failed", 0, None
        else:
            text: str | None = None
            can_reply = False
            if verdict in _ANSWERED_VERDICTS and owner is not None:
                text = compose_failure_reply(failure_reason, mention_id=mention.tweet_id)
                can_reply = budget.reply_allowed(mention.author_handle)
            elif verdict == "no_account" and _no_account_reply_due(db, mention.author_handle):
                text = compose_no_account_reply(mention_id=mention.tweet_id)
                can_reply = budget.no_account_reply_allowed()
            if (
                text is not None
                and mention.in_reply_to_user_id != settings.x_bot_user_id
                and can_reply
            ):
                # The ``in_reply_to_user_id`` guard breaks the loop where a courtesy
                # answer to the bot's own reply (which auto-mentions it) earns another.
                reply_id = _post_reply_failsoft(mention, text, client=x_write_client)
    _finish(db, row_id, outcome=verdict, created_event_count=created, reply_post_id=reply_id)
    outcome.created_event_count += created
    if reply_id is not None:
        if verdict == "no_account":
            budget.note_no_account_reply()
        else:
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


def _fetch_linked_catch_up(
    db: Session,
    *,
    since_id: int | None,
    x_read_client: httpx.Client | None,
) -> list[Mention]:
    """Pull mentions from linked accounts via recent search so viral threads stay unbilled."""
    queries = build_linked_rules(
        settings.x_bot_handle,
        linked_x_handles(db),
        max_len=RECENT_SEARCH_QUERY_MAX_LEN,
    )
    if not queries:
        return []
    by_id: dict[str, Mention] = {}
    since_str = str(since_id) if since_id is not None else None
    for query in queries:
        for mention in search_recent_mentions(
            query=query,
            bearer_token=settings.x_bot_bearer_token,
            since_id=since_str,
            client=x_read_client,
        ):
            by_id.setdefault(mention.tweet_id, mention)
    return sorted(by_id.values(), key=lambda m: int(m.tweet_id))


def catch_up(db: Session, *, x_read_client: httpx.Client | None = None) -> BotRunOutcome:
    """Pull missed mentions since the stored cursor and queue the new ones: the net
    behind the webhook or filtered stream, run by the worker once a day at :data:`CATCH_UP_SLOT`.

    When ``X_STREAM_ENABLED`` is true, pulls only linked accounts through recent search
    (never ``/users/:id/mentions``) so viral threads muted on the stream are not re-billed.
    """
    if not is_configured():
        raise BotNotConfigured("X_BOT_BEARER_TOKEN and X_BOT_USER_ID must be set to run the bot")
    outcome = BotRunOutcome()
    pulled_at = datetime.now(UTC)
    since_id = _since_id(db)
    if settings.x_stream_enabled:
        mentions = _fetch_linked_catch_up(db, since_id=since_id, x_read_client=x_read_client)
    else:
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
    if settings.x_webhook_enabled and not settings.x_stream_enabled:
        for mention in fresh:
            logger.warning("webhook gap: mention %s arrived via the catch-up", mention.tweet_id)
    elif settings.x_stream_enabled:
        for mention in fresh:
            logger.warning("stream gap: mention %s arrived via linked catch-up", mention.tweet_id)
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
    ingest_client: httpx.Client | None = None,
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
        ingest_client = ingest_client or stack.enter_context(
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
                    ingest_client=ingest_client,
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
