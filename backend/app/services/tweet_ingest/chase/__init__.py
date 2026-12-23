"""Chase the footage a post points at: one dispatcher and shared embed HTTP helpers."""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Iterable

import httpx

from app.services.storage import scrub_log

from ..errors import TweetImportError
from ..http import BROWSER_HEADERS, BROWSER_TIMEOUT_S, USER_AGENT, http_get
from ..records import (
    ChaseResult,
    ParsedMedia,
    SourceLink,
    SourcePost,
    TweetRecord,
    expand_shortlinks,
)
from ..resolve import link_identity, sole_candidate, source_candidates, thread_candidates
from ..retry import is_transient, retrying
from ..urls import is_importable_link, x_status_id
from ..x_post import fetch_post, source_post
from . import bluesky, facebook, telegram, tiktok

logger = logging.getLogger(__name__)

__all__ = ["POST_TEXT_MAX", "chase_post", "chase_thread", "named_post_texts"]

# The most characters kept of one post's text.
POST_TEXT_MAX = 1000
# Each X post read is billed (:mod:`x_post`), so only a post's first links are read.
_NAMED_LINKS_MAX = 2


def get_page(
    url: str,
    *,
    client: httpx.Client | None,
    headers: dict[str, str] | None = None,
    timeout: float | None = None,
) -> httpx.Response:
    """One GET of ``url`` under the retry schedule, any status but a transient one.

    Redirects are not followed: each chaser's URL gate vets only the first hop,
    so a 3xx comes back for the caller to read or refuse.
    """
    req_headers = (
        headers if headers is not None else {"User-Agent": USER_AGENT, "Accept": "text/html"}
    )
    if timeout is None:
        return retrying(lambda: http_get(url, headers=req_headers, client=client), what=url)
    return retrying(
        lambda: http_get(url, headers=req_headers, client=client, timeout=timeout), what=url
    )


def read_page(
    url: str,
    *,
    client: httpx.Client | None,
    headers: dict[str, str] | None = None,
    timeout: float | None = None,
) -> str | None:
    """The page at ``url``, ``None`` unless it answered 200 (a 3xx reads as unavailable)."""
    resp = get_page(url, client=client, headers=headers, timeout=timeout)
    return resp.text if resp.status_code == 200 else None


def embed_result(
    target: str, posted_at: str | None, media: list[ParsedMedia], text: str = ""
) -> ChaseResult:
    """``chased`` with at least a date or media, else ``not_accessible``.

    ``url`` is the target as written: the resolution matches it back to the declared link.
    """
    if posted_at is None and not media:
        return ChaseResult(outcome="not_accessible")
    return ChaseResult(
        outcome="chased",
        post=SourcePost(url=target, posted_at=posted_at, media=media, text=text),
    )


def _chase_x(target: str, *, client: httpx.Client | None = None) -> ChaseResult:
    """The X status ``target`` (a bare id or a status URL) read through the X API."""
    # ``isdigit`` alone accepts any Unicode decimal digit, which X cannot read.
    status_id = target if target.isascii() and target.isdigit() else x_status_id(target)
    if status_id is None:
        return ChaseResult(outcome="no_target")
    post = source_post(fetch_post(status_id, client=client))
    if post is None:
        return ChaseResult(outcome="not_accessible")
    return ChaseResult(outcome="chased", post=post)


