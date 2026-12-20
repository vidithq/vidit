"""Geolocation assist commands invoked through X mentions (`@ViditBot geolocate` / `prove`, or
a bare tag under another author's post)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Literal

import httpx
from sqlalchemy.orm import Session

from app.errors import AssistProviderError, CodedError
from app.models.user import User
from app.schemas.assist import ASSIST_CONTEXT_MAX_LENGTH, AssistRunCreate, AssistTarget
from app.services import assist as assist_service
from app.services import assist_client
from app.services import uploads as uploads_service
from app.services.tweet_ingest import (
    POST_TEXT_MAX,
    ParsedMedia,
    TweetNotAccessible,
    TweetRecord,
    fetch_cdn_media,
    named_post_texts,
    record_by_id,
)
from app.services.tweet_ingest.extract import is_mentions_only, scan_coords
from app.services.tweet_ingest.records import SourceLink, SourcePost, expand_shortlinks
from app.services.tweet_ingest.urls import canonical_tweet_url, x_status_posted_at
from app.services.x_api import Mention

logger = logging.getLogger(__name__)

AssistCommandMode = Literal["geolocate", "prove"]

_LEADING_MENTIONS_RE = re.compile(r"^(?:@[A-Za-z0-9_]+\s+)*")
_TITLE_MAX = 120


@dataclass(frozen=True)
class AssistBotCommand:
    """Parsed `@ViditBot geolocate` or `@ViditBot prove` instruction."""

    mode: AssistCommandMode
    note: str
    target: AssistTarget | None = None
    missing_target: bool = False


@dataclass(frozen=True)
class AssistMentionResult:
    """What an assist command led to. All empty: the author has no linked account."""

    run_id: str | None = None
    refusal: str | None = None
    shots_source_url: str | None = None
    """The footage post, when its video holds several shots and no run started."""


@dataclass(frozen=True)
class _SourcePostCandidate:
    source_url: str
    handle: str
    text: str
    media: tuple[ParsedMedia, ...]
    external_sources: tuple[SourceLink, ...] = ()
    quoted_status_id: str | None = None


def parse_assist_command(text: str, bot_handle: str) -> AssistBotCommand | None:
    """Parse a leading `geolocate` or `prove` command after `@bot_handle` mentions."""
    bot_re = re.compile(
        rf"(?<![A-Za-z0-9_])@{re.escape(bot_handle)}(?![A-Za-z0-9_])",
        re.IGNORECASE,
    )
    if not bot_re.search(text):
        return None

    # Strip leading reply-prefix mentions and any inline bot handle mention.
    body = _LEADING_MENTIONS_RE.sub("", text.strip())
    body = bot_re.sub(" ", body).strip()
    if not body:
        return None

    parts = body.split(None, 1)
    keyword = parts[0].lower().rstrip(":,;")
    if keyword not in ("geolocate", "prove"):
        return None

    rest = parts[1].strip() if len(parts) > 1 else ""
    if keyword == "geolocate":
        return AssistBotCommand(mode="geolocate", note=rest)

    scan = scan_coords(rest)
    if not scan.coords:
        return AssistBotCommand(mode="prove", note=rest, target=None, missing_target=True)
    first = scan.coords[0]
    return AssistBotCommand(
        mode="prove",
        note=rest,
        target=AssistTarget(lat=first.lat, lng=first.lng),
        missing_target=False,
    )


def implicit_geolocate_command(mention: Mention, *, bot_user_id: str) -> AssistBotCommand | None:
    """``geolocate`` for a bare tag typed in a reply to another author's post, else ``None``.

    The detection engine never reads another author's parent, so such a tag can import
    nothing: it asks about the footage above it. Any text beyond mentions keeps the tag in
    the engine (a typed sentence must not spend a run), and ``prove`` stays explicit. Off
    while assist is not configured, so the engine answers as it does without assist.
    """
    if mention.in_reply_to_status_id is None or mention.in_reply_to_user_id in (
        None,
        mention.author_id,
        bot_user_id,
    ):
        return None
    if not is_mentions_only(mention.text) or not assist_service.is_configured():
        return None
    return AssistBotCommand(mode="geolocate", note="")


def _candidate_from_record(rec: TweetRecord) -> _SourcePostCandidate:
    handle = rec.handle or "i"
    return _SourcePostCandidate(
        source_url=canonical_tweet_url(rec.tweet_id, handle),
        handle=rec.handle,
        text=rec.text,
        media=tuple(rec.media),
        external_sources=tuple(rec.external_sources),
        quoted_status_id=rec.quoted_status_id,
    )


def _candidate_from_source_post(post: SourcePost) -> _SourcePostCandidate:
    return _SourcePostCandidate(
        source_url=post.url,
        handle=post.author or "",
        text=post.text,
        media=tuple(post.media),
        external_sources=tuple(post.external_sources),
        quoted_status_id=post.quoted_status_id,
    )


def _pick_source_media(media: tuple[ParsedMedia, ...]) -> ParsedMedia | None:
    for item in media:
        if item.kind == "video":
            return item
    for item in media:
        if item.kind == "image":
            return item
    return None


def _resolve_source_post(
    mention: Mention, *, client: httpx.Client | None
) -> _SourcePostCandidate | None:
    """Resolve the post carrying footage: quoted post, parent post (any author), or mention post."""
    mention_rec = record_by_id(mention.tweet_id, handle=mention.author_handle, client=client)

    # 1. Quoted post on the mention itself.
    if mention_rec.quoted is not None and _pick_source_media(tuple(mention_rec.quoted.media)):
        return _candidate_from_source_post(mention_rec.quoted)
    if mention_rec.quoted_status_id is not None:
        try:
            quoted_rec = record_by_id(mention_rec.quoted_status_id, handle="", client=client)
        except TweetNotAccessible:
            quoted_rec = None
        if quoted_rec is not None and _pick_source_media(tuple(quoted_rec.media)):
            return _candidate_from_record(quoted_rec)

    # 2. Direct parent post (third-party authors allowed in assist mode).
    parent_id = mention_rec.in_reply_to_status_id or mention.in_reply_to_status_id
    if parent_id is not None:
        try:
            parent_rec = record_by_id(parent_id, handle="", client=client)
        except TweetNotAccessible:
            parent_rec = None
        if parent_rec is not None:
            if _pick_source_media(tuple(parent_rec.media)):
                return _candidate_from_record(parent_rec)
            if parent_rec.quoted is not None and _pick_source_media(tuple(parent_rec.quoted.media)):
                return _candidate_from_source_post(parent_rec.quoted)
            if parent_rec.quoted_status_id is not None:
                try:
                    parent_quoted = record_by_id(
                        parent_rec.quoted_status_id, handle="", client=client
                    )
                except TweetNotAccessible:
                    parent_quoted = None
                if parent_quoted is not None and _pick_source_media(tuple(parent_quoted.media)):
                    return _candidate_from_record(parent_quoted)

    # 3. Media attached directly to the mention post.
    if _pick_source_media(tuple(mention_rec.media)):
        return _candidate_from_record(mention_rec)
    return None


def _source_title(post: _SourcePostCandidate) -> str:
    expanded = expand_shortlinks(post.text, list(post.external_sources))
    cleaned = re.sub(r"https?://\S+", "", expanded).strip()
    first_line = next((line.strip() for line in cleaned.splitlines() if line.strip()), "")
    if not first_line:
        return f"@{post.handle} post" if post.handle else "X post"
    if len(first_line) <= _TITLE_MAX:
        return first_line
    cut = first_line[:_TITLE_MAX].rsplit(" ", 1)[0].strip()
    return cut or first_line[:_TITLE_MAX]


def _compose_context(
    post: _SourcePostCandidate, note: str, *, client: httpx.Client | None
) -> str | None:
    """The footage post's text, the analyst note, then the text of the posts the post names."""
    parts: list[str] = []
    expanded = expand_shortlinks(post.text, list(post.external_sources)).strip()
    if expanded:
        prefix = f"Source post (@{post.handle})" if post.handle else "Source post"
        parts.append(f"{prefix}: {expanded[:POST_TEXT_MAX]}")
    if note.strip():
        parts.append(f"Analyst note: {note.strip()}")
    parts += named_post_texts(
        quoted_id=post.quoted_status_id, links=post.external_sources, client=client
    )
    combined = "\n\n".join(parts).strip()
    return combined[:ASSIST_CONTEXT_MAX_LENGTH] if combined else None


