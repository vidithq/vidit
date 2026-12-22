"""The Telegram API reader behind the public embed (offline: a fake client answers)."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from telethon import errors
from telethon.tl import types

from app.config import settings
from app.services.tweet_ingest import download_cdn_media, retry, telegram_api
from app.services.tweet_ingest.chase import chase_post
from app.services.tweet_ingest.errors import (
    MediaTooLarge,
    TweetFetchFailed,
    TweetNotAccessible,
    TweetUpstreamBusy,
    TweetUpstreamUnreachable,
)
from app.services.tweet_ingest.records import ParsedMedia
from tests._fixtures import mock_http_client

_POST = "https://t.me/somechannel/100"
_DATE = "2026-03-04T13:20:00+00:00"
_NOTICE = '<div class="message_media_not_supported">Please open Telegram to view this post</div>'
_SERVED = '<video src="https://cdn4.cdn-telegram.org/file/video1.mp4"></video>'


def _photo() -> types.Photo:
    return types.Photo(
        id=1, access_hash=1, file_reference=b"", date=None, sizes=[], dc_id=1, has_stickers=False
    )


def _document(mime: str = "video/mp4", size: int = 1000) -> types.Document:
    return types.Document(
        id=1,
        access_hash=1,
        file_reference=b"",
        date=None,
        mime_type=mime,
        size=size,
        dc_id=1,
        attributes=[],
    )


def _message(message_id: int, file: Any = None, *, group: int | None = None, rich: Any = None):
    media = None
    if isinstance(file, types.Photo):
        media = types.MessageMediaPhoto(photo=file)
    elif isinstance(file, types.Document):
        media = types.MessageMediaDocument(document=file)
    return types.Message(
        id=message_id,
        peer_id=types.PeerChannel(7),
        date=None,
        message="",
        media=media,
        grouped_id=group,
        rich_message=rich,
    )


@pytest.fixture
def telegram(monkeypatch) -> SimpleNamespace:
    """A configured account whose client serves ``messages`` and raises ``error`` when set."""
    state = SimpleNamespace(
        messages={}, error=None, lookups=[], peer=types.PeerChannel(7), downloads=0
    )

    class FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def connect(self) -> None:
            if state.error is not None:
                raise state.error

        async def disconnect(self) -> None:
            pass

        async def __call__(self, request: Any) -> Any:
            state.lookups.append(request.username)
            channel = types.Channel(
                id=7, title="", photo=None, date=None, access_hash=9, username=request.username
            )
            return SimpleNamespace(peer=state.peer, chats=[channel])

        async def get_messages(self, channel: Any, ids: Any) -> Any:
            assert isinstance(channel, types.InputChannel)
            if isinstance(ids, int):
                return state.messages.get(ids)
            return [state.messages.get(message_id) for message_id in ids]

        async def download_media(self, file: Any, target: Any) -> bytes:
            state.downloads += 1
            return b"mp4"

    monkeypatch.setattr(telegram_api, "TelegramClient", FakeClient)
    monkeypatch.setattr(telegram_api, "StringSession", lambda value: value)
    monkeypatch.setattr(telegram_api, "_channels", {})
    monkeypatch.setattr(settings, "telegram_api_id", "1")
    monkeypatch.setattr(settings, "telegram_api_hash", "hash")
    monkeypatch.setattr(settings, "telegram_session", "session")
    return state


def _chase(media_html: str):
    page = f'<div class="tgme_widget_message">{media_html}<time datetime="{_DATE}"></time></div>'
    with mock_http_client(lambda request: httpx.Response(200, text=page)) as client:
        return chase_post(_POST, client=client)


def _urls(media: list[ParsedMedia]) -> list[tuple[str, str]]:
    return [(item.kind, item.remote_url) for item in media]


def test_the_api_supplies_the_media_the_embed_withholds(telegram):
    telegram.messages = {100: _message(100, _document())}
    chased = _chase(_NOTICE)
    assert chased.post is not None and chased.post.posted_at == _DATE
    [media] = chased.post.media
    assert _urls([media]) == [("video", f"{_POST}?file=0")]
    assert download_cdn_media(media) == b"mp4"
    assert telegram.lookups == ["somechannel"]


def test_an_embed_that_serves_its_media_costs_no_api_read(telegram):
    chased = _chase(_SERVED)
    assert chased.post is not None and len(chased.post.media) == 1
    assert telegram.lookups == []


def test_without_an_account_the_embed_stands(telegram, monkeypatch):
    monkeypatch.setattr(settings, "telegram_session", "")
    chased = _chase(_NOTICE)
    assert chased.post is not None and chased.post.media == []
    with pytest.raises(TweetNotAccessible):
        download_cdn_media(ParsedMedia(kind="video", remote_url=f"{_POST}?file=0"))
    assert telegram.lookups == []


def test_an_album_is_read_whole_with_its_videos_first(telegram):
    telegram.messages = {
        98: _message(98, _document()),
        99: _message(99, _photo(), group=5),
        100: _message(100, _document(), group=5),
        101: _message(101, _document("video/webm"), group=5),
        102: _message(102, _photo(), group=6),
    }
    assert _urls(telegram_api.read_media(_POST)) == [
        ("video", "https://t.me/somechannel/100?file=0"),
        ("image", "https://t.me/somechannel/99?file=0"),
    ]


def test_a_rich_message_lists_its_photos_and_videos(telegram):
    rich = types.RichMessage(blocks=[], photos=[_photo(), _photo()], documents=[_document()])
    telegram.messages = {100: _message(100, rich=rich)}
    assert _urls(telegram_api.read_media(_POST)) == [
        ("video", f"{_POST}?file=2"),
        ("image", f"{_POST}?file=0"),
        ("image", f"{_POST}?file=1"),
    ]


def test_a_username_that_names_no_channel_is_never_read(telegram):
    telegram.peer = types.PeerUser(3)
    telegram.messages = {100: _message(100, _document())}
    with pytest.raises(TweetNotAccessible):
        telegram_api.read_media(_POST)


def test_an_oversized_video_is_refused_before_its_transfer(telegram):
    telegram.messages = {100: _message(100, _document(size=settings.max_video_size + 1))}
    with pytest.raises(MediaTooLarge):
        telegram_api.download(f"{_POST}?file=0")
    assert telegram.downloads == 0


def test_a_file_the_post_no_longer_holds_is_not_accessible(telegram):
    with pytest.raises(TweetNotAccessible):
        telegram_api.download(f"{_POST}?file=0")


@pytest.mark.parametrize(
    ("error", "raised", "outcome"),
    [
        (lambda: errors.FloodWaitError(None, capture=60), TweetUpstreamBusy, "transient_failure"),
        (ConnectionError, TweetUpstreamUnreachable, "transient_failure"),
        (TimeoutError, TweetUpstreamUnreachable, "transient_failure"),
        (lambda: errors.AuthKeyUnregisteredError(None), TweetFetchFailed, "chased"),
        (lambda: errors.AuthKeyDuplicatedError(None), TweetFetchFailed, "chased"),
        (lambda: errors.ChannelPrivateError(None), TweetNotAccessible, "chased"),
    ],
)
def test_only_a_transient_api_failure_fails_the_chase(
    telegram, monkeypatch, error: Callable[[], Exception], raised, outcome
):
    monkeypatch.setattr(retry, "_sleep", lambda seconds: None)
    telegram.error = error()
    with pytest.raises(raised):
        telegram_api.read_media(_POST)
    chased = _chase(_NOTICE)
    assert chased.outcome == outcome
    assert chased.post is None or (chased.post.posted_at, chased.post.media) == (_DATE, [])
