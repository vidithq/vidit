"""Acquire from an X "Download your data" archive: ``tweets.js`` to TweetRecords.

The export carries every reply edge and the media inline, so ``stitch`` can
rebuild self-threads without a fetch. Only the copy-allowlisted
entries are read (see ``archive_zip``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.services.storage import safe_local_path

from . import telegram_api
from .errors import MediaTooLarge, TweetImportError, TweetNotAccessible
from .extract import is_retweet
from .http import BROWSER_USER_AGENT, raise_if_busy, upstream_unreachable
from .records import (
    MediaKind,
    ParsedMedia,
    SourcePost,
    TweetRecord,
    best_mp4_url,
    extract_source_links,
)
from .retry import retrying
from .urls import is_tiktok_media_url, is_trusted_media_url, telegram_post_url

# Byte cap on one remote-media fetch, streamed into memory: the upload ceilings
# (10 MB image / 95 MiB video) plus framing overhead. Larger is hostile or
# unexpected, so bail rather than buffer an unbounded stream.
MEDIA_FETCH_MAX_BYTES = 110 * 1024 * 1024

# Each ``.js`` payload is ``window.YTD.tweets.part0 = [ ... ]``: strip the prefix for JSON.
_YTD_PREFIX_RE = re.compile(r"^\s*window\.YTD\.\w[\w-]*\.part\d+\s*=\s*")

# Twitter's ``created_at``: ``Wed Nov 12 14:33:00 +0000 2025``.
_TWITTER_TIME_FMT = "%a %b %d %H:%M:%S %z %Y"


def _to_iso(created_at: str) -> str:
    """Normalize Twitter's ``created_at`` to ISO 8601; an unparseable value is
    returned as is (the resolution degrades to the epoch date)."""
    try:
        return datetime.strptime(created_at, _TWITTER_TIME_FMT).isoformat()
    except ValueError:
        return created_at


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _tweet_text(tweet: dict[str, Any]) -> str:
    """An export entry's ``full_text``, else ``text``; the first ``str`` wins, else ``""``."""
    for key in ("full_text", "text"):
        value = tweet.get(key)
        if isinstance(value, str):
            return value
    return ""


def media_entry(entry: Any) -> tuple[MediaKind, str] | None:
    """One export media entry's kind and declared URL, ``None`` when unusable.

    ``type`` plus ``media_url_https`` for a photo, ``video_info.variants`` for a
    video or gif. An unknown type, a URL-less photo and a video with no mp4 read
    as ``None``.
    """
    if not isinstance(entry, dict):
        return None
    if entry.get("type") == "photo":
        url = entry.get("media_url_https")
        return ("image", url) if isinstance(url, str) and url else None
    if entry.get("type") not in ("video", "animated_gif"):
        return None
    info = entry.get("video_info")
    mp4 = best_mp4_url(
        info.get("variants") if isinstance(info, dict) else None, bitrate_key="bitrate"
    )
    return ("video", mp4) if mp4 is not None else None


def _archive_media(tweet: dict[str, Any], tweet_id: str) -> list[ParsedMedia]:
    """Map a tweet's inline media to archive-relative ``ParsedMedia``.

    ``remote_url`` is the path ``tweets_media/<tweet_id>-<basename>``, the basename
    being the last segment of the declared URL (:func:`media_entry` picks
    a video's highest-bitrate mp4, the one the export saved). It names the file
    only (the stored type is ``records.PHOTO_CONTENT_TYPE``); a missing file
    degrades to an empty fetch.
    """
    container = tweet.get("extended_entities") or tweet.get("entities") or {}
    entries = container.get("media") if isinstance(container, dict) else None
    if not isinstance(entries, list):
        return []
    out: list[ParsedMedia] = []
    for entry in entries:
        read = media_entry(entry)
        if read is None:
            continue
        kind, url = read
        basename = url.rsplit("/", 1)[-1].split("?", 1)[0]
        if not basename:
            continue
        out.append(ParsedMedia(kind=kind, remote_url=f"tweets_media/{tweet_id}-{basename}"))
    return out


def _archive_quoted(
    quoted_id: str | None, by_id: dict[str, dict[str, Any]], *, handle: str
) -> SourcePost | None:
    """The quoted post ``quoted_id`` names, joined inside the export (no fetch).

    A quote the export lacks stays unresolved (``TweetRecord.quoted_status_id``,
    read by ``chase.chase_thread``).
    """
    src = by_id.get(quoted_id) if quoted_id is not None else None
    if quoted_id is None or src is None:
        return None
    created_at = src.get("created_at")
    return SourcePost.x_status(
        quoted_id,
        handle,  # an in-archive quote is the owner's own tweet
        text=_tweet_text(src),
        posted_at=_to_iso(created_at) if isinstance(created_at, str) else None,
        media=_archive_media(src, quoted_id),
        external_sources=extract_source_links(src),
    )


