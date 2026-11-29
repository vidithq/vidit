"""HTTP ``Link: rel="next"`` pagination helpers for list routers."""

from __future__ import annotations

from collections.abc import Callable

from fastapi import Request, Response


def paged[T](
    request: Request, response: Response, window: list[T], size: int, cursor_of: Callable[[T], str]
) -> list[T]:
    """The page of an over-fetched ``size + 1`` window. When the window holds the extra row,
    ``response`` carries the :func:`next_link` to the cursor of the page's last row."""
    page = window[:size]
    if len(window) > size:
        response.headers["Link"] = next_link(request, cursor_of(page[-1]))
    return page


def next_link(request: Request, cursor: str) -> str:
    """Keeps every caller filter, replaces ``cursor`` and drops the offset ``page``: the two walks
    must not share a URL. Mirrored by ``lib/pagination.ts``."""
    url = request.url.remove_query_params("page").include_query_params(cursor=cursor)
    return f'<{url}>; rel="next"'
