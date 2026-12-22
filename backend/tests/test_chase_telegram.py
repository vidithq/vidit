"""Unit tests for the Telegram chaser (offline).

Covers the SSRF URL guard (``urls.telegram_post_url`` admits only a public t.me
post) and the embed parser (``chase`` over synthetic HTML with real ``tgme_*``
classes). Fetches use an ``httpx.MockTransport`` client.
"""

from __future__ import annotations

import httpx
import pytest

from app.services.tweet_ingest import retry
from app.services.tweet_ingest.chase import chase_post
from app.services.tweet_ingest.records import ChaseResult, SourcePost
from app.services.tweet_ingest.urls import telegram_post_url
from tests._fixtures import mock_http_client

# ── SSRF URL guard ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://t.me/somechannel/12345", "https://t.me/somechannel/12345"),
        ("http://t.me/somechannel/12345", "https://t.me/somechannel/12345"),  # normalised to https
        (
            "https://t.me/somechannel/12345?single",
            "https://t.me/somechannel/12345",
        ),  # query dropped
        ("https://www.t.me/chan/9", "https://t.me/chan/9"),  # www. host accepted
        ("https://T.ME/Chan/9", "https://t.me/Chan/9"),  # case-insensitive host
    ],
)
def test_post_url_accepts_public_posts(url: str, expected: str) -> None:
    assert telegram_post_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "https://t.me/somechannel",  # channel only, no post id
        "https://t.me/c/1234567890/42",  # private channel form (extra segment)
        "https://t.me/joinchat/AAAAAE",  # invite link, non-numeric id
        "https://t.me/chan/notanumber",  # non-numeric id
        "https://t.me/chan/12/extra",  # extra path segment
        "https://evil.com/chan/12",  # non-telegram host
        "https://t.me.evil.com/chan/12",  # look-alike host
        "https://user:pass@t.me/chan/12",  # embedded credentials
        "https://t.me:8080/chan/12",  # non-standard port
        "ftp://t.me/chan/12",  # non-http scheme
        "not a url at all",
    ],
)
def test_post_url_rejects_everything_else(url: str) -> None:
    assert telegram_post_url(url) is None


