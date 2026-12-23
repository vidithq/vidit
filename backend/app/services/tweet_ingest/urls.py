"""The URL vocabulary of ingestion: what a link names, which hosts are trusted. No I/O."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

from app.core.constants import ImageryKind
from app.core.urls import host_matches
from app.services.imagery import PROVIDERS

from .errors import InvalidTweetUrl

# ── Hosts ─────────────────────────────────────────────────────────────────

TWITTER_URL_HOST_RE = re.compile(r"^(?:www\.)?(?:x|twitter)\.com$", re.IGNORECASE)
TWITTER_STATUS_PATH_RE = re.compile(
    r"^/(?:\w+/status|i/web/status)/[0-9]{1,25}(?:/.*)?$", re.IGNORECASE
)
BLUESKY_HOST_RE = re.compile(r"^(?:www\.)?bsky\.app$", re.IGNORECASE)
BLUESKY_ACTOR_RE = re.compile(
    r"^(?:did:[a-z]+:[A-Za-z0-9._:%-]+|"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+)$",
    re.IGNORECASE,
)
BLUESKY_POST_PATH_RE = re.compile(r"^/profile/([^/]+)/post/([A-Za-z0-9._~-]{1,64})/?$")
T_CO_HOST_RE = re.compile(r"^t\.co$", re.IGNORECASE)
TELEGRAM_HOST_RE = re.compile(r"^(?:www\.)?t\.me$", re.IGNORECASE)
TIKTOK_HOST_RE = re.compile(r"^(?:www\.|m\.)?tiktok\.com$", re.IGNORECASE)
TIKTOK_SHORT_HOST_RE = re.compile(r"^v[mt]\.tiktok\.com$", re.IGNORECASE)
FACEBOOK_HOST_RE = re.compile(r"^(?:www\.|m\.|mbasic\.|web\.)?facebook\.com$", re.IGNORECASE)
FACEBOOK_SHORT_HOST_RE = re.compile(r"^(?:www\.)?fb\.watch$", re.IGNORECASE)

# A public t.me post path: ``/<channel>/<id>``. Excludes the private
# ``/c/<n>/<m>`` and ``/joinchat/...`` forms, which have no public embed.
TELEGRAM_POST_PATH_RE = re.compile(r"^/([A-Za-z0-9_]{1,64})/(\d{1,19})$")

# A TikTok post path: ``/@<user>/video/<id>`` or ``/@<user>/photo/<id>``.
TIKTOK_POST_PATH_RE = re.compile(r"^/@([A-Za-z0-9_.]{1,64})/(video|photo)/(\d{1,25})/?$")
# A TikTok short link: ``vm.tiktok.com/<code>``, ``vt.tiktok.com/<code>`` or
# ``www.tiktok.com/t/<code>``.
TIKTOK_SHORT_PATH_RE = re.compile(r"^/([A-Za-z0-9]{1,32})/?$")
TIKTOK_T_PATH_RE = re.compile(r"^/t/([A-Za-z0-9]{1,32})/?$")

# A public Facebook post, reel, video or photo path. Query-based endpoints
# (``/watch?v=...``, ``/photo?fbid=...``, ``/permalink.php?story_fbid=...&id=...``)
# are matched separately in :func:`facebook_post_url`.
FACEBOOK_POST_PATH_RE = re.compile(
    r"^/(?:reel/\d{1,25}"
    r"|([A-Za-z0-9._-]{1,100})/(?:videos/(?:[^/\s]{1,256}/)?\d{1,25}"
    r"|posts/(?:pfbid[A-Za-z0-9]{10,128}|\d{1,25}|[^/\s]{1,256}/\d{1,25})"
    r"|photos/[^/\s]{1,128}/\d{1,25})"
    r"|groups/[A-Za-z0-9._-]{1,100}/(?:posts|permalink)/(?:pfbid[A-Za-z0-9]{10,128}|\d{1,25}))/?$"
)
FACEBOOK_SHARE_PATH_RE = re.compile(r"^/share/(?:[vrp]/)?([A-Za-z0-9_-]{1,32})/?$")
FACEBOOK_SHORT_PATH_RE = re.compile(r"^/([A-Za-z0-9_-]{1,32})/?$")
FACEBOOK_NUMERIC_ID_RE = re.compile(r"^\d{1,25}$")
FACEBOOK_STORY_FBID_RE = re.compile(r"^(?:pfbid[A-Za-z0-9]{10,128}|\d{1,25})$")
FACEBOOK_RESERVED_OWNERS = frozenset(
    {
        "dialog",
        "events",
        "gaming",
        "groups",
        "hashtag",
        "help",
        "login",
        "marketplace",
        "permalink.php",
        "photo",
        "photo.php",
        "plugins",
        "policies",
        "privacy",
        "recover",
        "reel",
        "search",
        "settings",
        "share",
        "sharer",
        "stories",
        "watch",
    }
)


def hostname(url: str) -> str:
    """``url``'s lowercased host, ``""`` when it has none or does not parse."""
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def x_status_id(url: str) -> str | None:
    """The X status id ``url`` names, or ``None``.

    Host-gated: a non-X URL carrying ``x.com/<handle>/status/<id>`` in its path
    (an archive.org capture) must never be chased as a status.
    """
    status = _parse_x_status(url)
    return status[1] if status is not None else None


