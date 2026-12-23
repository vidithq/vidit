"""Unit tests for the TikTok chaser (offline): URL gates, short-link redirect read, and
``__UNIVERSAL_DATA_FOR_REHYDRATION__`` parsing for video and photo posts."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.services.tweet_ingest import retry
from app.services.tweet_ingest.chase import chase_post
from app.services.tweet_ingest.records import ChaseResult
from app.services.tweet_ingest.urls import (
    is_importable_link,
    is_tiktok_media_url,
    is_trusted_media_url,
    tiktok_post_id,
    tiktok_post_url,
    tiktok_short_url,
)

_ID = "7400000000000000001"
_POST = f"https://www.tiktok.com/@someone/video/{_ID}"
_SHORT = "https://vm.tiktok.com/ZMabc123/"
_VIDEO_HD = f"https://v16-webapp-prime.tiktok.com/video/tos/hd_{_ID}.mp4"
_VIDEO_SD = f"https://v19-webapp-prime.tiktok.com/video/tos/sd_{_ID}.mp4"
_IMAGES = [f"https://p16-sign.tiktokcdn.com/obj/photo{n}.jpeg" for n in (1, 2, 3)]
_CREATED = 1772630400  # 2026-03-04T13:20:00Z


@pytest.mark.parametrize(
    "url,post_id,post_url,short_url",
    [
        (_POST, _ID, _POST, None),
        (
            f"https://m.tiktok.com/@some.one_2/video/{_ID}/",
            _ID,
            f"https://www.tiktok.com/@some.one_2/video/{_ID}",
            None,
        ),
        (
            f"https://tiktok.com/@someone/photo/{_ID}?is_from_webapp=1",
            _ID,
            f"https://www.tiktok.com/@someone/photo/{_ID}",
            None,
        ),
        (f"http://WWW.TIKTOK.COM/@someone/video/{_ID}", _ID, _POST, None),
        (_SHORT, None, None, _SHORT),
        ("http://vt.tiktok.com/ZSxyz", None, None, "https://vt.tiktok.com/ZSxyz/"),
        ("https://tiktok.com/t/ZTcode9", None, None, "https://www.tiktok.com/t/ZTcode9/"),
        ("https://www.tiktok.com/@someone", None, None, None),  # profile
        (f"https://www.tiktok.com/embed/v2/{_ID}", None, None, None),
        ("https://www.tiktok.com/@someone/video/notanumber", None, None, None),
        (f"https://tiktok.com.evil.example/@someone/video/{_ID}", None, None, None),
        (f"https://user:pass@www.tiktok.com/@someone/video/{_ID}", None, None, None),
        (f"https://www.tiktok.com:8443/@someone/video/{_ID}", None, None, None),
        ("https://vm.tiktok.com/", None, None, None),
        ("https://vm.tiktok.com/a/b", None, None, None),
        ("https://evil.tiktok.com/ZMabc123/", None, None, None),
        ("not a url", None, None, None),
    ],
)
def test_the_url_gates(
    url: str, post_id: str | None, post_url: str | None, short_url: str | None
) -> None:
    assert (tiktok_post_id(url), tiktok_post_url(url), tiktok_short_url(url)) == (
        post_id,
        post_url,
        short_url,
    )
    assert is_importable_link(url) is (post_id is not None or short_url is not None)


@pytest.mark.parametrize(
    "url,trusted",
    [
        (_VIDEO_HD, True),
        (_VIDEO_SD, True),
        ("https://p16-sign.tiktokcdn-eu.com/obj/photo.jpeg", True),
        ("https://v19.tiktokcdn-us.com/abc/video.mp4", True),
        ("https://www.tiktok.com/aweme/v1/play/", False),
        ("https://v16-webapp-prime.tiktok.com.evil.example/a.mp4", False),
        ("http://v16-webapp-prime.tiktok.com/a.mp4", False),
    ],
)
def test_tiktok_media_host_gate(url: str, trusted: bool) -> None:
    assert is_tiktok_media_url(url) is trusted
    assert is_trusted_media_url(url) is trusted


def _page(item: Any, *, status_code: int = 0) -> str:
    payload = {
        "__DEFAULT_SCOPE__": {
            "webapp.video-detail": {
                "statusCode": status_code,
                "itemInfo": {"itemStruct": item},
            }
        }
    }
    return (
        '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">'
        f"{json.dumps(payload)}</script>"
    )


def _video_post(
    video: str = _VIDEO_HD,
    *,
    desc: str = "Bridge strike footage",
    bitrate_info: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": _ID,
        "createTime": str(_CREATED),
        "desc": desc,
        "video": {
            "playAddr": video,
            **({"bitrateInfo": bitrate_info} if bitrate_info is not None else {}),
        },
    }


_PHOTO_POST = {
    "id": _ID,
    "createTime": _CREATED,
    "desc": "Three angles",
    # Photo posts also carry background audio under ``video``; images must win.
    "video": {"playAddr": _VIDEO_SD},
    "imagePost": {"images": [{"imageURL": {"urlList": [url, url + "?alt"]}} for url in _IMAGES]},
}

Answer = Callable[[], httpx.Response]


def _ok(page: str) -> Answer:
    return lambda: httpx.Response(200, text=page)


def _chase(answers: dict[str, Answer], target: str = _POST) -> tuple[ChaseResult, list[str]]:
    """Chase ``target`` with each fetched URL answered from ``answers``; also the URLs fetched."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return answers[str(request.url)]()

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return chase_post(target, client=client), seen


