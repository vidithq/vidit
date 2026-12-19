"""AT Protocol (Bluesky) HTTP client: identity resolution, public thread reads, and bot PDS calls.

Pure HTTP/JSON layer with no dependency on ``tweet_ingest`` (mirroring ``services/x_api.py``):

* Public unauthenticated AppView (``https://public.api.bsky.app``): ``resolve_handle``,
  ``fetch_post_thread``.
* PLC Directory (``https://plc.directory``): ``resolve_pds_endpoint`` (allowlisted Bluesky PDS
  hosts only) for direct MP4 video blob retrieval.
* Authenticated PDS (default ``https://bsky.social``): ``create_session``, ``refresh_session``,
  ``fetch_mentions``, ``post_reply`` (with UTF-8 byte-offset link facets).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from app.cache import TTLCache
from app.core.urls import host_matches
from app.services.storage import scrub_log

logger = logging.getLogger(__name__)

_PUBLIC_API_BASE = "https://public.api.bsky.app/xrpc"
_PLC_DIRECTORY_BASE = "https://plc.directory"
_DEFAULT_PDS_URL = "https://bsky.social"
_PUBLIC_HTTP_TIMEOUT_S = 5.0
_BOT_HTTP_TIMEOUT_S = 15.0
_PUBLIC_USER_AGENT = "vidit-tweet-import/1.0"
_BOT_USER_AGENT = "vidit-bot/1.0"
_MENTIONS_PAGE_SIZE = 50
_MENTIONS_MAX_PAGES = 10
_POST_COLLECTION = "app.bsky.feed.post"
_URL_RE = re.compile(r"https?://[^\s<>\"'()]+")
BLUESKY_PDS_BASE_HOSTS = frozenset({"bsky.network", "bsky.social"})

_CACHE_TTL_S = 3600
_CACHE_MAX_ENTRIES = 256
_handle_cache = TTLCache(ttl=_CACHE_TTL_S, max_size=_CACHE_MAX_ENTRIES)
_pds_cache = TTLCache(ttl=_CACHE_TTL_S, max_size=_CACHE_MAX_ENTRIES)
_thread_cache = TTLCache(ttl=_CACHE_TTL_S, max_size=_CACHE_MAX_ENTRIES)


def _cache_clear() -> None:
    _handle_cache.invalidate()
    _pds_cache.invalidate()
    _thread_cache.invalidate()


class BlueskyApiError(RuntimeError):
    """An AT Protocol call failed: transport, auth, or unexpected schema."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        error_code: str = "",
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.retry_after = retry_after


class BlueskyNotFoundError(BlueskyApiError):
    """The Bluesky handle or post is gone, blocked, or not found."""


class BlueskyBusyError(BlueskyApiError):
    """Bluesky returned 429 or 5xx."""


class BlueskyUnreachableError(BlueskyApiError):
    """Transport error reaching Bluesky."""


@dataclass(frozen=True)
class BlueskySession:
    """An authenticated AT Protocol session for the bot account."""

    did: str
    handle: str
    access_jwt: str = field(repr=False)
    refresh_jwt: str = field(repr=False)


@dataclass(frozen=True)
class BlueskyMention:
    """One Bluesky notification where a post mentioned the bot account."""

    uri: str
    cid: str
    author_did: str
    author_handle: str  # normalized lowercase
    text: str
    indexed_at: str  # ISO 8601 UTC
    root_uri: str
    root_cid: str
    parent_uri: str | None = None
    parent_cid: str | None = None
    in_reply_to_did: str | None = None


def _parse_at_uri(uri: str) -> tuple[str, str, str] | None:
    if not uri.startswith("at://"):
        return None
    parts = uri.removeprefix("at://").split("/")
    if len(parts) != 3 or not all(parts) or not parts[0].startswith("did:"):
        return None
    return parts[0], parts[1], parts[2]


