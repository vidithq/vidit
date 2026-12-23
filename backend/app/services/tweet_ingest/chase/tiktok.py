"""Chase a TikTok post through its public web page (``__UNIVERSAL_DATA_FOR_REHYDRATION__``).

TikTok renders the post's state as JSON in the ``__UNIVERSAL_DATA_FOR_REHYDRATION__`` script:
the post's date, caption, and either its video streams or its photo carousel images. A short
link costs one more GET: its redirect is read, never followed, and must name a post itself.

SSRF guard: :func:`urls.tiktok_post_url` and :func:`urls.tiktok_short_url` are the only gates
to a fetch, and every extracted media URL passes :func:`is_trusted_media_url`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from ..records import ChaseResult, ParsedMedia
from ..urls import is_trusted_media_url, tiktok_post_url, tiktok_short_url

if TYPE_CHECKING:
    import httpx

_REHYDRATION_RE = re.compile(
    r'<script[^>]*\bid="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
    re.DOTALL,
)


def _dig(value: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _first_trusted(urls: Any) -> str | None:
    if not isinstance(urls, list):
        return None
    for candidate in urls:
        if isinstance(candidate, str) and is_trusted_media_url(candidate):
            return candidate
    return None


def _resolve_short(short_url: str, *, get_page: Callable[[str], httpx.Response]) -> str | None:
    resp = get_page(short_url)
    location = resp.headers.get("Location")
    return tiktok_post_url(location) if resp.is_redirect and location else None


def _item_struct(page_html: str) -> dict[str, Any] | None:
    """``None`` when absent, empty or flagged by a non-zero ``statusCode`` (deleted or private)."""
    match = _REHYDRATION_RE.search(page_html)
    if match is None:
        return None
    try:
        data = json.loads(match.group(1))
    except ValueError:
        return None
    detail = _dig(data, "__DEFAULT_SCOPE__", "webapp.video-detail")
    if not isinstance(detail, dict) or detail.get("statusCode") not in (None, 0):
        return None
    item = _dig(detail, "itemInfo", "itemStruct")
    return item if isinstance(item, dict) and item else None


def _extract_images(item: dict[str, Any]) -> list[ParsedMedia]:
    images = _dig(item, "imagePost", "images")
    if not isinstance(images, list):
        return []
    result: list[ParsedMedia] = []
    for image in images:
        url = _first_trusted(_dig(image, "imageURL", "urlList"))
        if url is not None:
            result.append(ParsedMedia(kind="image", remote_url=url, origin="quote"))
    return result


def _extract_video(item: dict[str, Any]) -> list[ParsedMedia]:
    video = item.get("video")
    if not isinstance(video, dict):
        return []
    bitrate_info = video.get("bitrateInfo")
    if isinstance(bitrate_info, list):
        ranked = sorted(
            (entry for entry in bitrate_info if isinstance(entry, dict)),
            key=lambda entry: (
                str(entry.get("CodecType") or "").lower() == "h264",
                int(entry.get("Bitrate") or 0)
                if isinstance(entry.get("Bitrate"), (int, float))
                else 0,
            ),
            reverse=True,
        )
        for entry in ranked:
            url = _first_trusted(_dig(entry, "PlayAddr", "UrlList"))
            if url is not None:
                return [ParsedMedia(kind="video", remote_url=url, origin="quote")]
    for field in ("playAddr", "downloadAddr"):
        candidate = video.get(field)
        if isinstance(candidate, str) and is_trusted_media_url(candidate):
            return [ParsedMedia(kind="video", remote_url=candidate, origin="quote")]
    return []


def _extract_media(item: dict[str, Any]) -> list[ParsedMedia]:
    # Photo posts carry a background audio track under ``video``; inspect ``imagePost`` first.
    images = _extract_images(item)
    if images:
        return images
    return _extract_video(item)


def _posted_at(item: dict[str, Any]) -> str | None:
    created = item.get("createTime")
    if isinstance(created, bool) or not isinstance(created, (int, float, str)):
        return None
    try:
        return datetime.fromtimestamp(int(created), UTC).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _extract_text(item: dict[str, Any]) -> str:
    desc = item.get("desc")
    return desc.strip() if isinstance(desc, str) else ""


def chase(
    target: str,
    *,
    get_page: Callable[[str], httpx.Response],
    read_page: Callable[[str], str | None],
    embed_result: Callable[[str, str | None, list[ParsedMedia], str], ChaseResult],
) -> ChaseResult:
    """``no_target`` for a link that is no TikTok post or short link; ``not_accessible`` for
    an unreadable one. A throttled or unreachable TikTok raises once the retries are spent.
    """
    post_url = tiktok_post_url(target)
    if post_url is None:
        short_url = tiktok_short_url(target)
        if short_url is None:
            return ChaseResult(outcome="no_target")
        post_url = _resolve_short(short_url, get_page=get_page)
        if post_url is None:
            return ChaseResult(outcome="not_accessible")
    page_html = read_page(post_url)
    item = _item_struct(page_html) if page_html is not None else None
    if item is None:
        return ChaseResult(outcome="not_accessible")
    return embed_result(target, _posted_at(item), _extract_media(item), _extract_text(item))