def read_tweets(archive_dir: Path, *, handle: str) -> list[TweetRecord]:
    """Parse ``tweets.js`` under ``archive_dir`` into ``TweetRecord``s (pure disk).

    ``handle`` is the verified owner handle. Records carry reply edges, OP media,
    links and the in-export quoted post. Retweets are dropped here, so nothing
    downstream attributes another account's post to ``handle``.
    """
    raw = (archive_dir / "tweets.js").read_text(encoding="utf-8")
    entries = json.loads(_YTD_PREFIX_RE.sub("", raw, count=1))
    if not isinstance(entries, list):
        return []

    tweets = [
        entry["tweet"]
        for entry in entries
        if isinstance(entry, dict)
        and isinstance(entry.get("tweet"), dict)
        and not is_retweet(_tweet_text(entry["tweet"]))
    ]
    # For the in-archive quote join.
    by_id = {t["id_str"]: t for t in tweets if isinstance(t.get("id_str"), str)}

    records: list[TweetRecord] = []
    for tweet in tweets:
        tweet_id = tweet.get("id_str")
        # ``id_str`` enters a filesystem path and the export is attacker-controlled:
        # digits only, so no ``..`` or separator.
        if not isinstance(tweet_id, str) or not tweet_id.isdigit():
            continue
        created_at = tweet.get("created_at")
        quoted_id = _str_or_none(tweet.get("quoted_status_id_str"))
        records.append(
            TweetRecord(
                tweet_id=tweet_id,
                handle=handle,
                text=_tweet_text(tweet),
                created_at=_to_iso(created_at) if isinstance(created_at, str) else "",
                media=_archive_media(tweet, tweet_id),
                in_reply_to_status_id=_str_or_none(tweet.get("in_reply_to_status_id_str")),
                quoted=_archive_quoted(quoted_id, by_id, handle=handle),
                quoted_status_id=quoted_id,
                external_sources=extract_source_links(tweet),
            )
        )
    return records


def download_cdn_media(parsed: ParsedMedia, *, client: httpx.Client | None = None) -> bytes:
    """The bytes of a chased source media (absolute ``remote_url``).

    A Telegram post URL is a file of :func:`telegram_api.read_media`; anything else is on a CDN.
    SSRF-guarded by ``is_trusted_media_url``. Streamed under ``MEDIA_FETCH_MAX_BYTES`` (and
    ``settings.max_video_size`` for videos) so an oversized variant cannot OOM the worker; when
    ``parsed.fallback_urls`` carries lower-bitrate variants, an oversized variant falls back to
    the next one. A throttled or unreachable CDN is retried (:mod:`tweet_ingest.retry`) first.
    """
    if telegram_api.enabled() and telegram_post_url(parsed.remote_url) is not None:
        return telegram_api.download(parsed.remote_url)
    candidates = parsed.candidate_urls
    for url in candidates:
        if not is_trusted_media_url(url):
            raise TweetNotAccessible("media URL is not on a trusted CDN")
    max_bytes = (
        min(MEDIA_FETCH_MAX_BYTES, settings.max_video_size)
        if parsed.kind == "video"
        else MEDIA_FETCH_MAX_BYTES
    )
    last_too_large: MediaTooLarge | None = None
    for url in candidates:

        def _fetch(target_url: str = url) -> bytes:
            return _read_cdn_media(target_url, max_bytes=max_bytes, client=client)

        try:
            return retrying(_fetch, what=url)
        except MediaTooLarge as exc:
            last_too_large = exc
    assert last_too_large is not None
    raise last_too_large


def fetch_cdn_media(
    parsed: ParsedMedia, *, client: httpx.Client | None = None
) -> tuple[bytes, str] | None:
    """:func:`download_cdn_media`, fail-soft: any failure degrades to ``None`` (media-incomplete)."""
    try:
        media = (
            download_cdn_media(parsed)
            if client is None
            else download_cdn_media(parsed, client=client)
        )
    except TweetImportError:
        return None
    return (media, parsed.content_type) if media else None


def _content_length(resp: httpx.Response) -> int | None:
    raw = resp.headers.get("content-length")
    if not raw:
        return None
    try:
        value = int(raw.strip())
    except ValueError:
        return None
    return value if value >= 0 else None


def _stream_cdn_response(resp: httpx.Response, *, max_bytes: int) -> bytes:
    raise_if_busy(resp, who="cdn")
    if resp.status_code != 200:
        raise TweetNotAccessible(f"cdn returned {resp.status_code}")
    declared = _content_length(resp)
    if declared is not None and declared > max_bytes:
        raise MediaTooLarge(f"cdn content-length {declared} over {max_bytes} bytes")
    buffer = bytearray()
    for chunk in resp.iter_bytes():
        buffer.extend(chunk)
        if len(buffer) > max_bytes:
            raise MediaTooLarge(f"cdn body over {max_bytes} bytes")
    return bytes(buffer)


def _cdn_headers(url: str) -> dict[str, str] | None:
    if is_tiktok_media_url(url):
        return {"User-Agent": BROWSER_USER_AGENT, "Referer": "https://www.tiktok.com/"}
    return None


def _read_cdn_media(url: str, *, max_bytes: int, client: httpx.Client | None = None) -> bytes:
    """One streamed GET. Only throttling or an unreachable CDN raises an error that earns
    the retry."""
    headers = _cdn_headers(url)
    with upstream_unreachable():
        if client is None:
            with (
                httpx.Client(timeout=20.0) as own_client,
                own_client.stream("GET", url, headers=headers) as resp,
            ):
                return _stream_cdn_response(resp, max_bytes=max_bytes)
        with client.stream("GET", url, headers=headers, timeout=20.0) as resp:
            return _stream_cdn_response(resp, max_bytes=max_bytes)


def archive_media_fetcher(
    archive_dir: Path, *, client: httpx.Client | None = None
) -> Callable[[ParsedMedia], tuple[bytes, str] | None]:
    """A backfill media fetcher (the assemble step's ``MediaFetcher``).

    An absolute ``remote_url`` is chased source media (CDN); anything else is
    an archive-relative disk path. A missing or untrusted media returns ``None``,
    so the detection persists media-incomplete.
    """

    def fetch(parsed: ParsedMedia) -> tuple[bytes, str] | None:
        if parsed.remote_url.startswith("http"):
            return (
                fetch_cdn_media(parsed)
                if client is None
                else fetch_cdn_media(parsed, client=client)
            )
        try:
            return (
                safe_local_path(archive_dir, parsed.remote_url).read_bytes(),
                parsed.content_type,
            )
        except (ValueError, OSError):
            return None

    return fetch