def _parse_retry_after(raw: str | None) -> float | None:
    if not raw:
        return None
    try:
        seconds = float(raw.strip())
    except ValueError:
        return None
    return seconds if seconds > 0 else None


def _public_get_json(
    url: str,
    *,
    params: dict[str, str] | None = None,
    client: httpx.Client | None = None,
    not_found_statuses: tuple[int, ...] = (400, 404),
) -> dict[str, Any] | None:
    headers = {"User-Agent": _PUBLIC_USER_AGENT, "Accept": "application/json"}
    try:
        if client is None:
            with httpx.Client(timeout=_PUBLIC_HTTP_TIMEOUT_S, follow_redirects=False) as own:
                resp = own.get(url, params=params, headers=headers)
        else:
            resp = client.get(url, params=params, headers=headers, timeout=_PUBLIC_HTTP_TIMEOUT_S)
    except httpx.HTTPError as exc:
        raise BlueskyUnreachableError(f"transport error: {exc}") from exc

    if resp.status_code == 429 or resp.status_code >= 500:
        raise BlueskyBusyError(
            f"Bluesky upstream returned {resp.status_code}",
            status_code=resp.status_code,
            retry_after=_parse_retry_after(resp.headers.get("Retry-After")),
        )
    if resp.status_code in not_found_statuses:
        return None
    if resp.status_code >= 300:
        raise BlueskyApiError(
            f"Bluesky upstream returned {resp.status_code}", status_code=resp.status_code
        )
    try:
        body = resp.json()
    except ValueError as exc:
        raise BlueskyApiError(f"unparseable Bluesky upstream body: {exc}") from exc
    if not isinstance(body, dict):
        raise BlueskyApiError("Bluesky upstream returned non-object body")
    return body


def resolve_handle(handle: str, *, client: httpx.Client | None = None) -> str | None:
    """Resolve a Bluesky handle to its immutable DID, or ``None`` if unknown."""
    cleaned = handle.strip().removeprefix("@").lower()
    if not cleaned:
        return None
    if cleaned.startswith("did:"):
        return cleaned
    cached: str | None = _handle_cache.get(cleaned)
    if cached is not None:
        return cached
    body = _public_get_json(
        f"{_PUBLIC_API_BASE}/com.atproto.identity.resolveHandle",
        params={"handle": cleaned},
        client=client,
    )
    did = body.get("did") if isinstance(body, dict) else None
    if not isinstance(did, str) or not did.startswith("did:"):
        return None
    _handle_cache.set(cleaned, did)
    return did


def resolve_handle_best_effort(handle: str, *, client: httpx.Client | None = None) -> str | None:
    """Resolve ``handle`` to its DID, returning ``None`` if Bluesky is unreachable."""
    try:
        return resolve_handle(handle, client=client)
    except BlueskyApiError as exc:
        logger.warning(
            "Could not resolve Bluesky DID for %s: %s",
            scrub_log(handle),
            scrub_log(str(exc)),
        )
        return None


def _validated_pds_base(endpoint: str) -> str | None:
    """Return normalized ``https://<host>`` if ``endpoint`` sits on an allowlisted Bluesky PDS."""
    try:
        parsed = urlparse(endpoint.strip())
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme != "https" or parsed.username or parsed.password or port:
        return None
    host = (parsed.hostname or "").lower()
    if not host or not any(host_matches(host, base) for base in BLUESKY_PDS_BASE_HOSTS):
        return None
    return f"https://{host}"


