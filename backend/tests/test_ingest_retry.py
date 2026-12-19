"""The one retry schedule every ingest fetch shares, and what it is spent on.

Covers the policy (attempts, which failures retry, ``Retry-After``) and the
X post read that runs it on a mock transport. The CDN stream and Telegram
embed callers are tested in ``test_archive`` and ``test_chase_telegram``.
"""

from __future__ import annotations

import httpx
import pytest

from app.services.tweet_ingest import retry, x_post
from app.services.tweet_ingest.errors import (
    TweetFetchFailed,
    TweetNotAccessible,
    TweetUpstreamBusy,
    TweetUpstreamUnreachable,
)
from tests._fixtures import mock_http_client, x_api_problem, x_api_response

_TWEET_ID = "1657834636792287232"


# ── The policy ────────────────────────────────────────────────────────────


def test_a_transient_failure_is_attempted_the_whole_schedule(retry_sleeps):
    """Three attempts with the documented backoff between them; the caller sees the last failure."""
    attempts: list[int] = []

    def call() -> str:
        attempts.append(1)
        raise TweetUpstreamBusy("upstream returned 429")

    with pytest.raises(TweetUpstreamBusy):
        retry.retrying(call, what="a tweet")
    assert len(attempts) == retry.ATTEMPTS
    assert retry_sleeps == list(retry.BACKOFF_S)


def test_a_transient_failure_that_clears_answers_on_the_retry(retry_sleeps):
    answers = [TweetUpstreamUnreachable("timeout"), None]

    def call() -> str:
        answer = answers.pop(0)
        if answer is not None:
            raise answer
        return "body"

    assert retry.retrying(call, what="a tweet") == "body"
    assert retry_sleeps == [retry.BACKOFF_S[0]]


@pytest.mark.parametrize(
    "failure",
    [TweetNotAccessible("gone"), TweetFetchFailed("X API returned no post")],
)
def test_a_failure_a_retry_cannot_fix_is_raised_at_once(failure, retry_sleeps):
    """A deleted post or a drifted payload fails on the first attempt: a retry cannot change the answer."""
    attempts: list[int] = []

    def call() -> str:
        attempts.append(1)
        raise failure

    with pytest.raises(type(failure)):
        retry.retrying(call, what="a tweet")
    assert attempts == [1]
    assert retry_sleeps == []


def test_a_short_retry_after_replaces_the_pause_it_is_longer_than(retry_sleeps):
    """A ``Retry-After`` longer than the schedule is honoured; a shorter one does not shorten the backoff."""

    def call() -> str:
        raise TweetUpstreamBusy("upstream returned 429", retry_after=2.0)

    with pytest.raises(TweetUpstreamBusy):
        retry.retrying(call, what="a tweet")
    assert retry_sleeps == [2.0, retry.BACKOFF_S[1]]


def test_a_long_retry_after_ends_the_attempts_instead_of_stretching_them(retry_sleeps):
    """A fetch never sleeps past ``RETRY_BUDGET_S`` in total (the paste runs it inline)."""
    attempts: list[int] = []

    def call() -> str:
        attempts.append(1)
        raise TweetUpstreamBusy("upstream returned 429", retry_after=retry.RETRY_BUDGET_S + 1)

    with pytest.raises(TweetUpstreamBusy):
        retry.retrying(call, what="a tweet")
    assert attempts == [1]
    assert retry_sleeps == []


@pytest.mark.parametrize(
    "header,expected",
    [("3", 3.0), (" 12 ", 12.0), ("0", 0.0), ("Wed, 21 Oct 2026 07:28:00 GMT", None), ("-1", None)],
)
def test_retry_after_reads_the_delta_seconds_form_only(header, expected):
    """The HTTP-date spelling is ignored: parsing it would trust a remote clock."""
    assert retry.parse_retry_after(header) == expected
    assert retry.parse_retry_after(None) is None


# ── The X post read that runs it ──────────────────────────────────────────


def _client(responses: list[httpx.Response]) -> tuple[httpx.Client, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return responses[min(len(seen) - 1, len(responses) - 1)]

    return mock_http_client(handler), seen


def _served(text: str = "hello") -> httpx.Response:
    return httpx.Response(200, json=x_api_response({"id_str": _TWEET_ID, "text": text}, {}))


def test_a_throttled_post_read_retries_into_the_post(retry_sleeps):
    """A throttled first read is retried and the second serves the post."""
    client, seen = _client([httpx.Response(429), _served()])
    with client:
        assert x_post.fetch_post(_TWEET_ID, client=client).text == "hello"
    assert len(seen) == 2
    assert retry_sleeps == [retry.BACKOFF_S[0]]


def test_a_post_read_honours_the_retry_after_x_sends(retry_sleeps):
    client, _seen = _client([httpx.Response(429, headers={"Retry-After": "4"}), _served()])
    with client:
        x_post.fetch_post(_TWEET_ID, client=client)
    assert retry_sleeps == [4.0]


def test_a_deleted_post_costs_one_read(retry_sleeps):
    client, seen = _client([httpx.Response(200, json=x_api_problem(_TWEET_ID))])
    with client, pytest.raises(TweetNotAccessible):
        x_post.fetch_post(_TWEET_ID, client=client)
    assert len(seen) == 1
    assert retry_sleeps == []


def test_only_a_served_post_is_cached(retry_sleeps):
    """The cache sits outside the retried round trip: the 429 caches nothing, and the won post is served next."""
    client, seen = _client([httpx.Response(429), _served()])
    with client:
        first = x_post.fetch_post(_TWEET_ID, client=client)
        assert x_post.fetch_post(_TWEET_ID, client=client) == first
    assert len(seen) == 2
