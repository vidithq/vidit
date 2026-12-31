"""Geolocation assist commands invoked through X mentions (`@ViditBot geolocate` / `prove`, or
a bare tag under another author's post)."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

import httpx
from sqlalchemy.orm import Session

from app.errors import AssistProviderError, CodedError
from app.models.assist_run import AssistStatus
from app.models.upload import Upload
from app.models.user import User
from app.schemas.assist import (
    ASSIST_CONTEXT_MAX_LENGTH,
    ASSIST_MAX_CLIP_RANGES,
    ASSIST_MAX_MEDIA,
    ASSIST_MAX_VIDEO_DURATION_S,
    ASSIST_MIN_CLIP_DURATION_S,
    AssistClipRange,
    AssistRelatedRunRead,
    AssistRunCreate,
    AssistTarget,
)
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
from app.services.tweet_ingest.extract import is_mentions_only, scan_coords, strip_first_coord
from app.services.tweet_ingest.records import SourceLink, SourcePost, expand_shortlinks
from app.services.tweet_ingest.urls import canonical_tweet_url, x_status_posted_at
from app.services.x_api import Mention

logger = logging.getLogger(__name__)

AssistCommandMode = Literal["geolocate", "prove"]

_LEADING_MENTIONS_RE = re.compile(r"^(?:@[A-Za-z0-9_]+\s+)*")
_TITLE_MAX = 120
_TIMECODE_TOKEN = r"(?:\d{1,2}:)?\d{1,2}:\d{2}(?:\.\d{1,2})?"
_TIME_OF_DAY_GUARD = r"(?!\s*(?:utc|gmt|cet|cest|eet|eest|msk|est|edt|pst|pdt|local|am|pm|hrs?)\b)"
_RANGE_SEPARATOR = r"(?:-|\u2013|\u2014|->|\u2192|\bto\b)"
_CLIP_RANGE_RE = re.compile(
    rf"(?<![\d:.])"
    rf"(?:"
    rf"\bbetween(?:\s+(?:the\s+)?timestamps?)?\s+(?P<b_start>{_TIMECODE_TOKEN})\s+and\s+(?P<b_end>{_TIMECODE_TOKEN})"
    rf"|"
    rf"\bfrom(?:\s+(?:the\s+)?timestamp)?\s+(?P<f_start>{_TIMECODE_TOKEN})\s+{_RANGE_SEPARATOR}\s*(?P<f_end>{_TIMECODE_TOKEN})"
    rf"|"
    rf"(?P<s_start>{_TIMECODE_TOKEN})\s*{_RANGE_SEPARATOR}\s*(?P<s_end>{_TIMECODE_TOKEN})"
    rf")"
    rf"(?![\d:])"
    rf"{_TIME_OF_DAY_GUARD}",
    re.IGNORECASE,
)
_BETWEEN_RANGES_RE = re.compile(r"^\s*(?:[,;&]+|\band\b)\s*$", re.IGNORECASE)
_SPACE_BEFORE_PUNCT_RE = re.compile(r"\s+([.,;!?])")


@dataclass(frozen=True)
class AssistBotCommand:
    """Parsed `@ViditBot geolocate` or `@ViditBot prove` instruction."""

    mode: AssistCommandMode
    note: str
    target: AssistTarget | None = None
    missing_target: bool = False
    clip_ranges: tuple[AssistClipRange, ...] = ()
    clip_error: str | None = None


@dataclass(frozen=True)
class AssistMentionResult:
    """What an assist command led to. All empty: the author has no linked account."""

    run_id: str | None = None
    reused: bool = False
    reused_status: AssistStatus | None = None
    reused_author: str | None = None
    reused_own_run: bool = False
    related_run: AssistRelatedRunRead | None = None
    related_own_run: bool = False
    refusal: str | None = None
    shots_source_url: str | None = None
    """The footage post, when its video holds several shots and no run started."""
    clip_ranges: tuple[AssistClipRange, ...] = ()


def _parse_timecode(raw: str) -> float | None:
    parts = raw.split(":")
    try:
        if len(parts) == 2:
            mins = int(parts[0])
            secs = float(parts[1])
            if secs >= 60.0:
                return None
            return mins * 60.0 + secs
        if len(parts) == 3:
            hours = int(parts[0])
            mins = int(parts[1])
            secs = float(parts[2])
            if mins >= 60 or secs >= 60.0:
                return None
            return hours * 3600.0 + mins * 60.0 + secs
    except ValueError:
        return None
    return None


def format_timecode(seconds: float) -> str:
    """Format seconds as `M:SS` or `H:MM:SS`, matching `frontend/src/lib/assist.ts`."""
    whole = max(0, round(seconds))
    hours, rem = divmod(whole, 3600)
    mins, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins}:{secs:02d}"


def format_clip_ranges_summary(ranges: Sequence[AssistClipRange]) -> str:
    """Compact summary of the clips for the bot's reply line."""
    if not ranges:
        return ""
    if len(ranges) <= 2:
        labels: list[str] = []
        for item in ranges:
            start_lbl = format_timecode(item.start_s)
            end_lbl = format_timecode(item.end_s)
            if start_lbl == end_lbl and item.end_s > item.start_s:
                labels.append(f"{item.start_s:.1f}s -> {item.end_s:.1f}s")
            else:
                labels.append(f"{start_lbl} -> {end_lbl}")
        return ", ".join(labels)
    return f"{len(ranges)} clips"


