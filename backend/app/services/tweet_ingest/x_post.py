"""X I/O: one post read through the X API, its cache, and the payload mappers.

Endpoint: ``GET /2/tweets?ids=<id>`` with the app-only bearer token
(``X_BOT_BEARER_TOKEN``). The multi-post lookup serves the single read because
its rate limit is the higher of the two. X bills every post, media object and
author a read returns, so the request names only what the mappers read.

Cache: in-memory TTL (1h) keyed by post id, so a repeated read skips the billed
round trip. Process-local; restarts wipe it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import httpx

from app.cache import TTLCache
from app.services.x_api import API_BASE, referenced_post_id

from .errors import TweetFetchFailed, TweetNotAccessible
from .http import USER_AGENT, http_get
from .records import (
    MediaKind,
    ParsedMedia,
    SourceLink,
    SourcePost,
    extract_source_links,
    mp4_urls_by_bitrate,
)
from .retry import retrying
from .urls import is_trusted_media_url

_POSTS_ENDPOINT = f"{API_BASE}/tweets"
_READ_PARAMS = {
    "tweet.fields": (
        "created_at,author_id,in_reply_to_user_id,referenced_tweets,entities,attachments,note_tweet"
    ),
    "expansions": "attachments.media_keys,author_id",
    "media.fields": "type,url,variants",
    "user.fields": "username",
}
# The problems X reports for a post it serves to nobody: gone, or protected,
# suspended or withheld.
_NOT_ACCESSIBLE_PROBLEMS = ("/resource-not-found", "/not-authorized-for-resource")

_CACHE_TTL_S = 3600
# Hard cap: TTL alone prunes only on re-access, so a scraper varying IDs could
# accumulate ~10k entries. 256 covers the analyst hot set.
_CACHE_MAX_ENTRIES = 256
_cache = TTLCache(ttl=_CACHE_TTL_S, max_size=_CACHE_MAX_ENTRIES)


def _cache_clear() -> None:
    _cache.invalidate()


def cache_raw_post(post: dict[str, Any], includes: dict[str, Any] | None = None) -> XPost | None:
    """Store an X API v2 post object (for example from a filtered stream event) in the read cache.

    Avoids a redundant billed ``GET /2/tweets`` lookup when the worker drains the mention moments
    later in the same process.
    """
    tweet_id = post.get("id")
    if not isinstance(tweet_id, str) or not tweet_id.isascii() or not tweet_id.isdigit():
        return None
    mapped = _map_post(tweet_id, post, includes if isinstance(includes, dict) else {})
    _cache.set(tweet_id, mapped)
    return mapped


@dataclass(frozen=True)
class XPost:
    """One post as the X API serves it, reduced to what the ingestion reads."""

    post_id: str
    # The screen name, ``None`` when the response carries no author.
    author: str | None
    text: str
    created_at: str
    # Kind and CDN URL on a trusted host, in the post's order.
    media: tuple[tuple[MediaKind, str], ...]
    # The post this one replies to, only when the same author wrote it: the
    # acquisition never reads another author's parent.
    own_parent_id: str | None
    quoted_id: str | None
    links: tuple[SourceLink, ...]
    # Lower-bitrate trusted MP4 variants per entry in ``media`` (empty for photos).
    media_fallbacks: tuple[tuple[str, ...], ...] = ()

    def parsed_media(self, origin: Literal["op", "quote"]) -> list[ParsedMedia]:
        return [
            ParsedMedia(
                kind=kind,
                remote_url=url,
                origin=origin,
                fallback_urls=self.media_fallbacks[idx] if idx < len(self.media_fallbacks) else (),
            )
            for idx, (kind, url) in enumerate(self.media)
        ]


def fetch_post(tweet_id: str, *, client: httpx.Client | None = None) -> XPost:
    """The post ``tweet_id`` read through the X API.

    ``client`` is for tests (a `MockTransport`). Raises:

    * ``TweetNotAccessible`` when X serves the post to nobody.
    * ``TweetUpstreamBusy`` on a 429 or an X 5xx (the route answers ``503``).
    * ``TweetUpstreamUnreachable`` on a timeout or transport error, and
      ``TweetFetchFailed`` on any other failure: no bearer token, a refused
      request (credentials, credits), or an unusable body.

    Busy and unreachable upstreams are retried (:mod:`tweet_ingest.retry`); the
    cache sits outside the retried round trip. A refusal is never cached: a
    restriction can be lifted.
    """
    cached: XPost | None = _cache.get(tweet_id)
    if cached is not None:
        return cached
    post = retrying(lambda: _read_post(tweet_id, client=client), what=f"tweet {tweet_id}")
    _cache.set(tweet_id, post)
    return post


def _read_post(tweet_id: str, *, client: httpx.Client | None) -> XPost:
    """One round trip, mapped to a post or a raise; the unit :func:`fetch_post`
    retries (no cache access)."""
    # Local import keeps ``tweet_ingest`` importable on its own.
    from app.config import settings

    token = settings.x_bot_bearer_token
    if not token:
        raise TweetFetchFailed("X_BOT_BEARER_TOKEN is not set: X posts cannot be read")
    resp = http_get(
        _POSTS_ENDPOINT,
        headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT},
        client=client,
        params={**_READ_PARAMS, "ids": tweet_id},
    )
    if resp.status_code != 200:
        raise TweetFetchFailed(f"X API returned {resp.status_code}: {resp.text[:200]}")
    try:
        body = resp.json()
    except ValueError as exc:
        raise TweetFetchFailed(f"unparseable X API body: {exc}") from exc
    if not isinstance(body, dict):
        raise TweetFetchFailed("X API returned a non-object body")

    data = body.get("data")
    post = data[0] if isinstance(data, list) and data else None
    if not isinstance(post, dict):
        raise _refusal(body)
    includes = body.get("includes")
    return _map_post(tweet_id, post, includes if isinstance(includes, dict) else {})


def _refusal(body: dict[str, Any]) -> TweetFetchFailed | TweetNotAccessible:
    """Why a 200 carries no post: X reports it as a problem in ``errors``."""
    errors = body.get("errors")
    problems = [
        entry.get("type")
        for entry in (errors if isinstance(errors, list) else [])
        if isinstance(entry, dict)
    ]
    if any(
        isinstance(problem, str) and problem.endswith(_NOT_ACCESSIBLE_PROBLEMS)
        for problem in problems
    ):
        return TweetNotAccessible("Post not served by X (gone, protected or withheld)")
    return TweetFetchFailed(f"X API returned no post: {problems!r}")


def _str(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _author(post: dict[str, Any], includes: dict[str, Any]) -> str | None:
    users = includes.get("users")
    for user in users if isinstance(users, list) else []:
        if isinstance(user, dict) and user.get("id") == post.get("author_id"):
            return _str(user.get("username")) or None
    return None


def _media(
    post: dict[str, Any], includes: dict[str, Any]
) -> tuple[tuple[tuple[MediaKind, str], ...], tuple[tuple[str, ...], ...]]:
    """The post's media in its declared order: a photo's ``url``, or a video's/gif's
    highest-bitrate mp4 variant alongside its lower-bitrate fallbacks. Entries off the
    trusted hosts are dropped."""
    attachments = post.get("attachments")
    keys = attachments.get("media_keys") if isinstance(attachments, dict) else None
    entries = includes.get("media")
    by_key = {
        entry.get("media_key"): entry
        for entry in (entries if isinstance(entries, list) else [])
        if isinstance(entry, dict)
    }
    out: list[tuple[MediaKind, str]] = []
    fallbacks: list[tuple[str, ...]] = []
    for key in keys if isinstance(keys, list) else []:
        entry = by_key.get(key)
        if entry is None:
            continue
        if entry.get("type") == "photo":
            url = entry.get("url")
            if isinstance(url, str) and url and is_trusted_media_url(url):
                out.append(("image", url))
                fallbacks.append(())
        elif entry.get("type") in ("video", "animated_gif"):
            urls = tuple(
                u
                for u in mp4_urls_by_bitrate(entry.get("variants"), bitrate_key="bit_rate")
                if is_trusted_media_url(u)
            )
            if urls:
                out.append(("video", urls[0]))
                fallbacks.append(urls[1:])
    return tuple(out), tuple(fallbacks)


def _links(post: dict[str, Any], note: Any) -> tuple[SourceLink, ...]:
    """The links of the full text, then the post's own: a long post lists its
    in-text links under ``note_tweet`` and its quote link on the post."""
    out: list[SourceLink] = []
    seen: set[str] = set()
    for container in (note, post):
        for link in extract_source_links(container) if isinstance(container, dict) else []:
            if link.url not in seen:
                seen.add(link.url)
                out.append(link)
    return tuple(out)


def _map_post(tweet_id: str, post: dict[str, Any], includes: dict[str, Any]) -> XPost:
    # ``text`` stops at 280 characters; a longer post carries the whole of it in ``note_tweet``.
    note = post.get("note_tweet")
    full_text = note.get("text") if isinstance(note, dict) else None
    author_id = post.get("author_id")
    own_reply = isinstance(author_id, str) and post.get("in_reply_to_user_id") == author_id
    media, media_fallbacks = _media(post, includes)
    return XPost(
        post_id=tweet_id,
        author=_author(post, includes),
        text=full_text if isinstance(full_text, str) else _str(post.get("text")),
        created_at=_str(post.get("created_at")),
        media=media,
        own_parent_id=referenced_post_id(post, "replied_to") if own_reply else None,
        quoted_id=referenced_post_id(post, "quoted"),
        links=_links(post, note),
        media_fallbacks=media_fallbacks,
    )


def source_post(post: XPost) -> SourcePost | None:
    """``post`` as a source, ``None`` without an author (an authorless post cannot be
    attributed). Its media is fetched as source footage (``origin="quote"``).
    """
    if post.author is None:
        return None
    return SourcePost.x_status(
        post.post_id,
        post.author,
        text=post.text,
        posted_at=post.created_at or None,
        media=post.parsed_media("quote"),
        quoted_status_id=post.quoted_id,
        external_sources=list(post.links),
    )
