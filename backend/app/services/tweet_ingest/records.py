"""Normalized acquire units: the tweet, the post it names as its source, a chase's answer."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from .urls import T_CO_HOST_RE, canonical_tweet_url, hostname

MediaKind = Literal["image", "video"]

# The one type an imported photo is stored under. Ingest re-encodes it
# (``storage.prepare_media``), so it must match
# ``evidence_processing.DERIVATIVE_CONTENT_TYPE`` (``test_ingest_media_types``).
PHOTO_CONTENT_TYPE = "image/jpeg"

# Videos are stored as fetched (every reader picks an mp4 variant, :func:`best_mp4_url`).
VIDEO_CONTENT_TYPE = "video/mp4"


def mp4_urls_by_bitrate(variants: Any, *, bitrate_key: str) -> tuple[str, ...]:
    """Every ``video/mp4`` variant URL sorted from highest to lowest bitrate.

    ``bitrate_key`` names the bitrate field: ``bit_rate`` in the X API,
    ``bitrate`` (serialised as a string) in an export.
    """

    def bitrate(variant: dict[str, Any]) -> int:
        try:
            return int(variant.get(bitrate_key) or 0)
        except (TypeError, ValueError):
            return 0

    candidates = [
        variant
        for variant in (variants if isinstance(variants, list) else [])
        if isinstance(variant, dict)
        and variant.get("content_type") == "video/mp4"
        and isinstance(variant.get("url"), str)
        and variant["url"]
    ]
    candidates.sort(key=bitrate, reverse=True)
    seen: set[str] = set()
    ordered: list[str] = []
    for variant in candidates:
        url = str(variant["url"])
        if url not in seen:
            seen.add(url)
            ordered.append(url)
    return tuple(ordered)


def best_mp4_url(variants: Any, *, bitrate_key: str) -> str | None:
    """The highest-bitrate mp4 among a video's ``variants``, or ``None``."""
    urls = mp4_urls_by_bitrate(variants, bitrate_key=bitrate_key)
    return urls[0] if urls else None


@dataclass(frozen=True)
class ParsedMedia:
    """One image or video a post carries.

    ``remote_url`` is a CDN URL on live paths, an archive-relative
    ``tweets_media/`` path on the export path.
    """

    kind: MediaKind
    remote_url: str
    # Informational only: the primary-vs-proof split is by ``kind`` (videos are
    # source footage, images annotated screenshots). Do not assume one origin
    # maps to one bucket.
    origin: Literal["op", "quote"] = "op"
    # Lower-bitrate trusted variants tried in order when ``remote_url`` exceeds the size cap.
    fallback_urls: tuple[str, ...] = ()

    @property
    def candidate_urls(self) -> tuple[str, ...]:
        return (self.remote_url, *self.fallback_urls)

    @property
    def content_type(self) -> str:
        """The stored type, derived from ``kind`` alone (never from a payload)."""
        return PHOTO_CONTENT_TYPE if self.kind == "image" else VIDEO_CONTENT_TYPE


@dataclass(frozen=True)
class SourceLink:
    """A URL the post links (``entities.urls``).

    ``shortlink`` is the ``t.co`` token as it appears in the raw text, ``None``
    when the adapter had none; it expands back to ``url`` in the stored proof.
    """

    url: str
    shortlink: str | None = None


def extract_source_links(post: dict[str, Any]) -> list[SourceLink]:
    """Every URL the post links (``entities.urls``), in order and de-duplicated.

    The one reader for an X API post and an export entry. Host-blind (the
    resolution decides what can be a source). Reads ``expanded_url``, never a
    bare ``t.co``, and skips the wrapper of the post's own media (``media_key``).
    """
    entities = post.get("entities")
    urls = entities.get("urls") if isinstance(entities, dict) else None
    if not isinstance(urls, list):
        return []
    out: list[SourceLink] = []
    seen: set[str] = set()
    for entry in urls:
        if not isinstance(entry, dict) or "media_key" in entry:
            continue
        expanded = entry.get("expanded_url")
        if not isinstance(expanded, str) or not expanded or expanded in seen:
            continue
        if T_CO_HOST_RE.match(hostname(expanded)):
            continue
        seen.add(expanded)
        wrapper = entry.get("url")
        out.append(
            SourceLink(
                url=expanded, shortlink=wrapper if isinstance(wrapper, str) and wrapper else None
            )
        )
    return out


