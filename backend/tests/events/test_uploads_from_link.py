"""``POST /uploads/from-link``: a post link's file, staged as ``POST /uploads`` stages a picked one.

Offline: every upstream answers through one ``httpx.MockTransport`` handler routed by host.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest

import app.services.tweet_ingest.archive as archive_mod
from app.config import settings
from app.models.upload import Upload
from app.services import uploads as uploads_service
from tests._fixtures import (
    TINY_JPEG,
    TINY_MP4,
    stored_path,
    x_api_problem,
    x_photo,
    x_post_response,
    x_video,
)
from tests.conftest import login_as
from tests.events._helpers import (
    client,
    source_spec,
    sources_field,
    stage_file,
    staged_proof,
)

Handler = Callable[[httpx.Request], httpx.Response]

_X_API = "api.x.com"
_STATUS_URL = "https://x.com/someone/status/1790000000000000000"
_TELEGRAM_URL = "https://t.me/somechannel/12345"
_TIKTOK_ID = "7400000000000000001"
_TIKTOK_URL = f"https://www.tiktok.com/@someone/video/{_TIKTOK_ID}"
_FACEBOOK_URL = "https://www.facebook.com/reel/1152582827384984"
_CDN_HOSTS = (
    "pbs.twimg.com",
    "video.twimg.com",
    "cdn4.cdn-telegram.org",
    "v16-webapp-prime.tiktok.com",
    "video-cdg4-1.xx.fbcdn.net",
)

_PHOTO = x_photo("https://pbs.twimg.com/media/strike.jpg")
_VIDEO = x_video("https://video.twimg.com/vid/strike.mp4")


def _answer(status: int = 200, **kwargs) -> Handler:
    return lambda _request: httpx.Response(status, **kwargs)


def _x_post(*media: dict[str, object]) -> Handler:
    return _answer(
        json=x_post_response(
            "1790000000000000000",
            "someone",
            "footage",
            created_at="2026-03-04T13:20:00.000Z",
            media=media,
        )
    )


def _telegram(media_html: str, *, posted_at: str | None = "2026-03-04T13:20:00+00:00") -> Handler:
    time_html = f'<time datetime="{posted_at}"></time>' if posted_at is not None else ""
    return _answer(text=f'<div class="tgme_widget_message">{media_html}{time_html}</div>')


_TELEGRAM_VIDEO_HTML = '<video src="https://cdn4.cdn-telegram.org/file/video1.mp4"></video>'
_TELEGRAM_VIDEO = _telegram(_TELEGRAM_VIDEO_HTML)
_TELEGRAM_VIDEO_OFFSET = _telegram(_TELEGRAM_VIDEO_HTML, posted_at="2026-03-04T15:20:00+02:00")
_TELEGRAM_VIDEO_UNDATED = _telegram(_TELEGRAM_VIDEO_HTML, posted_at=None)
_TELEGRAM_SENSITIVE = _telegram(
    '<div class="message_media_not_supported">Please open Telegram to view this post</div>'
)


def _tiktok() -> Handler:
    payload = {
        "__DEFAULT_SCOPE__": {
            "webapp.video-detail": {
                "statusCode": 0,
                "itemInfo": {
                    "itemStruct": {
                        "id": _TIKTOK_ID,
                        "createTime": "1772630400",
                        "desc": "TikTok caption",
                        "video": {
                            "playAddr": f"https://v16-webapp-prime.tiktok.com/v/{_TIKTOK_ID}.mp4"
                        },
                    }
                },
            }
        }
    }
    return _answer(
        text=f'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__">{json.dumps(payload)}</script>'
    )


def _facebook() -> Handler:
    payload = {
        "require": [
            [
                "RelayPrefetchedStreamCache",
                "next",
                [],
                [
                    "adp_FBReelsRootWithEntrypointQueryRelayPreloader_test",
                    {
                        "__bbox": {
                            "result": {
                                "data": {
                                    "video": {
                                        "creation_story": {
                                            "creation_time": 1772630400,
                                            "message": {"text": "Facebook caption"},
                                            "short_form_video_context": {
                                                "playback_video": {
                                                    "videoDeliveryLegacyFields": {
                                                        "browser_native_hd_url": (
                                                            "https://video-cdg4-1.xx.fbcdn.net/v/reel.mp4"
                                                        )
                                                    }
                                                }
                                            },
                                        }
                                    }
                                }
                            }
                        }
                    },
                ],
            ]
        ]
    }
    return _answer(text=f'<script type="application/json" data-sjs>{json.dumps(payload)}</script>')


def _cdn(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=TINY_MP4 if request.url.path.endswith(".mp4") else TINY_JPEG)


@pytest.fixture
def upstream(monkeypatch) -> Iterator[SimpleNamespace]:
    """Route every outgoing fetch by host to ``routes``; any other host fails the test."""
    routes: dict[str, Handler] = dict.fromkeys(_CDN_HOSTS, _cdn)
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        route = routes.get(request.url.host)
        if route is None:
            raise AssertionError(f"unexpected fetch of {request.url}")
        return route(request)

    transport = httpx.MockTransport(handler)
    real_sync = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **_kw: real_sync(transport=transport))
    return SimpleNamespace(routes=routes, seen=seen)


def _import(user, url: str, **extra) -> httpx.Response:
    return client.post(
        "/api/v1/uploads/from-link", headers=login_as(client, user), json={"url": url, **extra}
    )


def test_an_x_post_file_is_staged_like_an_upload_and_taken_by_the_event_write(
    upstream, author, conflict
):
    upstream.routes[_X_API] = _x_post(_PHOTO)
    response = _import(author, _STATUS_URL)
    assert response.status_code == 201, response.text
    staged = response.json()
    assert staged["kind"] == "image" and staged["post_media"] == ["image"]
    assert staged["original_filename"] is None
    key = staged["storage_url"].split("/local-storage/", 1)[1]
    assert stored_path(key).exists()
    # A source image gets its derivatives, as one uploaded through the form.
    assert stored_path(key.replace(".jpg", "_thumb.jpg")).exists()

    response = client.post(
        "/api/v1/events",
        headers=login_as(client, author),
        json={
            "title": "Strike",
            "lat": 48.5,
            "lng": 34.5,
            "occurred_date": "2026-05-01",
            "proof": staged_proof(author),
            "conflict_ids": [str(conflict.id)],
            "sources": sources_field(source_spec(_STATUS_URL, upload_id=staged["id"])),
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["sources"][0]["media"]["storage_url"] == staged["storage_url"]


@pytest.mark.parametrize(
    "host,route,url,index,kind,post_media,posted_at",
    [
        ("t.me", _TELEGRAM_VIDEO, _TELEGRAM_URL, 0, "video", ["video"], "2026-03-04T13:20:00Z"),
        (
            "t.me",
            _TELEGRAM_VIDEO_OFFSET,
            _TELEGRAM_URL,
            0,
            "video",
            ["video"],
            "2026-03-04T13:20:00Z",
        ),
        ("t.me", _TELEGRAM_VIDEO_UNDATED, _TELEGRAM_URL, 0, "video", ["video"], None),
        ("www.tiktok.com", _tiktok(), _TIKTOK_URL, 0, "video", ["video"], "2026-03-04T13:20:00Z"),
        (
            "www.facebook.com",
            _facebook(),
            _FACEBOOK_URL,
            0,
            "video",
            ["video"],
            "2026-03-04T13:20:00Z",
        ),
        (
            _X_API,
            _x_post(_PHOTO, _VIDEO),
            _STATUS_URL,
            1,
            "video",
            ["image", "video"],
            "2024-05-13T12:43:51Z",
        ),
    ],
    ids=["telegram", "telegram-offset", "telegram-undated", "tiktok", "facebook", "x-index"],
)
def test_the_file_at_the_index_is_staged(
    db, upstream, author, host, route, url, index, kind, post_media, posted_at
):
    upstream.routes[host] = route
    response = _import(author, url, index=index)
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["kind"], body["post_media"], body["posted_at"]) == (kind, post_media, posted_at)
    row = db.get(Upload, uuid.UUID(body["id"]))
    assert row.source_url == url
    assert row.source_posted_at == (datetime.fromisoformat(posted_at) if posted_at else None)
    assert "pbs.twimg.com" not in upstream.seen


_X_PHOTO = {_X_API: _x_post(_PHOTO)}
_TG_VIDEO = {"t.me": _TELEGRAM_VIDEO}
_TG_CDN = "cdn4.cdn-telegram.org"


@pytest.mark.parametrize(
    "url,routes,index,status,code",
    [
        (_STATUS_URL, _X_PHOTO, 1, 404, "link_has_no_file"),
        (_TELEGRAM_URL, {"t.me": _TELEGRAM_SENSITIVE}, 0, 404, "link_has_no_file"),
        (
            _STATUS_URL,
            {_X_API: _answer(json=x_api_problem("1790000000000000000"))},
            0,
            404,
            "link_not_accessible",
        ),
        (_STATUS_URL, {**_X_PHOTO, "pbs.twimg.com": _answer(403)}, 0, 404, "link_not_accessible"),
        (_STATUS_URL, {_X_API: _answer(429, json={})}, 0, 503, "upstream_busy"),
        (_TELEGRAM_URL, {**_TG_VIDEO, _TG_CDN: _answer(503)}, 0, 503, "upstream_busy"),
    ],
)
def test_a_post_whose_file_cannot_be_staged_is_refused(
    upstream, author, url, routes, index, status, code
):
    upstream.routes.update(routes)
    response = _import(author, url, index=index)
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/video.mp4",
        "https://t.me/c/1234567890/42",
        "http://169.254.169.254/latest/meta-data",
        "https://x.com/someone",
    ],
)
def test_an_unsupported_link_is_refused_without_a_fetch(upstream, author, url):
    response = _import(author, url)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "unsupported_link"
    assert upstream.seen == []


@pytest.mark.parametrize(
    "target,attr,value",
    [(settings, "max_image_size", len(TINY_JPEG) - 1), (archive_mod, "MEDIA_FETCH_MAX_BYTES", 8)],
    ids=["upload-limit", "fetch-cap"],
)
def test_a_file_over_a_size_limit_is_refused(upstream, author, monkeypatch, target, attr, value):
    monkeypatch.setattr(target, attr, value)
    upstream.routes.update(_X_PHOTO)
    response = _import(author, _STATUS_URL)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_file"


def test_the_staged_file_cap_holds_before_any_fetch(upstream, author, monkeypatch):
    monkeypatch.setattr(uploads_service, "MAX_PENDING_UPLOADS_PER_USER", 1)
    stage_file(author)
    response = _import(author, _STATUS_URL)
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "too_many_uploads"
    assert upstream.seen == []


# ── Text of the posts the post names ──────────────────────────────────────

_POST_ID = "1790000000000000000"
_QUOTED_ID = "1780000000000000001"
_QUOTED_URL = f"https://x.com/origin/status/{_QUOTED_ID}"
_TELEGRAM_TEXT = _telegram(
    '<div class="tgme_widget_message_text js-message_text">Fire north of Smallville</div>'
)


def _x_posts(**posts: dict[str, object]) -> Handler:
    """The X API answering each post by the id the request names."""
    return lambda request: httpx.Response(200, json=posts[f"p{request.url.params['ids']}"])


def _naming_post(*links: str) -> dict[str, object]:
    """A photo post that quotes ``_QUOTED_URL`` and links ``links``."""
    tokens = [f"https://t.co/l{index}" for index in range(len(links))]
    return x_post_response(
        _POST_ID,
        "someone",
        " ".join(["Explosions overnight.", *tokens, "https://t.co/quoted"]),
        quoted_url=_QUOTED_URL,
        links=[{"url": t, "expanded_url": u} for t, u in zip(tokens, links, strict=True)],
        media=[_PHOTO],
    )


_QUOTED_POST = x_post_response(_QUOTED_ID, "origin", "Blast at the plant in Smallville.")


def test_the_post_text_holds_the_posts_the_post_names_when_asked(upstream, author):
    upstream.routes[_X_API] = _x_posts(
        **{f"p{_POST_ID}": _naming_post(_TELEGRAM_URL), f"p{_QUOTED_ID}": _QUOTED_POST}
    )
    upstream.routes["t.me"] = _TELEGRAM_TEXT
    response = _import(author, _STATUS_URL, named_posts=True)
    assert response.status_code == 201, response.text
    assert response.json()["post_text"] == (
        f"Explosions overnight. {_TELEGRAM_URL} {_QUOTED_URL}\n\n"
        "Quoted post: Blast at the plant in Smallville.\n\n"
        "Linked post: Fire north of Smallville"
    )
    # The quoted post is read once, although X also lists its permalink among the links.
    assert upstream.seen.count(_X_API) == 2


def test_the_named_posts_are_not_read_unless_asked(upstream, author):
    upstream.routes[_X_API] = _x_posts(**{f"p{_POST_ID}": _naming_post(_TELEGRAM_URL)})
    response = _import(author, _STATUS_URL)
    assert response.status_code == 201, response.text
    assert response.json()["post_text"] == f"Explosions overnight. {_TELEGRAM_URL} {_QUOTED_URL}"
    assert upstream.seen.count(_X_API) == 1 and "t.me" not in upstream.seen


def test_a_named_post_that_cannot_be_read_is_skipped(upstream, author):
    upstream.routes[_X_API] = _x_posts(
        **{f"p{_POST_ID}": _naming_post(), f"p{_QUOTED_ID}": x_api_problem(_QUOTED_ID)}
    )
    response = _import(author, _STATUS_URL, named_posts=True)
    assert response.status_code == 201, response.text
    assert response.json()["post_text"] == f"Explosions overnight. {_QUOTED_URL}"


def test_only_the_first_two_links_are_read_after_the_quote(upstream, author):
    linked = [f"https://x.com/other/status/177000000000000000{index}" for index in range(3)]
    posts = {
        f"p{url.rsplit('/', 1)[-1]}": x_post_response(url.rsplit("/", 1)[-1], "other", f"Text {i}")
        for i, url in enumerate(linked)
    }
    upstream.routes[_X_API] = _x_posts(
        **{f"p{_POST_ID}": _naming_post(*linked), f"p{_QUOTED_ID}": _QUOTED_POST, **posts}
    )
    response = _import(author, _STATUS_URL, named_posts=True)
    assert response.status_code == 201, response.text
    text = response.json()["post_text"]
    assert "Linked post: Text 0" in text and "Linked post: Text 1" in text
    assert "Text 2" not in text
