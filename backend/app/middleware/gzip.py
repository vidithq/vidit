"""Selective GZip middleware that skips already-compressed binary responses."""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

_BYPASS_EXACT_TYPES = frozenset({"application/zip", "application/x-zip-compressed"})
_BYPASS_PREFIXES = ("image/", "video/")


def _is_already_compressed(content_type: str) -> bool:
    media_type = content_type.split(";", 1)[0].strip().lower()
    return media_type in _BYPASS_EXACT_TYPES or media_type.startswith(_BYPASS_PREFIXES)


class SelectiveGZipMiddleware:
    """Delegate to ``GZipMiddleware`` unless the response carries an already-compressed type.

    Bypassing ``application/zip``, ``image/*``, and ``video/*`` preserves ``Content-Length`` and
    avoids synchronous level-9 gzip CPU stalls on the asyncio event loop for streamed archives
    and media files.
    """

    def __init__(self, app: ASGIApp, *, minimum_size: int = 500, compresslevel: int = 9) -> None:
        self.app = app
        self.minimum_size = minimum_size
        self.compresslevel = compresslevel

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        bypass = False

        async def dispatch(inner_scope: Scope, inner_receive: Receive, gzip_send: Send) -> None:
            nonlocal bypass

            async def routed_send(message: Message) -> None:
                nonlocal bypass
                if message["type"] == "http.response.start":
                    content_type = Headers(raw=message.get("headers", [])).get("content-type", "")
                    bypass = _is_already_compressed(content_type)
                if bypass:
                    await send(message)
                else:
                    await gzip_send(message)

            await self.app(inner_scope, inner_receive, routed_send)

        gzip_app = GZipMiddleware(
            dispatch,
            minimum_size=self.minimum_size,
            compresslevel=self.compresslevel,
        )
        await gzip_app(scope, receive, send)
