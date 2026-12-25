"""Paid X API v2 client: mentions read, filtered stream, recent search, and reply write.

Only the bot pipeline (``services/bot``, ``services/x_stream``) uses it; the post read
every import shares is ``tweet_ingest.x_post``. No SDK, because each call is billed
per resource:

* ``GET /2/users/:id/mentions``: billed per post read. ``since_id`` keeps runs
  incremental.
* ``GET /2/tweets/search/stream`` and ``/rules``: real-time filtered stream billed
  only for posts matching active rules.
* ``GET /2/tweets/search/recent``: billed per post returned, used for linked-author
  catch-up when the filtered stream is active.
* ``POST /2/tweets``: billed per reply. Every bot reply answers a post that
  tags the bot, which X bills as a summoned reply at one rate with or
  without a URL (unlike ordinary posts carrying a URL).

Reads and stream rules use the app-only bearer token. Posting uses OAuth 1.0a user
context (static credentials, no refresh flow).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

API_BASE = "https://api.x.com/2"
_HTTP_TIMEOUT_S = 15.0
_WEBHOOK_TIMEOUT_S = 30.0
_USER_AGENT = "vidit-bot/1.0"
# The page cap stops a runaway backlog from looping a paid call. The timeline
# pages newest-first, so past the cap the OLDEST mentions are dropped for good
# once the caller's ``since_id`` advances (needs 1000+ new mentions; logged).
_MENTIONS_PAGE_SIZE = 100
_MENTIONS_MAX_PAGES = 10

# X's recent search endpoint covers the trailing 7 days and rejects an older ``since_id``
# with 400. Drop a real snowflake ``since_id`` older than 6d23h so recovery stays seamless.
_TWITTER_EPOCH_MS = 1_288_834_974_657
_RECENT_SEARCH_WINDOW_MS = (7 * 86_400 - 3_600) * 1000
_REAL_SNOWFLAKE_MIN_MS = 1_600_000_000_000

STREAM_URL = f"{API_BASE}/tweets/search/stream"
STREAM_RULES_URL = f"{API_BASE}/tweets/search/stream/rules"
STREAM_RULE_MAX_LEN = 1024
# X's recent search endpoint caps the `query` parameter at 512 characters on pay-per-use/Basic,
# whereas filtered stream rules allow 1,024 characters.
RECENT_SEARCH_QUERY_MAX_LEN = 512
_VALID_HANDLE_RE = re.compile(r"^[a-z0-9_]{1,15}$")
STREAM_PARAMS: dict[str, str] = {
    "tweet.fields": (
        "created_at,author_id,conversation_id,in_reply_to_user_id,"
        "referenced_tweets,entities,attachments,note_tweet"
    ),
    "expansions": "attachments.media_keys,author_id",
    "media.fields": "type,url,variants",
    "user.fields": "username",
}


class XApiError(RuntimeError):
    """The paid X API call failed: transport, auth, or unexpected schema."""


@dataclass(frozen=True)
class Mention:
    """One tweet mentioning the bot, as read from the timeline, stream, or webhook."""

    tweet_id: str
    author_id: str
    author_handle: str  # normalized: lowercase, no leading @
    text: str
    # Loop guard: a tag on the bot's own reply must not earn another reply.
    in_reply_to_user_id: str | None = None
    # Read by ``bot._tag_is_inherited``: X inserts inherited mentions into
    # replies. ``None`` means not a reply, so every mention is typed.
    in_reply_to_status_id: str | None = None
    # Root post id of the conversation thread; used by the filtered stream viral guard.
    conversation_id: str | None = None


@dataclass(frozen=True)
class StreamRule:
    """One X API v2 filtered stream rule."""

    id: str
    value: str
    tag: str | None = None


def _json_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    params: dict[str, str] | None = None,
    json_body: dict[str, object] | None = None,
    ok_statuses: tuple[int, ...],
    client: httpx.Client | None,
) -> dict[str, object]:
    """Run one X API call and return its JSON object body.

    Reuses the caller's ``httpx.Client`` (tests inject a mock transport) and
    folds every failure into :class:`XApiError` so no httpx type leaks.
    """
    try:
        if client is None:
            with httpx.Client(timeout=_HTTP_TIMEOUT_S) as own_client:
                resp = own_client.request(
                    method, url, params=params, json=json_body, headers=headers
                )
        else:
            resp = client.request(method, url, params=params, json=json_body, headers=headers)
    except httpx.HTTPError as exc:
        raise XApiError(f"transport error: {exc}") from exc
    if resp.status_code not in ok_statuses:
        raise XApiError(f"upstream returned {resp.status_code}: {resp.text[:200]}")
    try:
        body = resp.json()
    except ValueError as exc:
        raise XApiError(f"unparseable upstream body: {exc}") from exc
    if not isinstance(body, dict):
        raise XApiError("upstream returned non-object body")
    return body


def referenced_post_id(tweet: dict[str, object], kind: str) -> str | None:
    """The id of the post ``tweet`` references as ``kind``, or ``None``.

    ``referenced_tweets`` lists the parent (``replied_to``), the quote
    (``quoted``) and the repost (``retweeted``) together.
    """
    referenced = tweet.get("referenced_tweets")
    if not isinstance(referenced, list):
        return None
    for reference in referenced:
        if not isinstance(reference, dict) or reference.get("type") != kind:
            continue
        post_id = reference.get("id")
        if isinstance(post_id, str) and post_id:
            return post_id
    return None


def _handles_from_includes(includes: object) -> dict[str, str]:
    users = includes.get("users") if isinstance(includes, dict) else None
    handle_by_id: dict[str, str] = {}
    if isinstance(users, list):
        for user in users:
            if not isinstance(user, dict):
                continue
            uid, username = user.get("id"), user.get("username")
            if isinstance(uid, str) and isinstance(username, str):
                handle_by_id[uid] = username.lower()
    return handle_by_id


def _tweet_to_mention(tweet: object, handle_by_id: dict[str, str]) -> Mention | None:
    if not isinstance(tweet, dict):
        return None
    tweet_id = tweet.get("id")
    author_id = tweet.get("author_id")
    # A dropped mention leaves no ledger trace, so log schema surprises.
    # Non-numeric ids would break the sort and cursor cast.
    if (
        not isinstance(tweet_id, str)
        or not tweet_id.isascii()
        or not tweet_id.isdigit()
        or not isinstance(author_id, str)
    ):
        logger.warning("Dropping malformed mention entry: %r", tweet)
        return None
    handle = handle_by_id.get(author_id)
    if handle is None:
        logger.warning(
            "Dropping mention %s: author %s missing from includes",
            tweet_id,
            author_id,
        )
        return None
    note = tweet.get("note_tweet")
    full_text = note.get("text") if isinstance(note, dict) else None
    text = full_text if isinstance(full_text, str) else tweet.get("text")
    reply_to = tweet.get("in_reply_to_user_id")
    conversation_id = tweet.get("conversation_id")
    return Mention(
        tweet_id=tweet_id,
        author_id=author_id,
        author_handle=handle,
        text=text if isinstance(text, str) else "",
        in_reply_to_user_id=reply_to if isinstance(reply_to, str) else None,
        in_reply_to_status_id=referenced_post_id(tweet, "replied_to"),
        conversation_id=(
            conversation_id
            if isinstance(conversation_id, str)
            and conversation_id.isascii()
            and conversation_id.isdigit()
            else None
        ),
    )


def _paginated_mentions(
    url: str,
    *,
    base_params: dict[str, str],
    bearer_token: str,
    since_id: str | None,
    client: httpx.Client | None,
) -> list[Mention]:
    mentions: list[Mention] = []
    pagination_token: str | None = None
    for _ in range(_MENTIONS_MAX_PAGES):
        params = dict(base_params)
        if since_id is not None:
            params["since_id"] = since_id
        if pagination_token is not None:
            params["pagination_token"] = pagination_token
        body = _json_request(
            "GET",
            url,
            headers={"Authorization": f"Bearer {bearer_token}", "User-Agent": _USER_AGENT},
            params=params,
            ok_statuses=(200,),
            client=client,
        )

        data = body.get("data")
        handle_by_id = _handles_from_includes(body.get("includes"))
        if isinstance(data, list):
            for tweet in data:
                mention = _tweet_to_mention(tweet, handle_by_id)
                if mention is not None:
                    mentions.append(mention)
        meta = body.get("meta")
        next_token = meta.get("next_token") if isinstance(meta, dict) else None
        if not isinstance(next_token, str) or not next_token:
            break
        pagination_token = next_token
    else:
        logger.warning(
            "Mentions backlog exceeded %d pages; oldest overflow will be lost "
            "once the cursor advances",
            _MENTIONS_MAX_PAGES,
        )

    mentions.sort(key=lambda m: int(m.tweet_id))
    return mentions


def fetch_mentions(
    *,
    user_id: str,
    bearer_token: str,
    since_id: str | None = None,
    client: httpx.Client | None = None,
) -> list[Mention]:
    """Every mention of the bot account newer than ``since_id``, oldest first.

    Paginates up to ``_MENTIONS_MAX_PAGES``. ``expansions=author_id`` avoids a
    billed user lookup. Oldest-first lets the caller advance its cursor safely
    after a mid-batch failure.
    """
    return _paginated_mentions(
        f"{API_BASE}/users/{user_id}/mentions",
        base_params={
            "max_results": str(_MENTIONS_PAGE_SIZE),
            "expansions": "author_id",
            "user.fields": "username",
            "tweet.fields": "in_reply_to_user_id,referenced_tweets,conversation_id,note_tweet",
        },
        bearer_token=bearer_token,
        since_id=since_id,
        client=client,
    )


def _since_id_within_recent_window(since_id: str, *, now_ms: int | None = None) -> bool:
    """Whether ``since_id`` fits inside X's 7-day recent search window."""
    if not since_id.isascii() or not since_id.isdigit():
        return False
    ts_ms = (int(since_id) >> 22) + _TWITTER_EPOCH_MS
    current_ms = int(time.time() * 1000) if now_ms is None else now_ms
    if ts_ms < _REAL_SNOWFLAKE_MIN_MS or ts_ms > current_ms + 3_600_000:
        return True
    return (current_ms - ts_ms) <= _RECENT_SEARCH_WINDOW_MS