def expand_shortlinks(text: str, links: Iterable[SourceLink]) -> str:
    """Replace each entity's ``t.co`` token in ``text`` with its URL.

    Tokens with no entity (X's attached-media wrapper) stay for
    ``clean_proof_text`` to strip.
    """
    for link in links:
        if link.shortlink:
            text = text.replace(link.shortlink, link.url)
    return text


@dataclass(frozen=True)
class SourcePost:
    """A post a thread names as its source: a quoted X post, or the post one chase resolved.

    ``url`` is the canonical permalink for an X post (:meth:`x_status`) and the
    target as written for any other host, so the resolution matches it back to
    the declared link. ``status_id`` and ``author`` are set only for X.
    """

    url: str
    posted_at: str | None = None  # ISO 8601 UTC, None when the post serves none
    media: list[ParsedMedia] = field(default_factory=list)
    status_id: str | None = None
    author: str | None = None
    author_did: str | None = None
    text: str = ""
    # The post an X post quotes, read for its text by ``chase.named_post_texts``.
    quoted_status_id: str | None = None
    # Read only by the request branch's coordinate scan (raw text holds opaque
    # ``t.co`` wrappers). Never a source candidate (:func:`resolve.thread_candidates`).
    external_sources: list[SourceLink] = field(default_factory=list)
    # The post an X post names as its own source, read by ``chase.chase_thread``'s second hop.
    upstream: SourcePost | None = None

    @classmethod
    def x_status(cls, status_id: str, author: str, **fields: Any) -> SourcePost:
        return cls(
            url=canonical_tweet_url(status_id, author),
            status_id=status_id,
            author=author,
            **fields,
        )


@dataclass(frozen=True)
class TweetRecord:
    tweet_id: str
    # Lowercase, no leading ``@``. The detection is owned by this handle's user.
    handle: str
    text: str
    created_at: str  # ISO 8601 UTC
    media: list[ParsedMedia] = field(default_factory=list)
    # Reply edge: any parent in an archive (``stitch`` unions on it), the same
    # author's parent only in a live read (``x_post.XPost.own_parent_id``).
    in_reply_to_status_id: str | None = None
    # Joined in the export (archive), else filled by ``chase.chase_thread``.
    quoted: SourcePost | None = None
    # The quoted post's id, when declared. Differs from ``quoted`` only where
    # resolving it takes a fetch (``chase.chase_thread`` reads it).
    quoted_status_id: str | None = None
    # Filled by ``chase.chase_thread`` for chased footage links (sole or secondary).
    linked: list[SourcePost] = field(default_factory=list)
    external_sources: list[SourceLink] = field(default_factory=list)
    # Why the chase found no footage, stamped by ``chase.chase_thread``: carries a swallowed
    # failure to the pure resolution, which tells "not readable now" from "no footage".
    chase_outcome: ChaseOutcome | None = None
    # Non-X post provenance (Bluesky): explicit web permalink, immutable AT URI, and author DID.
    permalink: str | None = None
    post_uri: str | None = None
    author_did: str | None = None


ChaseOutcome = Literal["chased", "not_accessible", "transient_failure", "no_target"]


@dataclass(frozen=True)
class ChaseResult:
    """The footage a chaser found, or why it found none.

    ``post`` is set exactly when ``outcome`` is ``"chased"``.
    """

    outcome: ChaseOutcome
    post: SourcePost | None = None