def chase_post(target: str, *, client: httpx.Client | None = None) -> ChaseResult:
    """The footage post ``target`` names, chased by the module serving its host.

    ``target`` is a linked URL or a bare X status id (all an export holds for a
    quote). ``no_target`` hands it to the next chaser. Never raises: a chase
    must never fail the ingestion, and a throttled or unanswered upstream reads
    ``transient_failure``. ``client`` is for tests (a ``MockTransport``).
    """
    chasers = (
        lambda: _chase_x(target, client=client),
        lambda: bluesky.chase(target, client=client),
        lambda: telegram.chase(
            target,
            read_page=lambda url: read_page(url, client=client),
            embed_result=embed_result,
        ),
        lambda: tiktok.chase(
            target,
            get_page=lambda url: get_page(
                url, client=client, headers=BROWSER_HEADERS, timeout=BROWSER_TIMEOUT_S
            ),
            read_page=lambda url: read_page(
                url, client=client, headers=BROWSER_HEADERS, timeout=BROWSER_TIMEOUT_S
            ),
            embed_result=embed_result,
        ),
        lambda: facebook.chase(
            target,
            get_page=lambda url: get_page(
                url, client=client, headers=BROWSER_HEADERS, timeout=BROWSER_TIMEOUT_S
            ),
            embed_result=embed_result,
        ),
    )
    for chaser in chasers:
        try:
            chased = chaser()
        except TweetImportError as exc:
            return ChaseResult(
                outcome="transient_failure" if is_transient(exc) else "not_accessible"
            )
        except Exception:
            logger.debug("Chase of %s failed", scrub_log(target), exc_info=True)
            return ChaseResult(outcome="not_accessible")
        if chased.outcome != "no_target":
            return chased
    return ChaseResult(outcome="no_target")


def named_post_texts(
    *, quoted_id: str | None, links: Iterable[SourceLink], client: httpx.Client | None = None
) -> list[str]:
    """The labelled text of the posts a post names: the one it quotes, then its first links
    a chaser reads (:func:`urls.is_importable_link`).

    One hop: a named post's own quote and links are not read. A post that cannot be read,
    or that holds no text, is skipped. Each text is cut at ``POST_TEXT_MAX``.
    """
    seen = {quoted_id}
    linked: list[str] = []
    for link in links:
        key = x_status_id(link.url) or link.url
        if is_importable_link(link.url) and key not in seen:
            seen.add(key)
            linked.append(link.url)
    targets = [("Quoted post", quoted_id)] if quoted_id is not None else []
    targets += [("Linked post", url) for url in linked[:_NAMED_LINKS_MAX]]
    texts: list[str] = []
    for label, target in targets:
        named = chase_post(target, client=client).post
        text = expand_shortlinks(named.text, named.external_sources).strip() if named else ""
        if text:
            texts.append(f"{label}: {text[:POST_TEXT_MAX]}")
    return texts


def _with_upstream(chased: SourcePost, *, client: httpx.Client | None) -> SourcePost:
    """``chased`` with the post it names as its own source read onto it: the second hop.

    A post that re-uploads footage often links the post it took it from. Only an X post
    serves its links, and only its sole candidate link off X is read, so the hop never
    costs a billed X read. A link no chaser resolves leaves ``chased`` as it was.
    """
    if chased.status_id is None:
        return chased
    candidates = source_candidates(
        (link.url for link in chased.external_sources), owner_handle=chased.author or ""
    )
    if len(candidates) != 1 or x_status_id(candidates[0]) is not None:
        return chased
    upstream = chase_post(candidates[0], client=client).post
    return dataclasses.replace(chased, upstream=upstream) if upstream is not None else chased


def _declares(record: TweetRecord, target: str) -> bool:
    """Whether ``record`` named ``target``, by quote id or link."""
    return record.quoted_status_id == target or any(
        link.url == target for link in record.external_sources
    )


def _is_own_chased_post(chased: SourcePost, *, own_handle: str, own_did: str | None) -> bool:
    """Whether ``chased`` belongs to the thread's own author (cross-reference, not footage)."""
    return (chased.author or "").lower() == own_handle or (
        own_did is not None and chased.author_did == own_did
    )


def _attach_linked(
    records: list[TweetRecord], target: str, chased: SourcePost
) -> list[TweetRecord]:
    """Append ``chased`` to the first record declaring ``target``."""
    attached = False
    out: list[TweetRecord] = []
    for record in records:
        if not attached and _declares(record, target):
            out.append(dataclasses.replace(record, linked=[*record.linked, chased]))
            attached = True
        else:
            out.append(record)
    return out