def search_recent_mentions(
    *,
    query: str,
    bearer_token: str,
    since_id: str | None = None,
    client: httpx.Client | None = None,
) -> list[Mention]:
    """Recent posts matching ``query`` newer than ``since_id``, oldest first."""
    if len(query) > RECENT_SEARCH_QUERY_MAX_LEN:
        raise ValueError(
            f"recent search query length {len(query)} exceeds {RECENT_SEARCH_QUERY_MAX_LEN}"
        )
    effective_since = (
        since_id if since_id is not None and _since_id_within_recent_window(since_id) else None
    )
    return _paginated_mentions(
        f"{API_BASE}/tweets/search/recent",
        base_params={
            "query": query,
            "max_results": str(_MENTIONS_PAGE_SIZE),
            "expansions": "author_id",
            "user.fields": "username",
            "tweet.fields": "in_reply_to_user_id,referenced_tweets,conversation_id,note_tweet",
        },
        bearer_token=bearer_token,
        since_id=effective_since,
        client=client,
    )


def _parse_rules(data: object) -> list[StreamRule]:
    rules: list[StreamRule] = []
    if not isinstance(data, list):
        return rules
    for entry in data:
        if not isinstance(entry, dict):
            continue
        rule_id = entry.get("id")
        value = entry.get("value")
        tag = entry.get("tag")
        if isinstance(rule_id, str) and isinstance(value, str):
            rules.append(
                StreamRule(id=rule_id, value=value, tag=tag if isinstance(tag, str) else None)
            )
    return rules