def resolve_pds_endpoint(did: str, *, client: httpx.Client | None = None) -> str | None:
    """Resolve the allowlisted PDS base URL for a ``did:plc`` account, or ``None``.

    Fail-soft: video blob resolution must never abort post ingestion.
    """
    if not did.startswith("did:plc:"):
        return None
    cached: str | None = _pds_cache.get(did)
    if cached is not None:
        return cached or None
    try:
        body = _public_get_json(
            f"{_PLC_DIRECTORY_BASE}/{quote(did, safe=':')}",
            client=client,
        )
    except BlueskyApiError:
        return None
    if not isinstance(body, dict):
        return None
    services = body.get("service")
    if not isinstance(services, list):
        return None
    for entry in services:
        if not isinstance(entry, dict):
            continue
        if entry.get("id") == "#atproto_pds" and isinstance(entry.get("serviceEndpoint"), str):
            base = _validated_pds_base(entry["serviceEndpoint"])
            if base is not None:
                _pds_cache.set(did, base)
                return base
            break
    _pds_cache.set(did, "")
    return None


def fetch_post_thread(
    actor: str,
    rkey: str,
    *,
    depth: int = 0,
    parent_height: int = 4,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Fetch an AT Protocol thread view for ``actor``/``rkey`` via the public AppView.

    Raises ``BlueskyNotFoundError`` when gone/blocked/missing, ``BlueskyBusyError`` on 429/5xx,
    ``BlueskyUnreachableError`` on transport failure, and ``BlueskyApiError`` on bad shapes.
    """
    did = actor if actor.startswith("did:") else resolve_handle(actor, client=client)
    if did is None:
        raise BlueskyNotFoundError("Bluesky account not found")
    uri = f"at://{did}/{_POST_COLLECTION}/{rkey}"
    cache_key = f"{uri}|{depth}|{parent_height}"
    cached: dict[str, Any] | None = _thread_cache.get(cache_key)
    if cached is not None:
        return cached
    body = _public_get_json(
        f"{_PUBLIC_API_BASE}/app.bsky.feed.getPostThread",
        params={"uri": uri, "depth": str(depth), "parentHeight": str(parent_height)},
        client=client,
    )
    if body is None:
        raise BlueskyNotFoundError("Bluesky post not accessible")
    thread = body.get("thread")
    if not isinstance(thread, dict):
        raise BlueskyApiError("Bluesky thread response missing thread object")
    thread_type = thread.get("$type")
    if thread_type in ("app.bsky.feed.defs#notFoundPost", "app.bsky.feed.defs#blockedPost"):
        raise BlueskyNotFoundError("Bluesky post not accessible")
    if not isinstance(thread.get("post"), dict):
        raise BlueskyApiError(f"Unexpected Bluesky thread shape: {thread_type!r}")
    _thread_cache.set(cache_key, thread)
    return thread


# ── Authenticated PDS API (bot mentions and replies) ──────────────────────


def _pds_json_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    ok_statuses: tuple[int, ...] = (200,),
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    try:
        if client is None:
            with httpx.Client(timeout=_BOT_HTTP_TIMEOUT_S) as own_client:
                resp = own_client.request(
                    method, url, params=params, json=json_body, headers=headers
                )
        else:
            resp = client.request(method, url, params=params, json=json_body, headers=headers)
    except httpx.HTTPError as exc:
        raise BlueskyUnreachableError(f"transport error: {exc}") from exc

    if resp.status_code not in ok_statuses:
        error_code = ""
        try:
            err_body = resp.json()
            if isinstance(err_body, dict) and isinstance(err_body.get("error"), str):
                error_code = err_body["error"]
        except ValueError:
            pass
        raise BlueskyApiError(
            f"PDS returned {resp.status_code}: {resp.text[:200]}",
            status_code=resp.status_code,
            error_code=error_code,
        )
    try:
        body = resp.json()
    except ValueError as exc:
        raise BlueskyApiError(f"unparseable PDS body: {exc}") from exc
    if not isinstance(body, dict):
        raise BlueskyApiError("PDS returned non-object body")
    return body


def create_session(
    *,
    identifier: str,
    app_password: str,
    pds_url: str = _DEFAULT_PDS_URL,
    client: httpx.Client | None = None,
) -> BlueskySession:
    """Authenticate the bot account with an App Password and return its session tokens."""
    base = pds_url.rstrip("/")
    body = _pds_json_request(
        "POST",
        f"{base}/xrpc/com.atproto.server.createSession",
        headers={"User-Agent": _BOT_USER_AGENT},
        json_body={"identifier": identifier.strip().removeprefix("@"), "password": app_password},
        client=client,
    )
    did = body.get("did")
    handle = body.get("handle")
    access_jwt = body.get("accessJwt")
    refresh_jwt = body.get("refreshJwt")
    if not all(isinstance(v, str) and v for v in (did, handle, access_jwt, refresh_jwt)):
        raise BlueskyApiError("createSession response missing required fields")
    return BlueskySession(
        did=str(did),
        handle=str(handle).lower(),
        access_jwt=str(access_jwt),
        refresh_jwt=str(refresh_jwt),
    )


def refresh_session(
    refresh_jwt: str,
    *,
    pds_url: str = _DEFAULT_PDS_URL,
    client: httpx.Client | None = None,
) -> BlueskySession:
    """Refresh an expired AT Protocol session using its ``refreshJwt``."""
    base = pds_url.rstrip("/")
    body = _pds_json_request(
        "POST",
        f"{base}/xrpc/com.atproto.server.refreshSession",
        headers={"Authorization": f"Bearer {refresh_jwt}", "User-Agent": _BOT_USER_AGENT},
        client=client,
    )
    did = body.get("did")
    handle = body.get("handle")
    access_jwt = body.get("accessJwt")
    next_refresh = body.get("refreshJwt")
    if not all(isinstance(v, str) and v for v in (did, handle, access_jwt, next_refresh)):
        raise BlueskyApiError("refreshSession response missing required fields")
    return BlueskySession(
        did=str(did),
        handle=str(handle).lower(),
        access_jwt=str(access_jwt),
        refresh_jwt=str(next_refresh),
    )


def _parse_iso_utc(raw: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def fetch_mentions(
    session: BlueskySession,
    *,
    since_indexed_at: datetime | None = None,
    pds_url: str = _DEFAULT_PDS_URL,
    client: httpx.Client | None = None,
) -> list[BlueskyMention]:
    """Fetch mention notifications newer than ``since_indexed_at``, ordered oldest first."""
    base = pds_url.rstrip("/")
    url = f"{base}/xrpc/app.bsky.notification.listNotifications"
    headers = {"Authorization": f"Bearer {session.access_jwt}", "User-Agent": _BOT_USER_AGENT}
    mentions: list[BlueskyMention] = []
    cursor: str | None = None

    for _ in range(_MENTIONS_MAX_PAGES):
        params: dict[str, Any] = {
            "limit": str(_MENTIONS_PAGE_SIZE),
            "reasons": ["mention"],
        }
        if cursor is not None:
            params["cursor"] = cursor
        body = _pds_json_request(
            "GET",
            url,
            headers=headers,
            params=params,
            client=client,
        )
        notifications = body.get("notifications")
        if not isinstance(notifications, list) or not notifications:
            break

        reached_watermark = False
        for notif in notifications:
            if not isinstance(notif, dict) or notif.get("reason") != "mention":
                continue
            uri = notif.get("uri")
            cid = notif.get("cid")
            indexed_at_raw = notif.get("indexedAt")
            author = notif.get("author")
            if (
                not isinstance(uri, str)
                or not isinstance(cid, str)
                or not isinstance(indexed_at_raw, str)
                or not isinstance(author, dict)
            ):
                continue
            indexed_dt = _parse_iso_utc(indexed_at_raw)
            if (
                since_indexed_at is not None
                and indexed_dt is not None
                and indexed_dt <= since_indexed_at
            ):
                reached_watermark = True
                continue
            author_did = author.get("did")
            author_handle = author.get("handle")
            if not isinstance(author_did, str) or not isinstance(author_handle, str):
                continue
            record = notif.get("record")
            record_dict = record if isinstance(record, dict) else {}
            raw_text = record_dict.get("text")
            text = raw_text if isinstance(raw_text, str) else ""

            root_uri, root_cid = uri, cid
            parent_uri: str | None = None
            parent_cid: str | None = None
            in_reply_to_did: str | None = None
            reply = record_dict.get("reply")
            if isinstance(reply, dict):
                root = reply.get("root")
                parent = reply.get("parent")
                if (
                    isinstance(root, dict)
                    and isinstance(root.get("uri"), str)
                    and isinstance(root.get("cid"), str)
                ):
                    root_uri, root_cid = root["uri"], root["cid"]
                if (
                    isinstance(parent, dict)
                    and isinstance(parent.get("uri"), str)
                    and isinstance(parent.get("cid"), str)
                ):
                    parent_uri, parent_cid = parent["uri"], parent["cid"]
                    parsed_parent = _parse_at_uri(parent_uri)
                    if parsed_parent is not None:
                        in_reply_to_did = parsed_parent[0]

            mentions.append(
                BlueskyMention(
                    uri=uri,
                    cid=cid,
                    author_did=author_did,
                    author_handle=author_handle.lower(),
                    text=text,
                    indexed_at=indexed_at_raw,
                    root_uri=root_uri,
                    root_cid=root_cid,
                    parent_uri=parent_uri,
                    parent_cid=parent_cid,
                    in_reply_to_did=in_reply_to_did,
                )
            )
        if reached_watermark:
            break
        next_cursor = body.get("cursor")
        if not isinstance(next_cursor, str) or not next_cursor:
            break
        cursor = next_cursor
    else:
        logger.warning(
            "Bluesky mentions backlog exceeded %d pages; oldest overflow will be skipped",
            _MENTIONS_MAX_PAGES,
        )

    mentions.sort(key=lambda m: (m.indexed_at, m.uri))
    return mentions


def build_link_facets(text: str) -> list[dict[str, Any]]:
    """Build AT Protocol link facets with UTF-8 byte indices for every URL in ``text``."""
    facets: list[dict[str, Any]] = []
    for match in _URL_RE.finditer(text):
        raw_url = match.group(0).rstrip(".,;:!?")
        if not raw_url:
            continue
        start_char = match.start()
        end_char = start_char + len(raw_url)
        byte_start = len(text[:start_char].encode("utf-8"))
        byte_end = len(text[:end_char].encode("utf-8"))
        facets.append(
            {
                "index": {"byteStart": byte_start, "byteEnd": byte_end},
                "features": [
                    {
                        "$type": "app.bsky.richtext.facet#link",
                        "uri": raw_url,
                    }
                ],
            }
        )
    return facets


def post_reply(
    session: BlueskySession,
    *,
    text: str,
    parent_uri: str,
    parent_cid: str,
    root_uri: str,
    root_cid: str,
    pds_url: str = _DEFAULT_PDS_URL,
    client: httpx.Client | None = None,
) -> str:
    """Publish ``text`` as an in-thread reply and return the new post's AT URI."""
    base = pds_url.rstrip("/")
    record: dict[str, Any] = {
        "$type": _POST_COLLECTION,
        "text": text,
        "createdAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "reply": {
            "root": {"uri": root_uri, "cid": root_cid},
            "parent": {"uri": parent_uri, "cid": parent_cid},
        },
    }
    facets = build_link_facets(text)
    if facets:
        record["facets"] = facets
    body = _pds_json_request(
        "POST",
        f"{base}/xrpc/com.atproto.repo.createRecord",
        headers={"Authorization": f"Bearer {session.access_jwt}", "User-Agent": _BOT_USER_AGENT},
        json_body={
            "repo": session.did,
            "collection": _POST_COLLECTION,
            "record": record,
        },
        ok_statuses=(200, 201),
        client=client,
    )
    uri = body.get("uri")
    if not isinstance(uri, str) or not uri:
        raise BlueskyApiError("createRecord succeeded without returning a post URI")
    return uri