def _has_several_shots(data: bytes, content_type: str) -> bool:
    """Whether the provider cuts the video into several shots. False when it cannot say."""
    try:
        shots = assist_client.detect_shots(data, content_type=content_type).shots
    except AssistProviderError:
        return False
    return len(shots) > 1


def handle_assist_mention(
    db: Session,
    *,
    mention: Mention,
    command: AssistBotCommand,
    owner: User | None,
    ingest_client: httpx.Client | None,
) -> AssistMentionResult:
    """Execute a `@ViditBot geolocate` or `prove` command without publishing a public Source.

    A video holding several shots starts no run: the analyst picks the shots on the assist page.
    """
    if owner is None:
        return AssistMentionResult()
    if not assist_service.is_configured():
        return AssistMentionResult(refusal="Geolocation assist is not enabled on this instance.")
    if command.mode == "prove" and command.missing_target:
        return AssistMentionResult(
            refusal="Include target coordinates after prove (e.g. 48.2791, 37.1880)."
        )

    # Check access, active run, daily quota, and monthly budget before fetching external media.
    try:
        assist_service.check_can_start_run(db, user=owner, mode=command.mode)
    except CodedError as exc:
        return AssistMentionResult(refusal=str(exc))

    try:
        post = _resolve_source_post(mention, client=ingest_client)
    except TweetNotAccessible:
        return AssistMentionResult(
            refusal="Post could not be read (deleted, protected, or age-restricted)."
        )
    if post is None:
        return AssistMentionResult(refusal="No photo or video found on the parent or quoted post.")

    media_item = _pick_source_media(post.media)
    if media_item is None:
        return AssistMentionResult(refusal="No photo or video found on the parent or quoted post.")

    fetched = fetch_cdn_media(media_item, client=ingest_client)
    if fetched is None:
        return AssistMentionResult(refusal="Could not fetch media from the source post.")
    raw_bytes, content_type = fetched
    if media_item.kind == "video" and _has_several_shots(raw_bytes, content_type):
        return AssistMentionResult(shots_source_url=post.source_url)

    try:
        upload = uploads_service.stage_source_bytes(
            db,
            uploader=owner,
            data=raw_bytes,
            content_type=content_type,
        )
    except CodedError as exc:
        return AssistMentionResult(refusal=str(exc))

    source_url = post.source_url
    title = _source_title(post)
    posted_at = x_status_posted_at(source_url)

    payload = AssistRunCreate(
        mode=command.mode,
        source_kind="link",
        upload_id=upload.id,
        source_url=source_url,
        source_posted_at=posted_at,
        title=title,
        context=_compose_context(post, command.note, client=ingest_client),
        target=command.target,
    )
    try:
        run = assist_service.create_run(db, user=owner, payload=payload)
    except CodedError as exc:
        return AssistMentionResult(refusal=str(exc))
    return AssistMentionResult(run_id=str(run.id))