def list_stream_rules(
    *,
    bearer_token: str,
    client: httpx.Client | None = None,
) -> list[StreamRule]:
    """Return every active rule configured on the X filtered stream."""
    body = _json_request(
        "GET",
        STREAM_RULES_URL,
        headers={"Authorization": f"Bearer {bearer_token}", "User-Agent": _USER_AGENT},
        ok_statuses=(200,),
        client=client,
    )
    return _parse_rules(body.get("data"))


def update_stream_rules(
    *,
    bearer_token: str,
    add: Sequence[tuple[str, str]] = (),
    delete_ids: Sequence[str] = (),
    dry_run: bool = False,
    client: httpx.Client | None = None,
) -> list[StreamRule]:
    """Delete and add rules on the X filtered stream; return any created rules.

    Deletes run before adds so replacing a batch never briefly exceeds the rule cap.
    """
    headers = {"Authorization": f"Bearer {bearer_token}", "User-Agent": _USER_AGENT}
    params = {"dry_run": "true"} if dry_run else None
    if delete_ids:
        body = _json_request(
            "POST",
            STREAM_RULES_URL,
            headers=headers,
            params=params,
            json_body={"delete": {"ids": list(delete_ids)}},
            ok_statuses=(200, 201),
            client=client,
        )
        if body.get("errors"):
            raise XApiError(f"stream rule delete errors: {body['errors']!r}")
    if not add:
        return []
    body = _json_request(
        "POST",
        STREAM_RULES_URL,
        headers=headers,
        params=params,
        json_body={"add": [{"value": value, "tag": tag} for value, tag in add]},
        ok_statuses=(200, 201),
        client=client,
    )
    if body.get("errors"):
        raise XApiError(f"stream rule add errors: {body['errors']!r}")
    return _parse_rules(body.get("data"))


