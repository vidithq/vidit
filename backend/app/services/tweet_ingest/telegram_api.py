"""The files of a public Telegram post, read through the Telegram API with a user account.

``chase.telegram`` reads the public embed first and calls this module only for a post whose
media the embed withholds. Optional: without ``TELEGRAM_SESSION`` nothing here is called.

Only a public channel or group resolved from its username is read, so a link never reaches
the account's own chats.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

from telethon import TelegramClient, errors
from telethon.sessions import StringSession
from telethon.tl import types
from telethon.tl.functions.contacts import ResolveUsernameRequest
from telethon.utils import get_input_channel

from app.config import settings
from app.services.storage import scrub_log

from .errors import (
    MediaTooLarge,
    TweetFetchFailed,
    TweetNotAccessible,
    TweetUpstreamBusy,
    TweetUpstreamUnreachable,
)
from .records import ParsedMedia
from .retry import retrying
from .urls import telegram_post_url

logger = logging.getLogger(__name__)

_READ_TIMEOUT_S = 15.0
_DOWNLOAD_TIMEOUT_S = 120.0

# An album holds 10 messages at most, with consecutive ids.
_ALBUM_REACH = 9

# Telegram throttles username lookups hard, so each process keeps the channels it resolved.
_CHANNELS_MAX = 1000
_channels: dict[str, types.InputChannel] = {}


def enabled() -> bool:
    return bool(settings.telegram_session.strip())


def _run[T](call: Callable[[TelegramClient], Awaitable[T]], *, timeout: float) -> T:
    """``call`` on a connected client, its failures raised as the ingestion's own errors."""

    async def session() -> T:
        client = TelegramClient(
            StringSession(settings.telegram_session.strip()),
            int(settings.telegram_api_id),
            settings.telegram_api_hash.strip(),
            flood_sleep_threshold=0,
            receive_updates=False,
        )
        try:
            async with asyncio.timeout(timeout):
                await client.connect()
                return await call(client)
        finally:
            await client.disconnect()

    try:
        return asyncio.run(session())
    except errors.FloodWaitError as exc:
        raise TweetUpstreamBusy("telegram api throttled", retry_after=exc.seconds) from exc
    except (errors.ServerError, OSError) as exc:  # ``TimeoutError`` is an ``OSError``.
        raise TweetUpstreamUnreachable(f"telegram api: {type(exc).__name__}") from exc
    except (errors.UnauthorizedError, errors.AuthKeyError) as exc:
        logger.error("Telegram refused TELEGRAM_SESSION: %s", type(exc).__name__)
        raise TweetFetchFailed("telegram api session refused") from exc
    except errors.RPCError as exc:
        raise TweetNotAccessible(f"telegram api: {type(exc).__name__}") from exc


async def _channel(client: TelegramClient, name: str) -> types.InputChannel:
    key = name.lower()
    if key not in _channels:
        resolved = await client(ResolveUsernameRequest(name))
        if not isinstance(resolved.peer, types.PeerChannel):
            raise TweetNotAccessible("the Telegram link names no public channel")
        if len(_channels) >= _CHANNELS_MAX:
            _channels.clear()
        _channels[key] = get_input_channel(resolved.chats[0])
    return _channels[key]


def _files(message: Any) -> list[types.Photo | types.Document]:
    """The photos and mp4 videos ``message`` carries, in order."""
    if not isinstance(message, types.Message):
        return []
    media = message.media
    rich = message.rich_message
    if isinstance(media, types.MessageMediaPhoto):
        held = [media.photo]
    elif isinstance(media, types.MessageMediaDocument):
        held = [media.document]
    else:
        held = [*rich.photos, *rich.documents] if rich is not None else []
    return [
        file
        for file in held
        if isinstance(file, types.Photo)
        or (isinstance(file, types.Document) and file.mime_type == "video/mp4")
    ]


def _split(url: str) -> tuple[str, int]:
    post_url = telegram_post_url(url)
    if post_url is None:
        raise TweetNotAccessible("not a public Telegram post")
    channel, post_id = post_url.removeprefix("https://t.me/").split("/")
    return channel, int(post_id)


def read_media(post_url: str) -> list[ParsedMedia]:
    """Every photo and video of the post at ``post_url`` and its album, videos first.

    Each ``remote_url`` names one file by its message and position, for :func:`download`.
    """
    channel, post_id = _split(post_url)

    async def read(client: TelegramClient) -> list[Any]:
        ids = range(max(1, post_id - _ALBUM_REACH), post_id + _ALBUM_REACH + 1)
        found = await client.get_messages(await _channel(client, channel), ids=list(ids))
        messages = [message for message in found if message is not None]
        post = next((message for message in messages if message.id == post_id), None)
        if post is None or post.grouped_id is None:
            return [post] if post is not None else []
        return [message for message in messages if message.grouped_id == post.grouped_id]

    messages = retrying(lambda: _run(read, timeout=_READ_TIMEOUT_S), what=post_url)
    media = [
        ParsedMedia(
            kind="image" if isinstance(file, types.Photo) else "video",
            remote_url=f"https://t.me/{channel}/{message.id}?file={index}",
            origin="quote",
        )
        for message in messages
        for index, file in enumerate(_files(message))
    ]
    return sorted(media, key=lambda item: item.kind != "video")


def download(url: str) -> bytes:
    """The bytes of the file ``url`` names, a ``remote_url`` of :func:`read_media`.

    The size is checked before the transfer. A failed transfer is not retried here: Telethon
    already resumes a dropped connection.
    """
    channel, message_id = _split(url)
    index = int(parse_qs(urlparse(url).query)["file"][0])

    async def fetch(client: TelegramClient) -> bytes:
        message = await client.get_messages(await _channel(client, channel), ids=message_id)
        files = _files(message) if message is not None else []
        if index >= len(files):
            raise TweetNotAccessible("the Telegram post no longer holds the file")
        file = files[index]
        if isinstance(file, types.Document) and file.size > settings.max_video_size:
            raise MediaTooLarge(f"telegram file of {file.size} bytes")
        data = await client.download_media(file, bytes)
        if not data:
            raise TweetFetchFailed("telegram api served an empty file")
        return data

    logger.info("Downloading %s through the Telegram API", scrub_log(url))
    return _run(fetch, timeout=_DOWNLOAD_TIMEOUT_S)
