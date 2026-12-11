"""Bluesky I/O adapter for ``tweet_ingest``: retries, error mapping, and ``TweetRecord`` mapping."""

from __future__ import annotations

from typing import Any, Literal
from urllib.parse import quote

import httpx

from app.services.bluesky_api import (
    BlueskyApiError,
    BlueskyBusyError,
    BlueskyNotFoundError,
    BlueskyUnreachableError,
    resolve_pds_endpoint,
)
from app.services.bluesky_api import (
    fetch_post_thread as _raw_fetch_post_thread,
)

from .errors import (
    TweetFetchFailed,
    TweetNotAccessible,
    TweetUpstreamBusy,
    TweetUpstreamUnreachable,
)
from .records import ParsedMedia, SourceLink, SourcePost, TweetRecord
from .retry import retrying
from .urls import canonical_bluesky_post_url, is_trusted_media_url, parse_at_uri


def _str_field(mapping: Any, key: str, default: str = "") -> str:
    if isinstance(mapping, dict):
        value = mapping.get(key)
        if isinstance(value, str):
            return value
    return default


def _opt_str_field(mapping: Any, key: str) -> str | None:
    if isinstance(mapping, dict):
        value = mapping.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def fetch_bluesky_thread(
    actor: str,
    rkey: str,
    *,
    depth: int = 0,
    parent_height: int = 4,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch a Bluesky post thread under the shared retry schedule and ``tweet_ingest`` errors."""

    def _once() -> dict[str, Any]:
        try:
            return _raw_fetch_post_thread(
                actor, rkey, depth=depth, parent_height=parent_height, client=client
            )
        except BlueskyNotFoundError as exc:
            raise TweetNotAccessible(str(exc)) from exc
        except BlueskyBusyError as exc:
            raise TweetUpstreamBusy(str(exc), retry_after=exc.retry_after) from exc
        except BlueskyUnreachableError as exc:
            raise TweetUpstreamUnreachable(str(exc)) from exc
        except BlueskyApiError as exc:
            raise TweetFetchFailed(str(exc)) from exc

    return retrying(_once, what=f"bluesky {actor}/{rkey}")


def _extract_link_facets(text: str, record: dict[str, Any], embed: Any) -> list[SourceLink]:
    """Extract link facets (with truncated display slices for expansion) and external card URLs."""
    links: list[SourceLink] = []
    seen_urls: set[str] = set()
    text_bytes = text.encode("utf-8")
    facets = record.get("facets")
    if isinstance(facets, list):
        for facet in facets:
            if not isinstance(facet, dict):
                continue
            index = facet.get("index")
            features = facet.get("features")
            if not isinstance(index, dict) or not isinstance(features, list):
                continue
            byte_start = index.get("byteStart")
            byte_end = index.get("byteEnd")
            if not isinstance(byte_start, int) or not isinstance(byte_end, int):
                continue
            if byte_start < 0 or byte_end <= byte_start or byte_end > len(text_bytes):
                continue
            display = text_bytes[byte_start:byte_end].decode("utf-8", errors="ignore")
            for feature in features:
                if not isinstance(feature, dict):
                    continue
                if feature.get("$type") != "app.bsky.richtext.facet#link":
                    continue
                uri = feature.get("uri")
                if not isinstance(uri, str) or not uri.startswith(("http://", "https://")):
                    continue
                shortlink = display if display and display != uri else None
                links.append(SourceLink(url=uri, shortlink=shortlink))
                seen_urls.add(uri)

    external = None
    if isinstance(embed, dict):
        if embed.get("$type") == "app.bsky.embed.external#view":
            external = embed.get("external")
        elif embed.get("$type") == "app.bsky.embed.recordWithMedia#view":
            media = embed.get("media")
            if isinstance(media, dict) and media.get("$type") == "app.bsky.embed.external#view":
                external = media.get("external")
    if isinstance(external, dict):
        ext_uri = external.get("uri")
        if (
            isinstance(ext_uri, str)
            and ext_uri.startswith(("http://", "https://"))
            and ext_uri not in seen_urls
        ):
            links.append(SourceLink(url=ext_uri))
            seen_urls.add(ext_uri)
    return links


def _video_cid(embed: dict[str, Any], record_embed: Any) -> str | None:
    cid = embed.get("cid")
    if isinstance(cid, str) and cid:
        return cid
    if isinstance(record_embed, dict):
        video = record_embed.get("video")
        if isinstance(video, dict):
            ref = video.get("ref")
            if isinstance(ref, dict) and isinstance(ref.get("$link"), str):
                return str(ref["$link"])
    return None


def _extract_media_from_embed(
    embed: Any,
    *,
    record_embed: Any = None,
    author_did: str,
    origin: Literal["op", "quote"],
    client: httpx.Client | None = None,
) -> list[ParsedMedia]:
    if not isinstance(embed, dict):
        return []
    embed_type = embed.get("$type")
    if embed_type == "app.bsky.embed.images#view":
        images = embed.get("images")
        if not isinstance(images, list):
            return []
        result: list[ParsedMedia] = []
        for image in images:
            if not isinstance(image, dict):
                continue
            url = image.get("fullsize")
            if isinstance(url, str) and is_trusted_media_url(url):
                result.append(ParsedMedia(kind="image", remote_url=url, origin=origin))
        return result
    if embed_type == "app.bsky.embed.video#view":
        cid = _video_cid(embed, record_embed)
        if cid is None:
            return []
        pds = resolve_pds_endpoint(author_did, client=client)
        if pds is None:
            return []
        blob_url = (
            f"{pds}/xrpc/com.atproto.sync.getBlob"
            f"?did={quote(author_did, safe='')}&cid={quote(cid, safe='')}"
        )
        if is_trusted_media_url(blob_url):
            return [ParsedMedia(kind="video", remote_url=blob_url, origin=origin)]
        return []
    if embed_type == "app.bsky.embed.recordWithMedia#view":
        inner_record_media = record_embed.get("media") if isinstance(record_embed, dict) else None
        return _extract_media_from_embed(
            embed.get("media"),
            record_embed=inner_record_media,
            author_did=author_did,
            origin=origin,
            client=client,
        )
    return []


def _extract_quote_from_embed(
    embed: Any, *, client: httpx.Client | None = None
) -> SourcePost | None:
    if not isinstance(embed, dict):
        return None
    embed_type = embed.get("$type")
    rec: Any = None
    if embed_type == "app.bsky.embed.record#view":
        rec = embed.get("record")
    elif embed_type == "app.bsky.embed.recordWithMedia#view":
        wrapper = embed.get("record")
        if isinstance(wrapper, dict):
            rec = wrapper.get("record")
    if not isinstance(rec, dict) or rec.get("$type") != "app.bsky.embed.record#viewRecord":
        return None
    uri = rec.get("uri")
    parsed_uri = parse_at_uri(uri) if isinstance(uri, str) else None
    if parsed_uri is None:
        return None
    repo_did, _, rkey = parsed_uri
    author = rec.get("author")
    author_did = _opt_str_field(author, "did") or repo_did
    author_handle = (_opt_str_field(author, "handle") or author_did).lower()
    value = rec.get("value")
    value_dict = value if isinstance(value, dict) else {}
    text = _str_field(value_dict, "text")
    created_at = _opt_str_field(value_dict, "createdAt") or _opt_str_field(rec, "indexedAt")

    embeds = rec.get("embeds")
    media: list[ParsedMedia] = []
    if isinstance(embeds, list):
        for item in embeds:
            media.extend(
                _extract_media_from_embed(
                    item,
                    record_embed=value_dict.get("embed"),
                    author_did=author_did,
                    origin="quote",
                    client=client,
                )
            )
    first_embed = embeds[0] if isinstance(embeds, list) and embeds else None
    return SourcePost(
        url=canonical_bluesky_post_url(author_handle, rkey),
        posted_at=created_at,
        media=media,
        status_id=uri,
        author=author_handle,
        author_did=author_did,
        text=text,
        external_sources=_extract_link_facets(text, value_dict, first_embed),
    )


def _reply_parent_uri(record: dict[str, Any]) -> str | None:
    reply = record.get("reply")
    if not isinstance(reply, dict):
        return None
    parent = reply.get("parent")
    if not isinstance(parent, dict):
        return None
    uri = parent.get("uri")
    return uri if isinstance(uri, str) and uri.startswith("at://") else None


def post_view_to_record(
    post_view: dict[str, Any],
    *,
    client: httpx.Client | None = None,
) -> TweetRecord:
    """Convert an ``app.bsky.feed.defs#postView`` into a normalized ``TweetRecord``."""
    uri = post_view.get("uri")
    parsed_uri = parse_at_uri(uri) if isinstance(uri, str) else None
    if parsed_uri is None:
        raise TweetFetchFailed(f"Bluesky post missing valid AT URI: {uri!r}")
    repo_did, _, rkey = parsed_uri
    author = post_view.get("author")
    author_did = _opt_str_field(author, "did") or repo_did
    author_handle = (_opt_str_field(author, "handle") or author_did).lower()
    record = post_view.get("record")
    record_dict = record if isinstance(record, dict) else {}
    text = _str_field(record_dict, "text")
    created_at = (
        _opt_str_field(record_dict, "createdAt") or _opt_str_field(post_view, "indexedAt") or ""
    )
    embed = post_view.get("embed")
    media = _extract_media_from_embed(
        embed,
        record_embed=record_dict.get("embed"),
        author_did=author_did,
        origin="op",
        client=client,
    )
    quoted = _extract_quote_from_embed(embed, client=client)
    return TweetRecord(
        tweet_id=rkey,
        handle=author_handle,
        text=text,
        created_at=created_at,
        media=media,
        in_reply_to_status_id=_reply_parent_uri(record_dict),
        quoted=quoted,
        quoted_status_id=quoted.status_id if quoted is not None else None,
        external_sources=_extract_link_facets(text, record_dict, embed),
        permalink=canonical_bluesky_post_url(author_handle, rkey),
        post_uri=uri,
        author_did=author_did,
    )


def post_view_to_source(
    post_view: dict[str, Any],
    *,
    target_url: str,
    client: httpx.Client | None = None,
) -> SourcePost | None:
    """Convert an ``app.bsky.feed.defs#postView`` into a chased ``SourcePost``."""
    uri = post_view.get("uri")
    parsed_uri = parse_at_uri(uri) if isinstance(uri, str) else None
    if parsed_uri is None:
        return None
    author = post_view.get("author")
    author_did = _opt_str_field(author, "did") or parsed_uri[0]
    author_handle = (_opt_str_field(author, "handle") or author_did).lower()
    record = post_view.get("record")
    record_dict = record if isinstance(record, dict) else {}
    text = _str_field(record_dict, "text")
    created_at = _opt_str_field(record_dict, "createdAt") or _opt_str_field(post_view, "indexedAt")
    media = _extract_media_from_embed(
        post_view.get("embed"),
        record_embed=record_dict.get("embed"),
        author_did=author_did,
        origin="quote",
        client=client,
    )
    if created_at is None and not media:
        return None
    return SourcePost(
        url=target_url,
        posted_at=created_at,
        media=media,
        status_id=None,
        author=author_handle,
        author_did=author_did,
        text=text,
        external_sources=_extract_link_facets(text, record_dict, post_view.get("embed")),
    )
