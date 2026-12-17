"""Geolocation assist commands invoked through X mentions (`@ViditBot geolocate` / `prove`)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Literal

import httpx
from sqlalchemy.orm import Session

from app.errors import CodedError
from app.models.user import User
from app.schemas.assist import ASSIST_CONTEXT_MAX_LENGTH, AssistRunCreate, AssistTarget
from app.services import assist as assist_service
from app.services import uploads as uploads_service
from app.services.tweet_ingest import (
    ParsedMedia,
    TweetNotAccessible,
    TweetRecord,
    fetch_cdn_media,
    record_by_id,
)
from app.services.tweet_ingest.extract import scan_coords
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
class _SourcePostCandidate:
    source_url: str
    handle: str
    text: str
    media: tuple[ParsedMedia, ...]
    external_sources: tuple[SourceLink, ...] = ()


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


def _candidate_from_record(rec: TweetRecord) -> _SourcePostCandidate:
    handle = rec.handle or "i"
    return _SourcePostCandidate(
        source_url=canonical_tweet_url(rec.tweet_id, handle),
        handle=rec.handle,
        text=rec.text,
        media=tuple(rec.media),
        external_sources=tuple(rec.external_sources),
    )


def _candidate_from_source_post(post: SourcePost) -> _SourcePostCandidate:
    return _SourcePostCandidate(
        source_url=post.url,
        handle=post.author or "",
        text=post.text,
        media=tuple(post.media),
        external_sources=tuple(post.external_sources),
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
    post: _SourcePostCandidate, note: str, posted_at_iso: str | None
) -> str | None:
    parts: list[str] = []
    expanded = expand_shortlinks(post.text, list(post.external_sources)).strip()
    if expanded:
        prefix = f"Source post (@{post.handle})" if post.handle else "Source post"
        if posted_at_iso:
            prefix = f"{prefix}, posted {posted_at_iso}"
        parts.append(f"{prefix}: {expanded}")
    elif posted_at_iso:
        parts.append(f"Source post posted {posted_at_iso}.")
    if note.strip():
        parts.append(f"Analyst note: {note.strip()}")
    combined = "\n\n".join(parts).strip()
    return combined[:ASSIST_CONTEXT_MAX_LENGTH] if combined else None


def handle_assist_mention(
    db: Session,
    *,
    mention: Mention,
    command: AssistBotCommand,
    owner: User | None,
    syndication_client: httpx.Client | None,
) -> tuple[str | None, str | None]:
    """Execute a `@ViditBot geolocate` or `prove` command without publishing a public Source.

    Returns `(run_id, refusal_message)`:
    - `(run_id, None)` when an assist run was started.
    - `(None, None)` when the author has no linked Vidit account (stay silent).
    - `(None, message)` when a linked author's request could not start.
    """
    if owner is None:
        return None, None
    if not assist_service.is_configured():
        return None, "Geolocation assist is not enabled on this instance."
    if command.mode == "prove" and command.missing_target:
        return None, "Include target coordinates after prove (e.g. 48.2791, 37.1880)."

    # Check access, active run, daily quota, and monthly budget before fetching external media.
    try:
        assist_service.check_can_start_run(db, user=owner, mode=command.mode)
    except CodedError as exc:
        return None, str(exc)

    try:
        post = _resolve_source_post(mention, client=syndication_client)
    except TweetNotAccessible:
        return None, "Post could not be read (deleted, protected, or age-restricted)."
    if post is None:
        return None, "No photo or video found on the parent or quoted post."

    media_item = _pick_source_media(post.media)
    if media_item is None:
        return None, "No photo or video found on the parent or quoted post."

    fetched = fetch_cdn_media(media_item, client=syndication_client)
    if fetched is None:
        return None, "Could not fetch media from the source post."
    raw_bytes, content_type = fetched

    try:
        upload = uploads_service.stage_source_bytes(
            db,
            uploader=owner,
            data=raw_bytes,
            content_type=content_type,
        )
    except CodedError as exc:
        return None, str(exc)

    source_url = post.source_url
    title = _source_title(post)
    posted_at = x_status_posted_at(source_url)
    posted_at_iso = posted_at.strftime("%Y-%m-%dT%H:%M:%SZ") if posted_at else None

    payload = AssistRunCreate(
        mode=command.mode,
        source_kind="link",
        upload_id=upload.id,
        source_url=source_url,
        source_posted_at=posted_at,
        title=title,
        context=_compose_context(post, command.note, posted_at_iso),
        target=command.target,
    )
    try:
        run = assist_service.create_run(db, user=owner, payload=payload)
    except CodedError as exc:
        return None, str(exc)
    return str(run.id), None