@pytest.mark.parametrize(
    "item,media,text",
    [
        (_video_post(), [("video", _VIDEO_HD)], "Bridge strike footage"),
        (
            _video_post(
                video=_VIDEO_SD,
                bitrate_info=[
                    {
                        "Bitrate": 400_000,
                        "CodecType": "h264",
                        "PlayAddr": {"UrlList": ["https://www.tiktok.com/redirect", _VIDEO_SD]},
                    },
                    {
                        "Bitrate": 1_200_000,
                        "CodecType": "h264",
                        "PlayAddr": {"UrlList": [_VIDEO_HD]},
                    },
                ],
            ),
            [("video", _VIDEO_HD)],
            "Bridge strike footage",
        ),
        (_PHOTO_POST, [("image", url) for url in _IMAGES], "Three angles"),
        (
            _video_post("https://tiktokcdn-eu.com.evil.example/a.mp4", desc=""),
            [],
            "",
        ),
    ],
)
def test_the_page_yields_date_text_and_served_media(
    item: dict[str, Any], media: list[tuple[str, str]], text: str
) -> None:
    result, _ = _chase({_POST: _ok(_page(item))})
    assert result.outcome == "chased" and result.post is not None
    assert (result.post.url, result.post.posted_at, result.post.text) == (
        _POST,
        "2026-03-04T13:20:00+00:00",
        text,
    )
    assert [(m.kind, m.remote_url) for m in result.post.media] == media
    assert all(m.origin == "quote" for m in result.post.media)


def test_a_short_link_reads_its_redirect_once() -> None:
    redirect = httpx.Response(302, headers={"Location": f"{_POST}?_t=abc&_r=1"})
    result, seen = _chase({_SHORT: lambda: redirect, _POST: _ok(_page(_video_post()))}, _SHORT)
    # The target as written, so the resolution matches it back to the declared link.
    assert result.post is not None and result.post.url == _SHORT
    assert seen == [_SHORT, _POST]


@pytest.mark.parametrize(
    "status,location",
    [
        (302, "https://evil.example/@someone/video/1"),  # off-site
        (302, f"https://tiktok.com.evil.example/@someone/video/{_ID}"),  # look-alike
        (302, "https://www.tiktok.com/login?redirect_url=x"),  # no post
        (302, f"/@someone/video/{_ID}"),  # relative
        (200, None),  # no redirect
    ],
)
def test_a_short_link_that_names_no_post_is_refused(status: int, location: str | None) -> None:
    headers = {"Location": location} if location else {}
    result, seen = _chase({_SHORT: lambda: httpx.Response(status, headers=headers)}, _SHORT)
    assert result.outcome == "not_accessible"
    assert seen == [_SHORT]


def test_a_throttled_page_is_retried_then_transient(retry_sleeps: list[float]) -> None:
    result, seen = _chase({_POST: lambda: httpx.Response(429)})
    assert result.outcome == "transient_failure"
    assert len(seen) == retry.ATTEMPTS
    assert retry_sleeps == list(retry.BACKOFF_S)


@pytest.mark.parametrize(
    "status,page",
    [
        (200, "<html><body>no state here</body></html>"),
        (200, '<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">{not json</script>'),
        (200, _page({})),  # empty itemStruct
        (200, _page(_video_post(), status_code=10204)),  # deleted or private
        (200, _page({"video": {}})),  # no date, no media
        (302, ""),  # a redirect to the login page
    ],
)
def test_an_unreadable_page_is_not_accessible(status: int, page: str) -> None:
    result, _ = _chase({_POST: lambda: httpx.Response(status, text=page)})
    assert result.outcome == "not_accessible"


def test_a_non_tiktok_link_is_no_target_and_never_fetched() -> None:
    result, seen = _chase({}, "https://example.com/video")
    assert result.outcome == "no_target"
    assert seen == []