def test_disallowed_url_never_fetches() -> None:
    """A non-post URL returns None before the transport is touched."""

    def handler(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("a disallowed URL must never be fetched")

    client = mock_http_client(handler)
    try:
        assert chase_post("https://evil.com/chan/12", client=client).outcome == "no_target"
        assert chase_post("https://t.me/joinchat/AAA", client=client).outcome == "no_target"
    finally:
        client.close()


# ── Embed parser ──────────────────────────────────────────────────────────

_DATE = "2026-03-04T13:20:00+00:00"


def _client(html_text: str, *, status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params.get("embed") == "1"
        return httpx.Response(status, text=html_text)

    return mock_http_client(handler)


def _raising_client(exc: httpx.HTTPError) -> httpx.Client:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise exc

    return mock_http_client(handler)


def _fetch(html_text: str, *, status: int = 200) -> SourcePost | None:
    """The post one chase of a canned embed yields, or ``None``."""
    return _chase(html_text, status=status).post


def _chase(html_text: str, *, status: int = 200) -> ChaseResult:
    client = _client(html_text, status=status)
    try:
        return chase_post("https://t.me/somechannel/12345", client=client)
    finally:
        client.close()


_PHOTO_HTML = (
    '<div class="tgme_widget_message js-widget_message">'
    '<a class="tgme_widget_message_photo_wrap" '
    "style=\"background-image:url('https://cdn4.cdn-telegram.org/file/photo1.jpg')\"></a>"
    f'<time datetime="{_DATE}" class="time"></time>'
    "</div>"
)

_VIDEO_HTML = (
    '<div class="tgme_widget_message">'
    '<video class="tgme_widget_message_video" '
    'src="https://cdn4.cdn-telegram.org/file/video1.mp4"></video>'
    f'<time datetime="{_DATE}"></time>'
    "</div>"
)

# Trusted video and photo: the photo is a poster, so only the video is taken.
_VIDEO_AND_PHOTO_HTML = (
    '<div class="tgme_widget_message">'
    '<a class="tgme_widget_message_photo_wrap" '
    "style=\"background-image:url('https://cdn4.cdn-telegram.org/file/poster.jpg')\"></a>"
    '<video src="https://cdn4.cdn-telegram.org/file/video1.mp4"></video>'
    f'<time datetime="{_DATE}"></time>'
    "</div>"
)

# Sensitive post: date and withheld-media marker; the poster photo is not footage.
_SENSITIVE_HTML = (
    '<div class="tgme_widget_message">'
    '<a class="tgme_widget_message_photo_wrap" '
    "style=\"background-image:url('https://cdn4.cdn-telegram.org/file/poster.jpg')\"></a>"
    '<div class="message_media_not_supported">Please open Telegram to view this post</div>'
    f'<time datetime="{_DATE}"></time>'
    "</div>"
)

# Dated message whose media URL is a look-alike host.
_UNTRUSTED_MEDIA_HTML = (
    '<div class="tgme_widget_message">'
    '<video src="https://evil-cdn-telegram.org/file/x.mp4"></video>'
    f'<time datetime="{_DATE}"></time>'
    "</div>"
)

# telesco.pe is the other trusted media base.
_TELESCO_HTML = (
    '<div class="tgme_widget_message">'
    '<video src="https://telesco.pe/file/video9.mp4"></video>'
    f'<time datetime="{_DATE}"></time>'
    "</div>"
)

# The footer "VIEW IN TELEGRAM" link is on normal posts and must not suppress inlined media.
_VIDEO_WITH_CHROME_HTML = (
    '<div class="tgme_widget_message">'
    '<video src="https://cdn4.cdn-telegram.org/file/video1.mp4"></video>'
    '<a class="tgme_widget_message_link">VIEW IN TELEGRAM</a>'
    f'<time datetime="{_DATE}"></time>'
    "</div>"
)
_PHOTO_WITH_CHROME_HTML = (
    '<div class="tgme_widget_message">'
    '<a class="tgme_widget_message_photo_wrap" '
    "style=\"background-image:url('https://cdn4.cdn-telegram.org/file/photo1.jpg')\"></a>"
    '<a class="tgme_widget_message_link">VIEW IN TELEGRAM</a>'
    f'<time datetime="{_DATE}" class="time"></time>'
    "</div>"
)

# Withheld-media marker plus an inlined video: the video wins.
_WITHHELD_MARKER_WITH_VIDEO_HTML = (
    '<div class="tgme_widget_message">'
    '<video src="https://cdn4.cdn-telegram.org/file/video1.mp4"></video>'
    '<div class="message_media_not_supported">Please open Telegram to view this post</div>'
    f'<time datetime="{_DATE}"></time>'
    "</div>"
)

# The notice a post withholds its media with, and the hidden client fallback
# the embed wraps the same notice in for a browser that cannot draw a custom emoji.
_NOTICE = (
    '<div class="message_media_not_supported_wrap"><div class="message_media_not_supported">'
    "Please open Telegram to view this post</div> </div>"
)


def _emoji_post(lead: str, photo: str) -> str:
    """A post whose text holds a custom emoji, so the embed carries the hidden fallback."""
    return (
        f'<div class="tgme_widget_message text_not_supported_wrap">{lead}'
        '<div class="media_supported_cont"><a class="tgme_widget_message_photo_wrap" '
        f"style=\"background-image:url('{photo}')\"></a>"
        '<div class="tgme_widget_message_text"><tg-emoji emoji-id="1"></tg-emoji> text</div>'
        f'</div><div class="media_not_supported_cont">{_NOTICE}</div>'
        f'<time datetime="{_DATE}"></time></div>'
    )


def test_photo_embed_yields_date_and_image() -> None:
    embed = _fetch(_PHOTO_HTML)
    assert embed is not None
    assert embed.posted_at == _DATE
    assert [(m.kind, m.remote_url) for m in embed.media] == [
        ("image", "https://cdn4.cdn-telegram.org/file/photo1.jpg")
    ]


def test_video_embed_yields_date_and_mp4() -> None:
    embed = _fetch(_VIDEO_HTML)
    assert embed is not None
    assert embed.posted_at == _DATE
    assert [(m.kind, m.content_type) for m in embed.media] == [("video", "video/mp4")]


def test_video_preferred_over_poster_photo() -> None:
    embed = _fetch(_VIDEO_AND_PHOTO_HTML)
    assert embed is not None
    assert [m.kind for m in embed.media] == ["video"]
    assert embed.media[0].remote_url == "https://cdn4.cdn-telegram.org/file/video1.mp4"


def test_a_video_named_twice_counts_once() -> None:
    embed = _fetch(_VIDEO_HTML + _VIDEO_HTML)
    assert embed is not None
    assert [m.kind for m in embed.media] == ["video"]


def test_telesco_pe_media_is_trusted() -> None:
    embed = _fetch(_TELESCO_HTML)
    assert embed is not None
    assert [m.remote_url for m in embed.media] == ["https://telesco.pe/file/video9.mp4"]


def test_view_in_telegram_chrome_does_not_withhold_video() -> None:
    embed = _fetch(_VIDEO_WITH_CHROME_HTML)
    assert embed is not None
    assert [m.kind for m in embed.media] == ["video"]


def test_view_in_telegram_chrome_does_not_withhold_photo() -> None:
    embed = _fetch(_PHOTO_WITH_CHROME_HTML)
    assert embed is not None
    assert [(m.kind, m.remote_url) for m in embed.media] == [
        ("image", "https://cdn4.cdn-telegram.org/file/photo1.jpg")
    ]


def test_inlined_video_wins_over_withheld_marker() -> None:
    # The marker only suppresses the poster photo.
    embed = _fetch(_WITHHELD_MARKER_WITH_VIDEO_HTML)
    assert embed is not None
    assert [m.kind for m in embed.media] == ["video"]


def test_sensitive_post_yields_date_only() -> None:
    embed = _fetch(_SENSITIVE_HTML)
    assert embed is not None
    assert embed.posted_at == _DATE
    assert embed.media == []


@pytest.mark.parametrize(
    "lead,media",
    [
        ("", [("image", "https://cdn4.cdn-telegram.org/file/photo1.jpg")]),
        (_NOTICE, []),  # the notice outside the fallback still withholds
    ],
)
def test_emoji_fallback_withholds_nothing(lead: str, media: list[tuple[str, str]]) -> None:
    embed = _fetch(_emoji_post(lead, "https://cdn4.cdn-telegram.org/file/photo1.jpg"))
    assert embed is not None
    assert embed.posted_at == _DATE
    assert [(m.kind, m.remote_url) for m in embed.media] == media


def test_untrusted_media_host_dropped_date_kept() -> None:
    embed = _fetch(_UNTRUSTED_MEDIA_HTML)
    assert embed is not None
    assert embed.posted_at == _DATE
    assert embed.media == []


def test_embed_unavailable_yields_none() -> None:
    assert _fetch('<div class="tgme_page">Post not found</div>') is None


def test_hostile_html_yields_none() -> None:
    assert _fetch("<html><body>totally unrelated markup</body></html>") is None
    assert _fetch("") is None


def test_message_without_date_or_media_yields_none() -> None:
    assert _fetch('<div class="tgme_widget_message"></div>') is None


def test_non_200_yields_none() -> None:
    """A refusal that is not throttling is final: ``not_accessible``, no retry."""
    for status in (404, 302):
        result = _chase(_PHOTO_HTML, status=status)
        assert result.post is None
        assert result.outcome == "not_accessible"


def test_a_throttled_embed_is_retried_and_named_transient(retry_sleeps) -> None:
    """A 429 is retried and named ``transient_failure``, so the analyst is told to
    import again later rather than that the source has no footage."""
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(429)

    client = mock_http_client(handler)
    try:
        result = chase_post("https://t.me/somechannel/12345", client=client)
    finally:
        client.close()
    assert result.post is None
    assert result.outcome == "transient_failure"
    assert len(calls) == retry.ATTEMPTS
    assert retry_sleeps == list(retry.BACKOFF_S)


def test_transport_error_yields_none(retry_sleeps) -> None:
    client = _raising_client(httpx.ConnectError("boom"))
    try:
        result = chase_post("https://t.me/somechannel/12345", client=client)
    finally:
        client.close()
    assert result.post is None
    assert result.outcome == "transient_failure"


# ── Post text ─────────────────────────────────────────────────────────────

_TEXT_HTML = (
    '<div class="tgme_widget_message">'
    '<div class="tgme_widget_message_metatext js-message_reply_text">Earlier post</div>'
    '<div class="tgme_widget_message_text js-message_text" dir="auto">'
    'Fire north of <b>Smallville</b><br/>near the <a href="https://example.com">bridge</a> &amp; '
    "the depot</div>"
    f'<time datetime="{_DATE}"></time>'
    "</div>"
)


def test_the_post_text_is_read_as_plain_text() -> None:
    """Line breaks stay, markup and the reply preview go, entities are decoded."""
    post = _fetch(_TEXT_HTML)
    assert post is not None
    assert post.text == "Fire north of Smallville\nnear the bridge & the depot"


def test_a_post_without_text_reads_as_empty() -> None:
    post = _fetch(_VIDEO_HTML)
    assert post is not None
    assert post.text == ""
