"""The one outgoing GET the ingestion's fetches share, and its failure mapping."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import httpx

from .errors import TweetUpstreamBusy, TweetUpstreamUnreachable
from .retry import parse_retry_after

HTTP_TIMEOUT_S = 5.0
BROWSER_TIMEOUT_S = 15.0
USER_AGENT = "vidit-tweet-import/1.0"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BROWSER_HEADERS = {
    "User-Agent": BROWSER_USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}


@contextmanager
def upstream_unreachable() -> Iterator[None]:
    """Raise a transport failure inside the block as :class:`TweetUpstreamUnreachable`."""
    try:
        yield
    except httpx.HTTPError as exc:
        raise TweetUpstreamUnreachable(f"transport error: {exc}") from exc


def raise_if_busy(resp: httpx.Response, *, who: str = "upstream") -> None:
    """Raise a 429 or a 5xx as :class:`TweetUpstreamBusy`, the failure the retry schedule retries."""
    if resp.status_code == 429 or resp.status_code >= 500:
        raise TweetUpstreamBusy(
            f"{who} returned {resp.status_code}",
            retry_after=parse_retry_after(resp.headers.get("Retry-After")),
        )


def http_get(
    url: str,
    *,
    headers: dict[str, str],
    client: httpx.Client | None,
    params: dict[str, str] | None = None,
    timeout: float = HTTP_TIMEOUT_S,
) -> httpx.Response:
    """One GET of ``url``, any status but a transient one; redirects are never followed.

    ``client`` is for tests (a ``MockTransport``).
    """
    with upstream_unreachable():
        if client is None:
            with httpx.Client(timeout=timeout, follow_redirects=False) as own_client:
                resp = own_client.get(url, params=params, headers=headers)
        else:
            resp = client.get(url, params=params, headers=headers, timeout=timeout)
    raise_if_busy(resp)
    return resp