# X's snowflake epoch, 2010-11-04T01:42:54.657Z: an id holds its post's millisecond above bit 22.
X_SNOWFLAKE_EPOCH_MS = 1288834974657
# Ids from before snowflakes are sequential, all below 3e10, and decode into the epoch's first
# seconds. An instant inside the epoch's first day is therefore not a post time.
_MIN_SNOWFLAKE_OFFSET_MS = 86_400_000


def x_status_posted_at(url: str, *, now: datetime | None = None) -> datetime | None:
    """When the X status ``url`` names was posted, read off its id, or ``None``.

    Exact and fetch-free, cut to the second (the precision X serves a post's date at). ``None``
    for a non-status URL, a pre-snowflake id, and an instant after ``now``, which no real post
    carries.
    """
    status_id = x_status_id(url)
    if status_id is None:
        return None
    offset_ms = int(status_id) >> 22
    if offset_ms < _MIN_SNOWFLAKE_OFFSET_MS:
        return None
    posted_at = datetime.fromtimestamp((X_SNOWFLAKE_EPOCH_MS + offset_ms) // 1000, UTC)
    if posted_at > (now or datetime.now(UTC)):
        return None
    return posted_at


@dataclass(frozen=True)
class ContextHost:
    """What a link on a context host becomes: a ``context`` source with this capture device and
    title."""

    capture_device: ImageryKind | None = None
    # The provider's name for an imagery tool, ``""`` otherwise.
    title: str = ""


# Hosts that never carry the filmed act, each with the path prefix it covers (``""`` for the
# whole host). A host matches itself and its subdomains (:func:`host_matches`). Closed on
# purpose: a news site can host the only copy of the footage, so no open-ended rule demotes a
# link to context. Every imagery provider (``services/imagery.PROVIDERS``) comes first, with its
# first capture device and titled with its name; ``docs/ingestion.md`` lists the rest.
CONTEXT_HOSTS: tuple[tuple[str, str, ContextHost], ...] = (
    *(
        (base, prefix, ContextHost(provider.kinds[0], provider.name))
        for provider in PROVIDERS
        for base, prefix in provider.hosts
    ),
    ("mapcarta.com", "", ContextHost()),
    ("geoview.info", "", ContextHost()),
    ("oct7map.com", "", ContextHost()),
    ("3rbmap.com", "", ContextHost()),
    ("wikipedia.org", "", ContextHost()),
    ("gofundme.com", "", ContextHost()),
)


def context_host(url: str) -> ContextHost | None:
    """The :data:`CONTEXT_HOSTS` entry ``url`` falls under, or ``None``."""
    host = hostname(url)
    if not host:
        return None
    try:
        path = urlparse(url).path.lower()
    except ValueError:
        return None
    for base, prefix, entry in CONTEXT_HOSTS:
        if host_matches(host, base) and path.startswith(prefix):
            return entry
    return None


def _plain_web_url(url: str) -> tuple[str, str] | None:
    """``url``'s lowercased host and path, ``None`` unless it is ``http(s)`` with no
    credentials and no port."""
    try:
        parsed = urlparse(url)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password or port:
        return None
    return (parsed.hostname or "").lower(), parsed.path


def telegram_post_url(url: str) -> str | None:
    """The canonical ``https://t.me/<channel>/<id>`` post URL, or ``None``.

    The SSRF gate of the Telegram chase: only a public post passes. Private
    ``t.me/c/...`` links, invites, channel-only links, credentials, ports and
    non-Telegram hosts yield ``None`` and are never fetched.
    """
    parts = _plain_web_url(url)
    if parts is None or TELEGRAM_HOST_RE.match(parts[0]) is None:
        return None
    match = TELEGRAM_POST_PATH_RE.match(parts[1])
    if match is None:
        return None
    channel, post_id = match.group(1), match.group(2)
    return f"https://t.me/{channel}/{post_id}"


def tiktok_post_url(url: str) -> str | None:
    """The canonical ``https://www.tiktok.com/@<user>/(video|photo)/<id>`` URL, or ``None``."""
    parts = _plain_web_url(url.strip())
    if parts is None or TIKTOK_HOST_RE.match(parts[0]) is None:
        return None
    match = TIKTOK_POST_PATH_RE.match(parts[1])
    if match is None:
        return None
    user, kind, post_id = match.group(1), match.group(2), match.group(3)
    return f"https://www.tiktok.com/@{user}/{kind}/{post_id}"


def tiktok_post_id(url: str) -> str | None:
    """The id of the TikTok video or photo post ``url`` names, or ``None``."""
    parts = _plain_web_url(url.strip())
    if parts is None or TIKTOK_HOST_RE.match(parts[0]) is None:
        return None
    match = TIKTOK_POST_PATH_RE.match(parts[1])
    return match.group(3) if match is not None else None


def tiktok_short_url(url: str) -> str | None:
    """The canonical ``https`` form of a TikTok short link, or ``None``."""
    parts = _plain_web_url(url.strip())
    if parts is None:
        return None
    host, path = parts
    if TIKTOK_SHORT_HOST_RE.match(host) is not None:
        match = TIKTOK_SHORT_PATH_RE.match(path)
        return f"https://{host}/{match.group(1)}/" if match is not None else None
    if TIKTOK_HOST_RE.match(host) is not None:
        match = TIKTOK_T_PATH_RE.match(path)
        return f"https://www.tiktok.com/t/{match.group(1)}/" if match is not None else None
    return None


def _first_query(query: str, key: str) -> str | None:
    values = parse_qs(query).get(key)
    return values[0] if values else None


def facebook_post_url(url: str) -> str | None:
    """The canonical ``https://www.facebook.com/...`` post, reel, video or photo URL, or ``None``.

    The SSRF gate of the Facebook chase: only public content paths and query endpoints pass.
    Profiles, login pages, credentials, ports and non-Facebook hosts yield ``None``.
    """
    try:
        parsed = urlparse(url.strip())
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password or port:
        return None
    host = (parsed.hostname or "").lower()
    if FACEBOOK_HOST_RE.match(host) is None:
        return None
    path = parsed.path
    if ".." in path:
        return None
    bare = path.rstrip("/")
    if bare == "/watch":
        video_id = _first_query(parsed.query, "v")
        if video_id and FACEBOOK_NUMERIC_ID_RE.match(video_id):
            return f"https://www.facebook.com/watch/?v={video_id}"
        return None
    if bare in ("/photo", "/photo.php"):
        fbid = _first_query(parsed.query, "fbid")
        if fbid and FACEBOOK_NUMERIC_ID_RE.match(fbid):
            return f"https://www.facebook.com/photo?fbid={fbid}"
        return None
    if bare == "/permalink.php":
        story_fbid = _first_query(parsed.query, "story_fbid")
        owner_id = _first_query(parsed.query, "id")
        if (
            story_fbid
            and FACEBOOK_STORY_FBID_RE.match(story_fbid)
            and owner_id
            and FACEBOOK_NUMERIC_ID_RE.match(owner_id)
        ):
            return f"https://www.facebook.com/permalink.php?story_fbid={story_fbid}&id={owner_id}"
        return None
    match = FACEBOOK_POST_PATH_RE.match(path)
    if match is None:
        return None
    owner = match.group(1)
    if owner is not None and owner.lower() in FACEBOOK_RESERVED_OWNERS:
        return None
    return f"https://www.facebook.com{bare}"


def facebook_short_url(url: str) -> str | None:
    """The canonical ``https`` form of a Facebook share or ``fb.watch`` short link, or ``None``."""
    parts = _plain_web_url(url.strip())
    if parts is None:
        return None
    host, path = parts
    if FACEBOOK_SHORT_HOST_RE.match(host) is not None:
        match = FACEBOOK_SHORT_PATH_RE.match(path)
        return f"https://fb.watch/{match.group(1)}/" if match is not None else None
    if FACEBOOK_HOST_RE.match(host) is not None and FACEBOOK_SHARE_PATH_RE.match(path) is not None:
        return f"https://www.facebook.com{path.rstrip('/')}"
    return None


def parse_bluesky_post_url(raw: str) -> tuple[str, str] | None:
    """``(actor, rkey)`` when ``raw`` names a valid Bluesky post URL, else ``None``.

    Accepts ``bsky.app/profile/<handle-or-did>/post/<rkey>`` over ``http(s)`` with no
    credentials or port. Handles are lowercased; DIDs keep their exact spelling.
    """
    parts = _plain_web_url(raw.strip())
    if parts is None or BLUESKY_HOST_RE.match(parts[0]) is None:
        return None
    match = BLUESKY_POST_PATH_RE.match(parts[1])
    if match is None:
        return None
    actor, rkey = match.group(1), match.group(2)
    if len(actor) > 255 or BLUESKY_ACTOR_RE.fullmatch(actor) is None:
        return None
    normalized_actor = actor if actor.startswith("did:") else actor.lower()
    return normalized_actor, rkey


def is_bluesky_post_url(raw: str) -> bool:
    """Whether ``raw`` names a Bluesky post URL."""
    return parse_bluesky_post_url(raw) is not None


def canonical_bluesky_post_url(actor: str, rkey: str) -> str:
    """The canonical web permalink for a Bluesky post."""
    return f"https://bsky.app/profile/{actor}/post/{rkey}"


def parse_at_uri(uri: str) -> tuple[str, str, str] | None:
    """``(repo_did, collection, rkey)`` for an ``at://`` post URI, else ``None``."""
    if not uri.startswith("at://"):
        return None
    parts = uri.removeprefix("at://").split("/")
    if len(parts) != 3 or not all(parts):
        return None
    repo, collection, rkey = parts
    if not repo.startswith("did:"):
        return None
    return repo, collection, rkey


def is_importable_link(url: str) -> bool:
    """Whether a chaser of ``chase.chase_post`` reads ``url``."""
    return (
        x_status_id(url) is not None
        or parse_bluesky_post_url(url) is not None
        or telegram_post_url(url) is not None
        or tiktok_post_id(url) is not None
        or tiktok_short_url(url) is not None
        or facebook_post_url(url) is not None
        or facebook_short_url(url) is not None
    )


def assist_post_url(url: str) -> str | None:
    """The canonical URL of the X, Telegram, TikTok or Facebook post ``url`` names, or ``None``.

    Assist runs take their footage from these posts only.
    """
    status = _parse_x_status(url)
    if status is not None:
        handle, tweet_id = status
        return canonical_tweet_url(tweet_id, handle if handle is not None else NO_HANDLE)
    return (
        telegram_post_url(url)
        or tiktok_post_url(url)
        or tiktok_short_url(url)
        or facebook_post_url(url)
        or facebook_short_url(url)
    )


# ── Reading a post URL ────────────────────────────────────────────────────


_TWEET_ID_PATTERN = re.compile(r"^[0-9]{1,25}$")

# The handle of a URL that names none (``/i/web/status/<id>``).
NO_HANDLE = "i"


@dataclass(frozen=True)
class NormalisedTweetUrl:
    tweet_id: str
    handle: str


def _status_path(path: str) -> tuple[str | None, str] | None:
    """``(handle, id)`` a status path names, the handle ``None`` for ``/i/web/status/<id>``."""
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 3 and parts[1].lower() == "status":
        return parts[0], parts[2]
    if len(parts) >= 4 and [p.lower() for p in parts[:3]] == ["i", "web", "status"]:
        return None, parts[3]
    return None


def _parse_x_status(raw: str) -> tuple[str | None, str] | None:
    """``(handle, tweet_id)`` when ``raw`` names a valid X/Twitter status URL, else ``None``."""
    try:
        parsed = urlparse(raw.strip())
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https"):
        return None
    if TWITTER_URL_HOST_RE.fullmatch((parsed.hostname or "").lower()) is None:
        return None
    status = _status_path(parsed.path)
    if status is None or not _TWEET_ID_PATTERN.match(status[1]):
        return None
    return status


def x_status_handle(url: str) -> str | None:
    """The handle of an X status link, ``None`` for a non-status or ``i/web/status`` URL."""
    status = _parse_x_status(url)
    return status[0] if status is not None else None


def normalise_tweet_url(raw: str) -> NormalisedTweetUrl:
    """Validate a tweet URL and return the post it names.

    Accepts ``x.com`` / ``twitter.com`` (with or without ``www.``), drops query
    and fragment. Anything else raises ``InvalidTweetUrl``. The handle's
    existence is not checked (a post X does not serve becomes ``TweetNotAccessible``).
    """
    status = _parse_x_status(raw)
    if status is None:
        raise InvalidTweetUrl("Not an X or Bluesky post URL")
    handle, tweet_id = status
    return NormalisedTweetUrl(tweet_id=tweet_id, handle=handle if handle is not None else NO_HANDLE)


# ── Writing a post URL ────────────────────────────────────────────────────


def canonical_tweet_url(tweet_id: str, handle: str) -> str:
    """The canonical permalink, the one build of a post URL.

    :data:`NO_HANDLE` keeps the ``/i/web/status/`` form, since
    ``x.com/i/status/<id>`` 404s.
    """
    if handle == NO_HANDLE:
        return f"https://x.com/i/web/status/{tweet_id}"
    return f"https://x.com/{handle}/status/{tweet_id}"


# ── Media hosts ───────────────────────────────────────────────────────────


# Allowlist of hosts the backend will fetch media from.
TWITTER_MEDIA_HOSTS = frozenset({"pbs.twimg.com", "video.twimg.com"})

# Bluesky image CDN and Bluesky-operated PDS blob endpoints.
BLUESKY_MEDIA_HOSTS = frozenset({"cdn.bsky.app"})
BLUESKY_PDS_BASE_HOSTS = frozenset({"bsky.network", "bsky.social"})

# Telegram's CDN (apex plus ``cdnN`` shards) and ``telesco.pe``, matched by
# dot-boundary suffix (:func:`host_matches`) so ``evil-cdn-telegram.org`` fails.
TELEGRAM_MEDIA_BASE_HOSTS = frozenset({"cdn-telegram.org", "telesco.pe"})

# TikTok's global, EU and US CDNs, matched by dot-boundary suffix like Telegram's, plus the
# webapp-prime video shards served under ``v<N>-*.tiktok.com``.
TIKTOK_MEDIA_BASE_HOSTS = frozenset({"tiktokcdn.com", "tiktokcdn-eu.com", "tiktokcdn-us.com"})
_TIKTOK_VIDEO_HOST_RE = re.compile(r"^v\d+[a-z0-9-]*\.tiktok\.com$")

# Facebook's image and video CDN (``scontent-*.fbcdn.net``, ``video-*.fbcdn.net``).
FACEBOOK_MEDIA_BASE_HOSTS = frozenset({"fbcdn.net"})


def is_tiktok_media_url(url: str) -> bool:
    """Whether ``url`` points to a trusted TikTok image or video CDN over ``https``."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    return _TIKTOK_VIDEO_HOST_RE.match(host) is not None or any(
        host_matches(host, base) for base in TIKTOK_MEDIA_BASE_HOSTS
    )


def is_trusted_media_url(url: str) -> bool:
    """The allowlist gate every remote media fetch passes first (SSRF guard).

    Admits the X CDN (exact hosts), Bluesky CDN and Bluesky PDS blob reads, and
    the Telegram, TikTok and Facebook CDNs, ``https`` only.
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").lower()
    if host in TWITTER_MEDIA_HOSTS or host in BLUESKY_MEDIA_HOSTS:
        return True
    if parsed.path == "/xrpc/com.atproto.sync.getBlob" and any(
        host_matches(host, base) for base in BLUESKY_PDS_BASE_HOSTS
    ):
        return True
    if is_tiktok_media_url(url):
        return True
    return any(
        host_matches(host, base) for base in TELEGRAM_MEDIA_BASE_HOSTS | FACEBOOK_MEDIA_BASE_HOSTS
    )