def normalize_x_handle(raw: str) -> str | None:
    """Normalize an X handle or return ``None`` if it contains invalid characters."""
    handle = raw.strip().lstrip("@").lower()
    return handle if _VALID_HANDLE_RE.fullmatch(handle) else None


def build_linked_rules(
    bot_handle: str,
    handles: Iterable[str],
    *,
    max_len: int = STREAM_RULE_MAX_LEN,
) -> list[str]:
    """Pack linked handles into ``@<bot> -is:retweet (from:a OR from:b)`` queries <= ``max_len``."""
    bot_clean = normalize_x_handle(bot_handle)
    if bot_clean is None:
        return []
    unique = sorted(
        {
            cleaned
            for raw in handles
            if (cleaned := normalize_x_handle(raw)) is not None and cleaned != bot_clean
        }
    )
    if not unique:
        return []

    prefix = f"@{bot_clean} -is:retweet ("
    suffix = ")"
    rules: list[str] = []
    batch: list[str] = []
    batch_len = len(prefix) + len(suffix)

    for handle in unique:
        clause = f"from:{handle}"
        added_len = len(clause) if not batch else len(" OR ") + len(clause)
        if batch and batch_len + added_len > max_len:
            rules.append(f"{prefix}{' OR '.join(batch)}{suffix}")
            batch = [clause]
            batch_len = len(prefix) + len(suffix) + len(clause)
        elif len(prefix) + len(suffix) + len(clause) <= max_len:
            batch.append(clause)
            batch_len += added_len

    if batch:
        rules.append(f"{prefix}{' OR '.join(batch)}{suffix}")
    return rules


def parse_stream_event(payload: dict[str, object]) -> tuple[Mention | None, tuple[str, ...]]:
    """Parse one NDJSON filtered stream event into ``(mention, matching_rule_tags)``."""
    data = payload.get("data")
    handle_by_id = _handles_from_includes(payload.get("includes"))
    mention = _tweet_to_mention(data, handle_by_id)
    matching = payload.get("matching_rules")
    tags: list[str] = []
    if isinstance(matching, list):
        for rule in matching:
            if isinstance(rule, dict) and isinstance(rule.get("tag"), str):
                tags.append(rule["tag"])
    return mention, tuple(tags)


# OAuth 1.0a (HMAC-SHA1): the reply write's user context.


@dataclass(frozen=True)
class OAuth1Credentials:
    """The bot account's OAuth 1.0a user context: four static credentials.

    ``repr`` prints none of them, so logging the object leaks nothing.
    """

    consumer_key: str = field(repr=False)
    consumer_secret: str = field(repr=False)
    access_token: str = field(repr=False)
    access_token_secret: str = field(repr=False)


