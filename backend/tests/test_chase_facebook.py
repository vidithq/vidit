"""Unit tests for the Facebook chaser (offline): URL gates, redirect resolution, and
RelayPreloader extraction across videos, reels, single/multi-photo posts, group posts and
standalone photo pages."""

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
    facebook_post_url,
    facebook_short_url,
    is_importable_link,
    is_trusted_media_url,
)

_CREATED = 1772630400  # 2026-03-04T13:20:00Z
_ISO = "2026-03-04T13:20:00+00:00"
_WATCH = "https://www.facebook.com/watch/?v=1720193052961298"
_VIDEO_CANON = "https://www.facebook.com/28brigade/videos/1720193052961298"
_REEL = "https://www.facebook.com/reel/1152582827384984"
_POST = "https://www.facebook.com/UkrainianSOF/posts/pfbid01Bhuj4gMeUMkfJstRsFE65Bj376"
_GROUP = "https://www.facebook.com/groups/newch.news/permalink/4258251871125025"
_PHOTO = "https://www.facebook.com/photo?fbid=713534218411935"
_SHARE_R = "https://www.facebook.com/share/r/1EVZM42Dg2"
_FB_WATCH = "https://fb.watch/FyzbuXC3fe/"

_MP4_HD = "https://video-cdg4-1.xx.fbcdn.net/v/t42/hd.mp4"
_MP4_SD = "https://video-cdg4-1.xx.fbcdn.net/v/t42/sd.mp4"
_IMG_1 = "https://scontent-cdg4-1.xx.fbcdn.net/v/t39/photo1.jpg"
_IMG_2 = "https://scontent-cdg4-2.xx.fbcdn.net/v/t39/photo2.jpg"


@pytest.mark.parametrize(
    "url,post_url,short_url",
    [
        (_WATCH, _WATCH, None),
        ("https://m.facebook.com/watch?v=1720193052961298&locale=en", _WATCH, None),
        (_REEL, _REEL, None),
        ("https://web.facebook.com/reel/1152582827384984/", _REEL, None),
        (f"{_VIDEO_CANON}/?locale=uk_UA", _VIDEO_CANON, None),
        (
            "https://www.facebook.com/100032847866186/videos/pcb.1822494388855472/1142585311473742",
            "https://www.facebook.com/100032847866186/videos/pcb.1822494388855472/1142585311473742",
            None,
        ),
        (f"{_POST}?rdid=abc", _POST, None),
        (
            "https://www.facebook.com/WIONews/posts/breaking-slug/1278465491059289/",
            "https://www.facebook.com/WIONews/posts/breaking-slug/1278465491059289",
            None,
        ),
        (_GROUP, _GROUP, None),
        (
            "https://www.facebook.com/photo.php?fbid=713534218411935&set=a.123",
            _PHOTO,
            None,
        ),
        (
            "https://www.facebook.com/tskhotnewstv/photos/d41d8cd9/1422817619414089/",
            "https://www.facebook.com/tskhotnewstv/photos/d41d8cd9/1422817619414089",
            None,
        ),
        (
            "https://facebook.com/permalink.php?story_fbid=pfbid01abc1234567890&id=61553206493995",
            "https://www.facebook.com/permalink.php?story_fbid=pfbid01abc1234567890&id=61553206493995",
            None,
        ),
        (_SHARE_R, None, _SHARE_R),
        (
            "https://www.facebook.com/share/p/192NJzEEku/",
            None,
            "https://www.facebook.com/share/p/192NJzEEku",
        ),
        (
            "https://www.facebook.com/share/19XN9VdpwP/",
            None,
            "https://www.facebook.com/share/19XN9VdpwP",
        ),
        (_FB_WATCH, None, _FB_WATCH),
        # Rejected shapes (SSRF / non-post)
        ("https://www.facebook.com/UkrainianSOF", None, None),
        ("https://www.facebook.com/login/posts/12345", None, None),
        ("https://www.facebook.com/plugins/posts/12345", None, None),
        ("https://www.facebook.com/watch/?v=notdigits", None, None),
        ("https://www.facebook.com/photo?fbid=notdigits", None, None),
        ("https://www.facebook.com/permalink.php?story_fbid=123", None, None),
        ("https://facebook.com.evil.example/reel/1152582827384984", None, None),
        ("https://user:pass@www.facebook.com/reel/1152582827384984", None, None),
        ("https://www.facebook.com:8443/reel/1152582827384984", None, None),
        ("https://www.facebook.com/a/../reel/1152582827384984", None, None),
        ("https://fb.watch/", None, None),
        ("https://fb.watch/a/b", None, None),
        ("not a url", None, None),
    ],
)
def test_the_url_gates(url: str, post_url: str | None, short_url: str | None) -> None:
    assert (facebook_post_url(url), facebook_short_url(url)) == (post_url, short_url)
    assert is_importable_link(url) is (post_url is not None or short_url is not None)


@pytest.mark.parametrize(
    "url,trusted",
    [
        (_MP4_HD, True),
        (_IMG_1, True),
        ("https://fbcdn.net.evil.example/v/hd.mp4", False),
        ("http://scontent-cdg4-1.xx.fbcdn.net/photo.jpg", False),
    ],
)
def test_facebook_media_host_gate(url: str, trusted: bool) -> None:
    assert is_trusted_media_url(url) is trusted