def _strip_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """Remove matched timestamp spans and connectors that only joined adjacent ranges."""
    if not spans:
        return text.strip()
    merged: list[tuple[int, int]] = [spans[0]]
    for start, end in spans[1:]:
        prev_start, prev_end = merged[-1]
        if _BETWEEN_RANGES_RE.match(text[prev_end:start]):
            merged[-1] = (prev_start, end)
        else:
            merged.append((start, end))

    chunks: list[str] = []
    pos = 0
    for start, end in merged:
        chunks.append(text[pos:start])
        pos = end
    chunks.append(text[pos:])

    cleaned = " ".join(part.strip() for part in chunks if part.strip())
    cleaned = _SPACE_BEFORE_PUNCT_RE.sub(r"\1", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;:")
    return cleaned


def _extract_clip_ranges(
    text: str,
) -> tuple[tuple[AssistClipRange, ...], str, str | None]:
    """Extract ordered video timestamp ranges and return ``(ranges, cleaned_note, error)``."""
    raw_pairs: list[tuple[float, float]] = []
    spans: list[tuple[int, int]] = []
    for match in _CLIP_RANGE_RE.finditer(text):
        raw_start = match.group("b_start") or match.group("f_start") or match.group("s_start")
        raw_end = match.group("b_end") or match.group("f_end") or match.group("s_end")
        assert raw_start is not None and raw_end is not None
        start_s = _parse_timecode(raw_start)
        end_s = _parse_timecode(raw_end)
        if start_s is None or end_s is None:
            return (), text.strip(), f"Invalid timestamp in range ({raw_start} -> {raw_end})."
        raw_pairs.append((start_s, end_s))
        spans.append((match.start(), match.end()))

    if not raw_pairs:
        return (), text.strip(), None

    cleaned_note = _strip_spans(text, spans)
    if len(raw_pairs) > ASSIST_MAX_CLIP_RANGES:
        return (
            (),
            cleaned_note,
            f"Use at most {ASSIST_MAX_CLIP_RANGES} timestamp ranges.",
        )

    ordered = sorted(raw_pairs, key=lambda pair: (pair[0], pair[1]))
    ranges: list[AssistClipRange] = []
    prev_end: float | None = None
    total_dur = 0.0
    for start_s, end_s in ordered:
        if end_s <= start_s:
            return (
                (),
                cleaned_note,
                f"End time must be after start time ({format_timecode(start_s)} -> {format_timecode(end_s)}).",
            )
        if end_s - start_s < ASSIST_MIN_CLIP_DURATION_S - 1e-6:
            return (
                (),
                cleaned_note,
                f"Each timestamp range must be at least {ASSIST_MIN_CLIP_DURATION_S:.2f} seconds long.",
            )
        if prev_end is not None and start_s < prev_end - 1e-3:
            return (), cleaned_note, "Timestamp ranges must not overlap."
        total_dur += end_s - start_s
        if total_dur > ASSIST_MAX_VIDEO_DURATION_S:
            return (
                (),
                cleaned_note,
                f"Total clip duration cannot exceed {ASSIST_MAX_VIDEO_DURATION_S // 60} minutes.",
            )
        ranges.append(AssistClipRange(start_s=start_s, end_s=end_s))
        prev_end = end_s
    return tuple(ranges), cleaned_note, None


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
    clip_ranges, note_without_clips, clip_error = _extract_clip_ranges(rest)
    if keyword == "geolocate":
        return AssistBotCommand(
            mode="geolocate",
            note=note_without_clips,
            clip_ranges=clip_ranges,
            clip_error=clip_error,
        )

    scan = scan_coords(note_without_clips)
    if not scan.coords:
        return AssistBotCommand(
            mode="prove",
            note=note_without_clips,
            target=None,
            missing_target=True,
            clip_ranges=clip_ranges,
            clip_error=clip_error,
        )
    first = scan.coords[0]
    return AssistBotCommand(
        mode="prove",
        note=strip_first_coord(note_without_clips),
        target=AssistTarget(lat=first.lat, lng=first.lng),
        missing_target=False,
        clip_ranges=clip_ranges,
        clip_error=clip_error,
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


def _select_source_media(media: tuple[ParsedMedia, ...]) -> tuple[ParsedMedia, ...]:
    """Select the post's photos and at most one video, in post order, up to ``ASSIST_MAX_MEDIA``."""
    selected: list[ParsedMedia] = []
    has_video = False
    for item in media:
        if item.kind == "video":
            if has_video:
                continue
            has_video = True
        elif item.kind != "image":
            continue
        selected.append(item)
        if len(selected) == ASSIST_MAX_MEDIA:
            break
    return tuple(selected)


def _resolve_source_post(
    mention: Mention, *, client: httpx.Client | None
) -> _SourcePostCandidate | None:
    """Resolve the post carrying footage: quoted post, parent post (any author), or mention post."""
    mention_rec = record_by_id(mention.tweet_id, handle=mention.author_handle, client=client)

    # 1. Quoted post on the mention itself.
    if mention_rec.quoted is not None and _select_source_media(tuple(mention_rec.quoted.media)):
        return _candidate_from_source_post(mention_rec.quoted)
    if mention_rec.quoted_status_id is not None:
        try:
            quoted_rec = record_by_id(mention_rec.quoted_status_id, handle="", client=client)
        except TweetNotAccessible:
            quoted_rec = None
        if quoted_rec is not None and _select_source_media(tuple(quoted_rec.media)):
            return _candidate_from_record(quoted_rec)

    # 2. Direct parent post (third-party authors allowed in assist mode).
    parent_id = mention_rec.in_reply_to_status_id or mention.in_reply_to_status_id
    if parent_id is not None:
        try:
            parent_rec = record_by_id(parent_id, handle="", client=client)
        except TweetNotAccessible:
            parent_rec = None
        if parent_rec is not None:
            if _select_source_media(tuple(parent_rec.media)):
                return _candidate_from_record(parent_rec)
            if parent_rec.quoted is not None and _select_source_media(
                tuple(parent_rec.quoted.media)
            ):
                return _candidate_from_source_post(parent_rec.quoted)
            if parent_rec.quoted_status_id is not None:
                try:
                    parent_quoted = record_by_id(
                        parent_rec.quoted_status_id, handle="", client=client
                    )
                except TweetNotAccessible:
                    parent_quoted = None
                if parent_quoted is not None and _select_source_media(tuple(parent_quoted.media)):
                    return _candidate_from_record(parent_quoted)

    # 3. Media attached directly to the mention post.
    if _select_source_media(tuple(mention_rec.media)):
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
    note_clean = note.strip()
    note_block = f"Analyst note: {note_clean}" if note_clean else ""
    if expanded:
        prefix = f"Source post (@{post.handle})" if post.handle else "Source post"
        source_cap = POST_TEXT_MAX
        if note_block:
            available = ASSIST_CONTEXT_MAX_LENGTH - len(note_block) - len(prefix) - 4
            source_cap = min(source_cap, max(0, available))
        if source_cap > 0:
            parts.append(f"{prefix}: {expanded[:source_cap]}")
    if note_block:
        parts.append(note_block)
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
    if command.clip_error is not None:
        return AssistMentionResult(refusal=command.clip_error)

    # Check configuration and access before fetching external media; quotas run after dedup.
    try:
        assist_service.check_access(owner)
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

    media_items = _select_source_media(post.media)
    if not media_items:
        return AssistMentionResult(refusal="No photo or video found on the parent or quoted post.")
    if command.clip_ranges and not any(item.kind == "video" for item in media_items):
        return AssistMentionResult(refusal="Video timestamps can only be used on video footage.")

    fetched_items: list[tuple[ParsedMedia, bytes, str]] = []
    for item in media_items:
        fetched = fetch_cdn_media(item, client=ingest_client)
        if fetched is None:
            continue
        raw_bytes, content_type = fetched
        if (
            item.kind == "video"
            and not command.clip_ranges
            and _has_several_shots(raw_bytes, content_type)
        ):
            return AssistMentionResult(shots_source_url=post.source_url)
        fetched_items.append((item, raw_bytes, content_type))

    if not fetched_items or (
        command.clip_ranges and not any(item.kind == "video" for item, _, _ in fetched_items)
    ):
        return AssistMentionResult(refusal="Could not fetch media from the source post.")

    source_url = post.source_url
    source_posted_at = x_status_posted_at(source_url)
    staged_uploads: list[Upload] = []
    for _item, raw_bytes, content_type in fetched_items:
        try:
            upload = uploads_service.stage_source_bytes(
                db,
                uploader=owner,
                data=raw_bytes,
                content_type=content_type,
                source_url=source_url,
                source_posted_at=source_posted_at,
            )
        except CodedError as exc:
            if staged_uploads:
                expired_at = datetime.now(UTC)
                for staged in staged_uploads:
                    staged.expires_at = expired_at
                db.commit()
            return AssistMentionResult(refusal=str(exc))
        staged_uploads.append(upload)

    staged_upload_ids = [staged.id for staged in staged_uploads]
    payload = AssistRunCreate(
        mode=command.mode,
        upload_id=staged_upload_ids[0],
        additional_upload_ids=staged_upload_ids[1:],
        title=_source_title(post),
        context=_compose_context(post, command.note, client=ingest_client),
        target=command.target,
        clip_ranges=list(command.clip_ranges) or None,
    )
    try:
        creation = assist_service.create_run_or_reuse(db, user=owner, payload=payload)
    except CodedError as exc:
        expired_at = datetime.now(UTC)
        for staged in staged_uploads:
            staged.expires_at = expired_at
        db.commit()
        return AssistMentionResult(refusal=str(exc))
    if creation.reused:
        expired_at = datetime.now(UTC)
        for staged in staged_uploads:
            staged.expires_at = expired_at
        db.commit()
    return AssistMentionResult(
        run_id=str(creation.run.id),
        reused=creation.reused,
        reused_status=creation.run.status if creation.reused else None,
        reused_author=creation.run.author.username if creation.reused else None,
        reused_own_run=creation.reused_own_run,
        related_run=creation.related_run,
        related_own_run=creation.related_own_run,
        clip_ranges=command.clip_ranges,
    )
