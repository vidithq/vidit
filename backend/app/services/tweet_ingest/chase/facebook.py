"""Chase a public Facebook post, video, reel or photo through its SSR Relay payloads.

Public Facebook pages embed their GraphQL Relay preloader results inside
``<script type="application/json" data-sjs>`` blocks. Each surface uses a distinct query
family scoped to the requested item, so sidebar recommendations and page timelines stay out
of the result:

- Videos and ``/watch``: ``CometVideoHomeNewPermalinkHeroUnitQuery``
- Reels: ``FBReelsRootWithEntrypointQuery``
- Single and group posts: ``CometSinglePostDialogContentQuery``,
  ``GroupsCometLoggedOutPermalinkQuery``
- Photo pages: ``CometPhotoRootContentQuery``, ``CometPhotoTagLayerQuery``

Short and share links (``fb.watch/...``, ``facebook.com/share/...``, ``/watch/?v=...``)
resolve up to three non-followed redirect hops, with every redirect target re-checked by
:func:`urls.facebook_post_url` or :func:`urls.facebook_short_url`. Every extracted media URL
passes :func:`urls.is_trusted_media_url`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from ..records import ChaseResult, ParsedMedia
from ..urls import facebook_post_url, facebook_short_url, is_trusted_media_url

if TYPE_CHECKING:
    import httpx

_MAX_REDIRECT_HOPS = 3
_MAX_PAGE_CHARS = 20_000_000
_COLD_SHELL_RETRIES = 2

_SJS_SCRIPT_RE = re.compile(
    r'<script[^>]*\btype="application/json"[^>]*\bdata-sjs\b[^>]*>(.*?)</script>',
    re.DOTALL,
)

_VIDEO_QUERIES = (
    "CometVideoHomeNewPermalinkHeroUnitQuery",
    "CometVideoRootMediaViewerQuery",
)
_REEL_QUERY = "FBReelsRootWithEntrypointQuery"
_POST_QUERIES = (
    "CometSinglePostDialogContentQuery",
    "GroupsCometLoggedOutPermalinkQuery",
)
_PHOTO_QUERIES = (
    "CometPhotoRootContentQuery",
    "CometPhotoTagLayerQuery",
)
_TARGET_QUERIES = (*_VIDEO_QUERIES, _REEL_QUERY, *_POST_QUERIES, *_PHOTO_QUERIES)


def _dig(value: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _epoch_iso(value: Any) -> str | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        epoch = int(value)
    except (TypeError, ValueError):
        return None
    if epoch <= 0:
        return None
    try:
        return datetime.fromtimestamp(epoch, UTC).isoformat()
    except (ValueError, OverflowError, OSError):
        return None


def _iter_relay_results(page_html: str) -> Iterator[tuple[str, dict[str, Any]]]:
    """Yield ``(preloader_name, data)`` for every RelayPreloader result in ``page_html``."""
    for match in _SJS_SCRIPT_RE.finditer(page_html):
        block = match.group(1)
        if "RelayPreloader" not in block:
            continue
        try:
            payload = json.loads(block)
        except ValueError:
            continue
        stack: list[Any] = [payload]
        while stack:
            cur = stack.pop()
            if isinstance(cur, list):
                if (
                    len(cur) >= 2
                    and isinstance(cur[0], str)
                    and "RelayPreloader" in cur[0]
                    and isinstance(cur[1], dict)
                ):
                    data = _dig(cur[1], "__bbox", "result", "data")
                    if isinstance(data, dict):
                        yield cur[0], data
                        continue
                for item in cur:
                    if isinstance(item, (dict, list)):
                        stack.append(item)
            elif isinstance(cur, dict):
                for val in cur.values():
                    if isinstance(val, (dict, list)):
                        stack.append(val)


def _pick_progressive_url(delivery: Any) -> str | None:
    """Best progressive MP4 URL from a ``videoDeliveryResponseFragment`` or ``LegacyFields``."""
    if not isinstance(delivery, dict):
        return None
    for field in ("browser_native_hd_url", "browser_native_sd_url"):
        url = delivery.get(field)
        if isinstance(url, str) and is_trusted_media_url(url):
            return url
    prog = _dig(delivery, "videoDeliveryResponseResult", "progressive_urls")
    if isinstance(prog, list):
        ranked = sorted(
            (entry for entry in prog if isinstance(entry, dict)),
            key=lambda entry: str(_dig(entry, "metadata", "quality") or "").upper() == "HD",
            reverse=True,
        )
        for entry in ranked:
            url = entry.get("progressive_url")
            if isinstance(url, str) and is_trusted_media_url(url):
                return url
    return None


def _video_url_from_node(node: Any) -> str | None:
    """Best trusted progressive MP4 URL inside a Facebook media/video object."""
    if not isinstance(node, dict):
        return None
    for key in ("videoDeliveryLegacyFields", "videoDeliveryResponseFragment"):
        url = _pick_progressive_url(node.get(key))
        if url is not None:
            return url
    for field in (
        "browser_native_hd_url",
        "browser_native_sd_url",
        "playable_url_quality_hd",
        "playable_url",
    ):
        url = node.get(field)
        if isinstance(url, str) and is_trusted_media_url(url):
            return url
    return None


def _photo_url_from_node(node: Any) -> str | None:
    """Best trusted photo URL inside a Facebook photo media object."""
    if not isinstance(node, dict):
        return None
    for field in ("photo_image", "image", "viewer_image"):
        uri = _dig(node, field, "uri")
        if isinstance(uri, str) and is_trusted_media_url(uri):
            return uri
    return None


def _walk_first_value(node: Any, keys: tuple[str, ...]) -> Any:
    """Breadth-limited DFS for the first non-null value under any key in ``keys``."""
    stack: list[Any] = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            for key in keys:
                val = cur.get(key)
                if val is not None:
                    return val
            for val in reversed(list(cur.values())):
                if isinstance(val, (dict, list)):
                    stack.append(val)
        elif isinstance(cur, list):
            for item in reversed(cur):
                if isinstance(item, (dict, list)):
                    stack.append(item)
    return None


def _story_message(story: dict[str, Any]) -> str:
    candidates = (
        _dig(story, "comet_sections", "content", "story", "message", "text"),
        _dig(
            story,
            "comet_sections",
            "content",
            "story",
            "comet_sections",
            "message",
            "story",
            "message",
            "text",
        ),
        _dig(story, "comet_sections", "message", "story", "message", "text"),
        _dig(story, "message", "text"),
    )
    for text in candidates:
        if isinstance(text, str) and text.strip():
            return text.strip()
    return ""


def _story_creation_time(story: dict[str, Any]) -> str | None:
    direct = _epoch_iso(story.get("creation_time"))
    if direct is not None:
        return direct
    for section in ("timestamp", "context_layout"):
        val = _walk_first_value(_dig(story, "comet_sections", section), ("creation_time",))
        ts = _epoch_iso(val)
        if ts is not None:
            return ts
    return None


def _index_videos_by_id(chunks: list[dict[str, Any]]) -> dict[str, str]:
    """Map ``video_id -> progressive_url`` across deferred chunks of the same query."""
    found: dict[str, str] = {}
    stack: list[Any] = list(chunks)
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            url = _video_url_from_node(cur)
            vid = cur.get("id")
            if url is not None and isinstance(vid, str) and vid not in found:
                found[vid] = url
            for val in cur.values():
                if isinstance(val, (dict, list)):
                    stack.append(val)
        elif isinstance(cur, list):
            for item in cur:
                if isinstance(item, (dict, list)):
                    stack.append(item)
    return found


def _media_from_attachment_media(media: Any, videos_by_id: dict[str, str]) -> ParsedMedia | None:
    if not isinstance(media, dict):
        return None
    video_url = _video_url_from_node(media)
    if video_url is None and media.get("__typename") == "Video":
        vid = media.get("id")
        if isinstance(vid, str):
            video_url = videos_by_id.get(vid)
    if video_url is not None:
        return ParsedMedia(kind="video", remote_url=video_url, origin="quote")
    if media.get("__typename") == "Video":
        return None
    photo_url = _photo_url_from_node(media)
    if photo_url is not None:
        return ParsedMedia(kind="image", remote_url=photo_url, origin="quote")
    return None


def _extract_story_media(story: dict[str, Any], videos_by_id: dict[str, str]) -> list[ParsedMedia]:
    content_story = _dig(story, "comet_sections", "content", "story")
    attachments = (
        (content_story.get("attachments") if isinstance(content_story, dict) else None)
        or story.get("attachments")
        or _dig(story, "attached_story", "attachments")
        or []
    )
    if not isinstance(attachments, list):
        return []
    items: list[ParsedMedia] = []
    seen_urls: set[str] = set()

    def _add(parsed: ParsedMedia | None) -> None:
        if parsed is not None and parsed.remote_url not in seen_urls:
            seen_urls.add(parsed.remote_url)
            items.append(parsed)

    for att in attachments:
        if not isinstance(att, dict):
            continue
        style_att = _dig(att, "styles", "attachment")
        container = style_att if isinstance(style_att, dict) else att
        subs = _dig(container, "all_subattachments", "nodes") or container.get("subattachments")
        if isinstance(subs, list) and subs:
            for sub in subs:
                if isinstance(sub, dict):
                    _add(_media_from_attachment_media(sub.get("media"), videos_by_id))
            continue
        _add(_media_from_attachment_media(container.get("media"), videos_by_id))
    return items


def _first_video_url(node: Any) -> str | None:
    """First trusted progressive MP4 URL inside a scoped video query chunk."""
    stack: list[Any] = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            url = _video_url_from_node(cur)
            if url is not None:
                return url
            for val in reversed(list(cur.values())):
                if isinstance(val, (dict, list)):
                    stack.append(val)
        elif isinstance(cur, list):
            for item in reversed(cur):
                if isinstance(item, (dict, list)):
                    stack.append(item)
    return None


def _extract_video_page(
    chunks: list[dict[str, Any]],
) -> tuple[str | None, list[ParsedMedia], str]:
    posted_at: str | None = None
    text = ""
    video_url: str | None = None

    for data in chunks:
        if video_url is None:
            video_url = _first_video_url(data)
        if not text:
            cs = data.get("creation_story")
            if isinstance(cs, dict):
                text = _story_message(cs)
            if not text:
                for candidate in (
                    _dig(data, "message", "text"),
                    _dig(data, "message_preferred_body", "text"),
                    _dig(data, "title", "text"),
                ):
                    if isinstance(candidate, str) and candidate.strip():
                        text = candidate.strip()
                        break
        if posted_at is None:
            raw_ts = _walk_first_value(data, ("publish_time", "creation_time", "created_time"))
            posted_at = _epoch_iso(raw_ts)

    media = [ParsedMedia(kind="video", remote_url=video_url, origin="quote")] if video_url else []
    return posted_at, media, text


def _extract_reel_page(
    chunks: list[dict[str, Any]],
) -> tuple[str | None, list[ParsedMedia], str]:
    posted_at: str | None = None
    text = ""
    video_url: str | None = None

    for data in chunks:
        cs = _dig(data, "video", "creation_story")
        if isinstance(cs, dict):
            if video_url is None:
                pv = _dig(cs, "short_form_video_context", "playback_video")
                video_url = _video_url_from_node(pv)
            if posted_at is None:
                posted_at = _epoch_iso(cs.get("creation_time"))
            if not text:
                text = _story_message(cs)
        if video_url is None:
            atts = data.get("attachments")
            if isinstance(atts, list):
                for att in atts:
                    url = _video_url_from_node(_dig(att, "media"))
                    if url is not None:
                        video_url = url
                        break

    media = [ParsedMedia(kind="video", remote_url=video_url, origin="quote")] if video_url else []
    return posted_at, media, text


def _extract_post_page(
    chunks: list[dict[str, Any]],
) -> tuple[str | None, list[ParsedMedia], str]:
    story: dict[str, Any] | None = None
    for data in chunks:
        node = data.get("node_v2")
        if isinstance(node, dict):
            story = node
            break
        node = data.get("node")
        if isinstance(node, dict) and node.get("__typename") == "Story":
            story = node
            break
    if story is None:
        return None, [], ""
    videos_by_id = _index_videos_by_id(chunks)
    return (
        _story_creation_time(story),
        _extract_story_media(story, videos_by_id),
        _story_message(story),
    )


def _extract_photo_page(
    chunks: list[dict[str, Any]],
) -> tuple[str | None, list[ParsedMedia], str]:
    posted_at: str | None = None
    text = ""
    photo_url: str | None = None

    for data in chunks:
        curr = data.get("currMedia")
        if isinstance(curr, dict) and photo_url is None:
            photo_url = _photo_url_from_node(curr)
        if photo_url is None and data.get("__isMedia"):
            photo_url = _photo_url_from_node(data)
        if posted_at is None:
            posted_at = _epoch_iso(data.get("created_time"))
            if posted_at is None and isinstance(data.get("creation_story"), dict):
                posted_at = _story_creation_time(data["creation_story"])
        if not text and data.get("__isMedia"):
            msg = _dig(data, "message", "text") or _dig(data, "message_preferred_body", "text")
            if isinstance(msg, str) and msg.strip():
                text = msg.strip()

    media = [ParsedMedia(kind="image", remote_url=photo_url, origin="quote")] if photo_url else []
    return posted_at, media, text


def _extract_page(page_html: str) -> tuple[str | None, list[ParsedMedia], str] | None:
    """Parse target post metadata and media from Facebook SSR HTML, or ``None`` if absent."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for qname, data in _iter_relay_results(page_html):
        for query in _TARGET_QUERIES:
            if query in qname:
                grouped.setdefault(query, []).append(data)
                break

    if _REEL_QUERY in grouped:
        return _extract_reel_page(grouped[_REEL_QUERY])
    for query in _VIDEO_QUERIES:
        if query in grouped:
            return _extract_video_page(grouped[query])
    for query in _POST_QUERIES:
        if query in grouped:
            return _extract_post_page(grouped[query])
    photo_chunks = [c for q in _PHOTO_QUERIES for c in grouped.get(q, ())]
    if photo_chunks:
        return _extract_photo_page(photo_chunks)
    return None