def _relay_html(*entries: tuple[str, dict[str, Any]]) -> str:
    scripts = []
    for qname, data in entries:
        payload = {
            "require": [
                [
                    "RelayPrefetchedStreamCache",
                    "next",
                    [],
                    [f"adp_{qname}RelayPreloader_abc123", {"__bbox": {"result": {"data": data}}}],
                ]
            ]
        }
        scripts.append(f'<script type="application/json" data-sjs>{json.dumps(payload)}</script>')
    return "<html><body>" + "".join(scripts) + "</body></html>"


Answer = Callable[[], httpx.Response]


def _ok(html_text: str) -> Answer:
    return lambda: httpx.Response(200, text=html_text)


def _chase(answers: dict[str, Answer], target: str) -> tuple[ChaseResult, list[str]]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return answers[str(request.url)]()

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return chase_post(target, client=client), seen


def test_watch_video_page_ignores_related_videos() -> None:
    page = _relay_html(
        (
            "CometVideoHomeNewPermalinkHeroUnitQuery",
            {
                "video": {
                    "story": {
                        "attachments": [
                            {
                                "media": {
                                    "videoDeliveryLegacyFields": {
                                        "browser_native_hd_url": _MP4_HD,
                                        "browser_native_sd_url": _MP4_SD,
                                    }
                                }
                            }
                        ]
                    }
                }
            },
        ),
        (
            "CometVideoHomeNewPermalinkHeroUnitQuery",
            {
                "publish_time": _CREATED,
                "creation_story": {"message": {"text": "Artillery strike near bridge"}},
            },
        ),
        # Sidebar / related videos must be ignored.
        (
            "CometVideoHomeLOEVideoPermalinkAuxiliaryRootQuery",
            {
                "node": {
                    "browser_native_hd_url": "https://video-cdg4-1.xx.fbcdn.net/v/t42/unrelated.mp4",
                    "creation_time": 1700000000,
                }
            },
        ),
    )
    result, _ = _chase({_VIDEO_CANON: _ok(page)}, _VIDEO_CANON)
    assert result.outcome == "chased" and result.post is not None
    assert (result.post.url, result.post.posted_at, result.post.text) == (
        _VIDEO_CANON,
        _ISO,
        "Artillery strike near bridge",
    )
    assert [(m.kind, m.remote_url) for m in result.post.media] == [("video", _MP4_HD)]


def test_reel_extracts_progressive_video_date_and_caption() -> None:
    page = _relay_html(
        (
            "FBReelsRootWithEntrypointQuery",
            {
                "video": {
                    "creation_story": {
                        "creation_time": _CREATED,
                        "message": {"text": "Walkthrough of the station"},
                        "short_form_video_context": {
                            "playback_video": {
                                "videoDeliveryResponseFragment": {
                                    "videoDeliveryResponseResult": {
                                        "progressive_urls": [
                                            {
                                                "progressive_url": _MP4_SD,
                                                "metadata": {"quality": "SD"},
                                            },
                                            {
                                                "progressive_url": _MP4_HD,
                                                "metadata": {"quality": "HD"},
                                            },
                                        ]
                                    }
                                }
                            }
                        },
                    }
                }
            },
        )
    )
    result, _ = _chase({_REEL: _ok(page)}, _REEL)
    assert result.outcome == "chased" and result.post is not None
    assert result.post.posted_at == _ISO
    assert result.post.text == "Walkthrough of the station"
    assert [(m.kind, m.remote_url) for m in result.post.media] == [("video", _MP4_HD)]


def test_single_post_extracts_multi_photo_subattachments() -> None:
    page = _relay_html(
        (
            "CometSinglePostDialogContentQuery",
            {
                "node_v2": {
                    "creation_time": _CREATED,
                    "comet_sections": {
                        "content": {
                            "story": {
                                "message": {"text": "Two photos from the site"},
                                "attachments": [
                                    {
                                        "styles": {
                                            "attachment": {
                                                "all_subattachments": {
                                                    "nodes": [
                                                        {"media": {"image": {"uri": _IMG_1}}},
                                                        {"media": {"image": {"uri": _IMG_2}}},
                                                        # Untrusted host dropped
                                                        {
                                                            "media": {
                                                                "image": {
                                                                    "uri": "https://evil.example/x.jpg"
                                                                }
                                                            }
                                                        },
                                                    ]
                                                }
                                            }
                                        }
                                    }
                                ],
                            }
                        }
                    },
                }
            },
        )
    )
    result, _ = _chase({_POST: _ok(page)}, _POST)
    assert result.outcome == "chased" and result.post is not None
    assert (result.post.posted_at, result.post.text) == (_ISO, "Two photos from the site")
    assert [(m.kind, m.remote_url) for m in result.post.media] == [
        ("image", _IMG_1),
        ("image", _IMG_2),
    ]