def _percent_encode(value: str) -> str:
    # RFC 5849 §3.6: percent-encode everything but the RFC 3986 unreserved set.
    return quote(value, safe="-._~")


def oauth1_signature(
    method: str,
    url: str,
    params: dict[str, str],
    *,
    consumer_secret: str,
    token_secret: str,
) -> str:
    """RFC 5849 HMAC-SHA1 signature over ``method``, ``url`` and ``params``.

    ``params`` is every oauth_* parameter plus query / form parameters. A JSON
    body is excluded by the spec, so the v2 reply write signs only oauth_*.
    """
    encoded = sorted((_percent_encode(k), _percent_encode(v)) for k, v in params.items())
    param_string = "&".join(f"{k}={v}" for k, v in encoded)
    base_string = "&".join((method.upper(), _percent_encode(url), _percent_encode(param_string)))
    signing_key = f"{_percent_encode(consumer_secret)}&{_percent_encode(token_secret)}"
    digest = hmac.new(
        signing_key.encode("ascii"), base_string.encode("ascii"), hashlib.sha1
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def _oauth1_header(method: str, url: str, credentials: OAuth1Credentials) -> str:
    oauth_params = {
        "oauth_consumer_key": credentials.consumer_key,
        "oauth_nonce": secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time())),
        "oauth_token": credentials.access_token,
        "oauth_version": "1.0",
    }
    oauth_params["oauth_signature"] = oauth1_signature(
        method,
        url,
        oauth_params,
        consumer_secret=credentials.consumer_secret,
        token_secret=credentials.access_token_secret,
    )
    header_params = ", ".join(
        f'{_percent_encode(k)}="{_percent_encode(v)}"' for k, v in sorted(oauth_params.items())
    )
    return f"OAuth {header_params}"


def post_reply(
    *,
    text: str,
    in_reply_to_tweet_id: str,
    credentials: OAuth1Credentials,
    client: httpx.Client | None = None,
) -> str:
    """Post ``text`` as a reply to ``in_reply_to_tweet_id``; return the new tweet's id.

    Callers reply to a post that tagged the bot so X bills it as a summoned
    reply (see module docstring).
    """
    url = f"{API_BASE}/tweets"
    # RFC 5849: a JSON body is not signed.
    body = _json_request(
        "POST",
        url,
        headers={
            "Authorization": _oauth1_header("POST", url, credentials),
            "User-Agent": _USER_AGENT,
        },
        json_body={"text": text, "reply": {"in_reply_to_tweet_id": in_reply_to_tweet_id}},
        ok_statuses=(200, 201),
        client=client,
    )
    data = body.get("data")
    tweet_id = data.get("id") if isinstance(data, dict) else None
    if not isinstance(tweet_id, str):
        raise XApiError("reply created but no tweet id in response")
    return tweet_id


def _webhook_raw_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    json_body: dict[str, object] | None = None,
    client: httpx.Client | None = None,
) -> tuple[int, str]:
    if client is None:
        with httpx.Client(timeout=_WEBHOOK_TIMEOUT_S) as own_client:
            resp = own_client.request(method, url, json=json_body, headers=headers)
    else:
        resp = client.request(method, url, json=json_body, headers=headers)
    return resp.status_code, resp.text


def webhook_bearer_request(
    method: str,
    path: str,
    *,
    bearer_token: str,
    json_body: dict[str, object] | None = None,
    client: httpx.Client | None = None,
) -> tuple[int, str]:
    """Run one app-only X webhook CRUD call and return ``(status_code, text)``."""
    return _webhook_raw_request(
        method,
        f"{API_BASE}{path}",
        headers={"Authorization": f"Bearer {bearer_token}"},
        json_body=json_body,
        client=client,
    )


def webhook_user_request(
    method: str,
    path: str,
    *,
    credentials: OAuth1Credentials,
    client: httpx.Client | None = None,
) -> tuple[int, str]:
    """Run one OAuth 1.0a user-context X webhook subscription call and return ``(status_code, text)``."""
    url = f"{API_BASE}{path}"
    return _webhook_raw_request(
        method,
        url,
        headers={"Authorization": _oauth1_header(method, url, credentials)},
        client=client,
    )