def _chase_extra_candidates(
    records: list[TweetRecord],
    *,
    attempted: set[str],
    x_reads_spent: int,
    has_quotes: bool,
    own_handle: str,
    own_did: str | None,
    client: httpx.Client | None,
) -> list[TweetRecord]:
    """Chase remaining importable candidates onto ``TweetRecord.linked``.

    Off-X links (Bluesky, Telegram, TikTok, Facebook) are free and chased up to the
    secondary-source cap. X status links are billed: at most one X status candidate is
    chased when the thread has no quotes, no prior X read, and only one unchased X link.
    """
    from app.models.source import MAX_SOURCES_PER_EVENT

    remaining = [url for url in thread_candidates(records) if link_identity(url) not in attempted][
        : MAX_SOURCES_PER_EVENT - 1
    ]
    importable = [url for url in remaining if is_importable_link(url)]
    if not importable:
        return records
    x_candidates = [url for url in importable if x_status_id(url) is not None]
    allow_x = not has_quotes and x_reads_spent == 0 and len(x_candidates) == 1
    current = records
    for url in importable:
        if x_status_id(url) is not None and not allow_x:
            continue
        chased = chase_post(url, client=client).post
        if chased is None or _is_own_chased_post(chased, own_handle=own_handle, own_did=own_did):
            continue
        current = _attach_linked(current, url, chased)
    return current


def chase_thread(
    records: list[TweetRecord], *, client: httpx.Client | None = None
) -> list[TweetRecord]:
    """``records`` with its chase targets resolved onto it.

    The primary target is the one quoted post the records name without carrying it (a read
    holds only its id), else the thread's sole source candidate. A failed primary chase leaves
    ``TweetRecord.chase_outcome`` on the declaring record. A chased primary X post is read one
    hop further (:func:`_with_upstream`).

    Any remaining importable candidates (off-X links, plus a single X status link when no
    quote or prior X read spent the thread's one billed X read) are chased onto
    ``TweetRecord.linked`` so secondary and multi-source links carry their post dates and
    footage too.
    """
    own_handle = records[0].handle.lower() if records else ""
    own_did = records[0].author_did if records else None
    quoted_ids = {
        record.quoted_status_id for record in records if record.quoted_status_id is not None
    }
    has_inline_quote = any(record.quoted is not None for record in records)
    has_quotes = has_inline_quote or bool(quoted_ids)
    attempted: set[str] = set()
    x_reads_spent = 0

    for record in records:
        if record.quoted is not None:
            attempted.add(link_identity(record.quoted.url))
            if record.quoted.upstream is not None:
                attempted.add(link_identity(record.quoted.upstream.url))

    current = records
    if not has_inline_quote and len(quoted_ids) <= 1:
        quoted_id = next(iter(quoted_ids), None)
        target = quoted_id if quoted_id is not None else sole_candidate(records)
        if target is not None:
            if quoted_id is not None:
                attempted.add(f"x:{quoted_id}")
                x_reads_spent = 1
            else:
                attempted.add(link_identity(target))
                if x_status_id(target) is not None:
                    x_reads_spent = 1
            result = chase_post(target, client=client)
            chased = result.post
            if chased is None:
                current = [
                    dataclasses.replace(record, chase_outcome=result.outcome)
                    if _declares(record, target)
                    else record
                    for record in current
                ]
            elif quoted_id is None and _is_own_chased_post(
                chased, own_handle=own_handle, own_did=own_did
            ):
                # An own-post link that slipped the URL-level exclusion (the handle-less
                # ``i/web/status`` form or a renamed Bluesky handle) is a cross-reference.
                # A quote is exempt: quoting one's own post declares it as the source.
                return current
            else:
                chased = _with_upstream(chased, client=client)
                attempted.add(link_identity(chased.url))
                if chased.upstream is not None:
                    attempted.add(link_identity(chased.upstream.url))
                # A status goes in the quote slot (no record carries a quote here), any other
                # post in the linked list.
                current = [
                    (
                        dataclasses.replace(record, quoted=chased)
                        if chased.status_id is not None
                        else dataclasses.replace(record, linked=[*record.linked, chased])
                    )
                    if _declares(record, target)
                    else record
                    for record in current
                ]

    return _chase_extra_candidates(
        current,
        attempted=attempted,
        x_reads_spent=x_reads_spent,
        has_quotes=has_quotes,
        own_handle=own_handle,
        own_did=own_did,
        client=client,
    )