def test_group_post_with_deferred_video_chunk() -> None:
    page = _relay_html(
        (
            "GroupsCometLoggedOutPermalinkQuery",
            {
                "node_v2": {
                    "creation_time": _CREATED,
                    "comet_sections": {
                        "content": {
                            "story": {
                                "message": {"text": "Group clip"},
                                "attachments": [
                                    {
                                        "styles": {
                                            "attachment": {
                                                "media": {"__typename": "Video", "id": "999888"}
                                            }
                                        }
                                    }
                                ],
                            }
                        }
                    },
                }
            },
        ),
        (
            "GroupsCometLoggedOutPermalinkQuery",
            {
                "video": {
                    "id": "999888",
                    "videoDeliveryLegacyFields": {"browser_native_sd_url": _MP4_SD},
                }
            },
        ),
    )
    result, _ = _chase({_GROUP: _ok(page)}, _GROUP)
    assert result.outcome == "chased" and result.post is not None
    assert [(m.kind, m.remote_url) for m in result.post.media] == [("video", _MP4_SD)]


def test_standalone_photo_page() -> None:
    page = _relay_html(
        (
            "CometPhotoRootContentQuery",
            {"currMedia": {"__typename": "Photo", "image": {"uri": _IMG_1}}},
        ),
        (
            "CometPhotoRootContentQuery",
            {"__isMedia": "Photo", "created_time": _CREATED, "message": {"text": "Tower view"}},
        ),
    )
    result, _ = _chase({_PHOTO: _ok(page)}, _PHOTO)
    assert result.outcome == "chased" and result.post is not None
    assert (result.post.posted_at, result.post.text) == (_ISO, "Tower view")
    assert [(m.kind, m.remote_url) for m in result.post.media] == [("image", _IMG_1)]


def test_short_link_follows_allowlisted_hops_and_keeps_original_target() -> None:
    page = _relay_html(
        (
            "CometVideoHomeNewPermalinkHeroUnitQuery",
            {
                "publish_time": _CREATED,
                "video": {
                    "story": {
                        "attachments": [
                            {
                                "media": {
                                    "videoDeliveryLegacyFields": {"browser_native_hd_url": _MP4_HD}
                                }
                            }
                        ]
                    }
                },
            },
        )
    )
    result, seen = _chase(
        {
            _FB_WATCH: lambda: httpx.Response(302, headers={"Location": _WATCH + "&ref=sharing"}),
            _WATCH: lambda: httpx.Response(302, headers={"Location": _VIDEO_CANON + "/"}),
            _VIDEO_CANON: _ok(page),
        },
        _FB_WATCH,
    )
    assert result.outcome == "chased" and result.post is not None
    assert result.post.url == _FB_WATCH
    assert seen == [_FB_WATCH, _WATCH, _VIDEO_CANON]


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.example/reel/123",
        "https://www.facebook.com/login/?next=https://www.facebook.com/reel/123",
        "/reel/123",
    ],
)
def test_redirect_to_non_post_is_refused(location: str) -> None:
    result, seen = _chase(
        {_SHARE_R: lambda: httpx.Response(302, headers={"Location": location})},
        _SHARE_R,
    )
    assert result.outcome == "not_accessible"
    assert seen == [_SHARE_R]


def test_cold_login_shell_retries_once() -> None:
    cold_shell = _relay_html(("useCometLogInFormQuery", {"login_data": {}}))
    warm_page = _relay_html(
        (
            "CometSinglePostDialogContentQuery",
            {
                "node_v2": {
                    "creation_time": _CREATED,
                    "attachments": [
                        {"styles": {"attachment": {"media": {"photo_image": {"uri": _IMG_1}}}}}
                    ],
                }
            },
        )
    )
    calls = 0

    def answer() -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, text=cold_shell if calls == 1 else warm_page)

    result, seen = _chase({_POST: answer}, _POST)
    assert result.outcome == "chased" and result.post is not None
    assert len(seen) == 2


def test_video_media_viewer_page() -> None:
    pcb_url = (
        "https://www.facebook.com/100032847866186/videos/pcb.1822494388855472/1142585311473742"
    )
    page = _relay_html(
        (
            "CometVideoRootMediaViewerQuery",
            {
                "mediaset": {
                    "currMedia": {
                        "videoDeliveryLegacyFields": {"browser_native_hd_url": _MP4_HD},
                    }
                }
            },
        ),
        (
            "CometVideoRootMediaViewerQuery",
            {
                "__isMedia": "Video",
                "message": {"text": "Album video clip"},
                "creation_story": {"creation_time": _CREATED},
            },
        ),
    )
    result, _ = _chase({pcb_url: _ok(page)}, pcb_url)
    assert result.outcome == "chased" and result.post is not None
    assert (result.post.posted_at, result.post.text) == (_ISO, "Album video clip")
    assert [(m.kind, m.remote_url) for m in result.post.media] == [("video", _MP4_HD)]


def test_throttled_facebook_is_retried_then_transient(retry_sleeps: list[float]) -> None:
    result, seen = _chase({_REEL: lambda: httpx.Response(429)}, _REEL)
    assert result.outcome == "transient_failure"
    assert len(seen) == retry.ATTEMPTS
    assert retry_sleeps == list(retry.BACKOFF_S)
