"""The live acquisition: a post and the same author's posts above it, read through the X API."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from .bluesky import fetch_bluesky_thread, post_view_to_record
from .chase import chase_thread
from .errors import InvalidTweetUrl, TweetFetchFailed, TweetNotAccessible
from .extract import is_mentions_only, scan_coords
from .records import TweetRecord, expand_shortlinks
from .resolve import COORDS_MISSING, THREAD_TRUNCATED, Resolution, resolve_threads
from .urls import normalise_tweet_url, parse_bluesky_post_url
from .x_post import fetch_post


def record_by_id(tweet_id: str, *, handle: str, client: httpx.Client | None = None) -> TweetRecord:
    """The post ``tweet_id`` read through the X API; raises what ``fetch_post`` raises.

    ``handle`` is a fallback: the response's screen name wins (authoritative, and the only
    source for a ``/i/web/status/<id>`` URL). A quote stays an id for the chase to resolve.
    """
    post = fetch_post(tweet_id, client=client)
    return TweetRecord(
        tweet_id=tweet_id,
        handle=post.author or handle,
        text=post.text,
        created_at=post.created_at,
        media=post.parsed_media("op"),
        in_reply_to_status_id=post.own_parent_id,
        quoted_status_id=post.quoted_id,
        external_sources=list(post.links),
    )


@dataclass(frozen=True)
class AcquiredThread:
    """What one acquisition yields: the thread, parents first (the head carries the
    provenance), and whether the search for the coordinate stopped before the thread ended."""

    records: list[TweetRecord]
    truncated: bool = False

    def resolve(self) -> Resolution:
        """``resolve_threads`` over :attr:`records`; a truncated read refuses ``THREAD_TRUNCATED``
        instead of ``COORDS_MISSING``."""
        resolution = resolve_threads([self.records])
        if self.truncated and resolution.reason == COORDS_MISSING:
            return Resolution(refusals={THREAD_TRUNCATED: 1})
        return resolution


def _self_reply_parent(
    post: TweetRecord, *, client: httpx.Client | None = None
) -> TweetRecord | None:
    """The parent ``post`` replies to, when it has the same author; a gone or restricted
    parent reads as none. The guard runs on the fetched handle, which is authoritative."""
    if post.in_reply_to_status_id is None:
        return None
    try:
        parent = record_by_id(post.in_reply_to_status_id, handle=post.handle, client=client)
    except TweetNotAccessible:
        return None
    if parent.handle.lower() != post.handle.lower():
        return None
    return parent


# Parent fetches a bare tag may spend: the source reply, the coordinate post, and the footage
# post above it. It bounds the billed reads one tag can spend.
_BARE_TAG_MAX_CLIMB = 3


def _is_bare_tag(post: TweetRecord) -> bool:
    """Whether ``post`` is only mentions, no media and no quote.

    Residue keeps a post contentful on purpose: a dot-mention (``.@viditbot``) takes one hop.
    Misreading a pointer costs a refusal the analyst fixes by tagging again; the reverse
    spends fetches on posts they did not point at.
    """
    return not post.media and post.quoted_status_id is None and is_mentions_only(post.text)


def _carries_coordinate(record: TweetRecord) -> bool:
    """Whether ``record`` carries a coordinate in its expanded text (a Maps link is an opaque
    ``t.co`` in the raw one). An out-of-bounds one counts, so a typo reads ``coords_invalid``."""
    scan = scan_coords(expand_shortlinks(record.text, record.external_sources))
    return bool(scan.coords) or scan.out_of_bounds


def _climb_to_coords(
    post: TweetRecord, *, client: httpx.Client | None = None
) -> tuple[list[TweetRecord], bool]:
    """The same-author posts above a bare tag, earliest first, and whether the climb was cut
    before it met a coordinate. ``docs/ingestion.md`` states where the climb stops."""
    climbed: list[TweetRecord] = []
    current = post
    remaining = _BARE_TAG_MAX_CLIMB
    anchored = False
    truncated = False
    while not anchored:
        if remaining == 0:
            truncated = current.in_reply_to_status_id is not None
            break
        remaining -= 1
        try:
            parent = _self_reply_parent(current, client=client)
        except TweetFetchFailed:
            truncated = True
            break
        if parent is None:
            break
        climbed.append(parent)
        current = parent
        anchored = _carries_coordinate(parent)
    if anchored and not current.media and remaining > 0:
        try:
            above = _self_reply_parent(current, client=client)
        except TweetFetchFailed:
            # The coordinate is read; a lost footage post only leaves the slot empty.
            above = None
        if above is not None and above.media and not _carries_coordinate(above):
            climbed.append(above)
    climbed.reverse()
    return climbed, truncated


def acquire_from_post(
    post: TweetRecord, *, client: httpx.Client | None = None, chase: bool = True
) -> AcquiredThread:
    """The acquisition over a post already read: same-author posts above it, then the chase.

    Split from :func:`acquire_thread` so the paste settles whose post it is before anything
    more is fetched. Pass ``chase=False`` when only coordinate presence is needed (for
    example an unlinked bot author), skipping billed source chases.
    """
    truncated = False
    if _is_bare_tag(post):
        above, truncated = _climb_to_coords(post, client=client)
    else:
        try:
            parent = _self_reply_parent(post, client=client)
        except TweetFetchFailed:
            parent, truncated = None, True
        above = [parent] if parent is not None else []
    thread = [*above, post]
    records = chase_thread(thread, client=client) if chase else thread
    return AcquiredThread(records=records, truncated=truncated)


def acquire_thread(
    tweet_id: str,
    *,
    handle: str,
    client: httpx.Client | None = None,
    chase: bool = True,
) -> AcquiredThread:
    """The post ``tweet_id`` plus the same author's posts above it, chased.

    The post itself raises what ``fetch_post`` raises; the rest is fail-soft.
    """
    return acquire_from_post(
        record_by_id(tweet_id, handle=handle, client=client),
        client=client,
        chase=chase,
    )


def read_pasted_post(url: str, *, client: httpx.Client | None = None) -> TweetRecord:
    """The post a pasted URL names, read alone (raises ``InvalidTweetUrl``)."""
    normalised = normalise_tweet_url(url)
    return record_by_id(normalised.tweet_id, handle=normalised.handle, client=client)


def _same_bluesky_author(a: TweetRecord, b: TweetRecord) -> bool:
    if a.author_did is not None and b.author_did is not None:
        return a.author_did == b.author_did
    return a.handle.lower() == b.handle.lower()


def _bluesky_parent_chain(
    thread: dict[str, Any], *, post: TweetRecord, client: httpx.Client | None = None
) -> list[TweetRecord]:
    """Same-author parent records directly above ``post`` in a ``getPostThread`` response,
    immediate parent first. Stops cleanly at missing, blocked, or other-author parents."""
    parents: list[TweetRecord] = []
    node = thread.get("parent")
    while isinstance(node, dict) and isinstance(node.get("post"), dict):
        parent_record = post_view_to_record(node["post"], client=client)
        if not _same_bluesky_author(parent_record, post):
            break
        parents.append(parent_record)
        node = node.get("parent")
    return parents


def _acquire_bluesky_with_parents(
    post: TweetRecord,
    parents: list[TweetRecord],
    *,
    client: httpx.Client | None = None,
) -> AcquiredThread:
    """Apply the shared one-hop / bare-tag climb rules over pre-fetched Bluesky parents."""
    truncated = False
    above: list[TweetRecord] = []
    if _is_bare_tag(post):
        climbed: list[TweetRecord] = []
        current = post
        anchored = False
        remaining = _BARE_TAG_MAX_CLIMB
        for parent in parents:
            if remaining == 0:
                break
            remaining -= 1
            climbed.append(parent)
            current = parent
            if _carries_coordinate(parent):
                anchored = True
                break
        if anchored and not current.media and remaining > 0 and len(parents) > len(climbed):
            above_coord = parents[len(climbed)]
            if above_coord.media and not _carries_coordinate(above_coord):
                climbed.append(above_coord)
        if not anchored and remaining == 0 and current.in_reply_to_status_id is not None:
            truncated = True
        climbed.reverse()
        above = climbed
    elif parents:
        above = [parents[0]]
    records = chase_thread([*above, post], client=client)
    return AcquiredThread(records=records, truncated=truncated)


def read_pasted_bluesky_post(url: str, *, client: httpx.Client | None = None) -> TweetRecord:
    """The Bluesky post a pasted URL names, read alone without parents."""
    parsed = parse_bluesky_post_url(url)
    if parsed is None:
        raise InvalidTweetUrl("Not a Bluesky post URL")
    actor, rkey = parsed
    thread = fetch_bluesky_thread(actor, rkey, depth=0, parent_height=0, client=client)
    return post_view_to_record(thread["post"], client=client)


def acquire_bluesky_thread(
    actor: str, rkey: str, *, client: httpx.Client | None = None
) -> AcquiredThread:
    """The Bluesky post ``actor``/``rkey`` plus the same author's posts above it, chased."""
    thread = fetch_bluesky_thread(actor, rkey, depth=0, parent_height=4, client=client)
    post = post_view_to_record(thread["post"], client=client)
    parents = _bluesky_parent_chain(thread, post=post, client=client)
    return _acquire_bluesky_with_parents(post, parents, client=client)


def acquire_from_bluesky_post(
    post: TweetRecord, *, client: httpx.Client | None = None
) -> AcquiredThread:
    """Acquire same-author parents (if ``post`` is a reply) and chase sources for ``post``."""
    parents: list[TweetRecord] = []
    truncated = False
    if post.in_reply_to_status_id is not None:
        try:
            thread = fetch_bluesky_thread(
                post.author_did or post.handle,
                post.tweet_id,
                depth=0,
                parent_height=4,
                client=client,
            )
            parents = _bluesky_parent_chain(thread, post=post, client=client)
        except TweetFetchFailed:
            truncated = True
    acquired = _acquire_bluesky_with_parents(post, parents, client=client)
    if truncated and not acquired.truncated:
        return AcquiredThread(records=acquired.records, truncated=True)
    return acquired