def _valid_facebook_url(url: str) -> str | None:
    return facebook_post_url(url) or facebook_short_url(url)


def _fetch_resolved(
    start_url: str, *, get_page: Callable[[str], httpx.Response]
) -> tuple[str | None, str]:
    """Follow at most ``_MAX_REDIRECT_HOPS`` allowlisted Facebook redirects and return the page."""
    current = start_url
    for _ in range(_MAX_REDIRECT_HOPS + 1):
        resp = get_page(current)
        if resp.is_redirect:
            location = resp.headers.get("Location")
            next_url = _valid_facebook_url(location) if location else None
            if next_url is None:
                return None, current
            current = next_url
            continue
        if resp.status_code != 200 or len(resp.text) > _MAX_PAGE_CHARS:
            return None, current
        return resp.text, current
    return None, current


def chase(
    target: str,
    *,
    get_page: Callable[[str], httpx.Response],
    embed_result: Callable[[str, str | None, list[ParsedMedia], str], ChaseResult],
) -> ChaseResult:
    """``no_target`` for a non-Facebook link; ``not_accessible`` for an unreadable post.

    A throttled or unreachable Facebook raises once the retries are spent.
    """
    start_url = _valid_facebook_url(target)
    if start_url is None:
        return ChaseResult(outcome="no_target")
    page_html, resolved_url = _fetch_resolved(start_url, get_page=get_page)
    if page_html is None:
        return ChaseResult(outcome="not_accessible")
    extracted = _extract_page(page_html)
    for _ in range(_COLD_SHELL_RETRIES):
        if extracted is not None:
            break
        # Facebook intermittently serves a login-only shell on cold GETs of public posts.
        retry_html, _ = _fetch_resolved(resolved_url, get_page=get_page)
        extracted = _extract_page(retry_html) if retry_html is not None else None
    if extracted is None:
        return ChaseResult(outcome="not_accessible")
    posted_at, media, text = extracted
    return embed_result(target, posted_at, media, text)
