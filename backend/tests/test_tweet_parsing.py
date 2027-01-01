"""Unit tests for the pure text and URL bricks, plus the X API post read.

Route-level integration lives in ``tests/events/test_import.py``.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import httpx
import pytest

from app.config import settings
from app.services.tweet_ingest import (
    InvalidTweetUrl,
    TweetFetchFailed,
    TweetNotAccessible,
    TweetUpstreamBusy,
    clean_proof_text,
    derive_title,
    is_trusted_media_url,
    normalise_tweet_url,
    x_post,
)
from app.services.tweet_ingest.extract import scan_coords
from app.services.tweet_ingest.urls import (
    assist_post_url,
    canonical_tweet_url,
    is_importable_link,
    x_status_handle,
    x_status_id,
)
from tests._fixtures import NOT_AUTHORIZED_PROBLEM, NOT_FOUND_PROBLEM, x_api_problem


@pytest.mark.parametrize(
    "raw,canonical,handle,tweet_id",
    [
        (
            "https://x.com/handle/status/1234567890",
            "https://x.com/handle/status/1234567890",
            "handle",
            "1234567890",
        ),
        (
            "https://twitter.com/handle/status/1234567890",
            "https://x.com/handle/status/1234567890",
            "handle",
            "1234567890",
        ),
        (
            "https://www.twitter.com/handle/status/1234567890?s=20&t=ignored#section",
            "https://x.com/handle/status/1234567890",
            "handle",
            "1234567890",
        ),
        (
            "  https://x.com/handle/status/1234567890  ",
            "https://x.com/handle/status/1234567890",
            "handle",
            "1234567890",
        ),
        (
            "https://x.com/i/web/status/1234567890",
            "https://x.com/i/web/status/1234567890",
            "i",
            "1234567890",
        ),
    ],
)
def test_normalise_accepts_valid_tweet_urls(raw, canonical, handle, tweet_id):
    n = normalise_tweet_url(raw)
    assert n.handle == handle
    assert n.tweet_id == tweet_id
    # Every spelling of one post round-trips to the same canonical URL.
    assert canonical_tweet_url(n.tweet_id, n.handle) == canonical


@pytest.mark.parametrize(
    "raw",
    [
        "https://example.com",
        "https://x.com/handle",  # profile, no status
        "https://x.com/handle/status/",  # no id
        "https://x.com/handle/status/notanumber",
        "https://x.com/lists/foo",
        "https://x.com/search?q=ukraine",
        "https://facebook.com/handle/status/123456",
        "ftp://x.com/handle/status/123456",
        "not a url",
        "",
    ],
)
def test_normalise_rejects_non_tweet_urls(raw):
    with pytest.raises(InvalidTweetUrl):
        normalise_tweet_url(raw)


@pytest.mark.parametrize(
    ("url", "expected_id", "expected_handle"),
    [
        ("https://x.com/jack/status/20", "20", "jack"),
        ("https://x.com/i/web/status/456", "456", None),
        ("https://twitter.com/Handle/STATUS/12345/photo/1", "12345", "Handle"),
        ("https://x.com/search?q=https://x.com/foo/status/123456", None, None),
        ("ftp://x.com/handle/status/123456", None, None),
        ("https://x.com/handle/status/123abc", None, None),
        ("https://x.com/handle/status/\u0661\u0662\u0663\u0664\u0665", None, None),
        ("https://x.com/a/b/status/123456", None, None),
    ],
)
def test_x_status_helpers_agree(url, expected_id, expected_handle):
    assert x_status_id(url) == expected_id
    assert x_status_handle(url) == expected_handle
    assert is_importable_link(url) is (expected_id is not None)
    if expected_id is None:
        with pytest.raises(InvalidTweetUrl):
            normalise_tweet_url(url)
    else:
        parsed = normalise_tweet_url(url)
        assert parsed.tweet_id == expected_id
        assert parsed.handle == (expected_handle if expected_handle is not None else "i")


_DMS_48 = (48 + 45 / 3600, 37 + 48 / 60 + 8 / 3600)
_DMS_12 = (12 + 30 / 60 + 30 / 3600, 98 + 15 / 60 + 15 / 3600)


@pytest.mark.parametrize(
    ("text", "lat", "lng"),
    [
        pytest.param(
            "Strike at 48.012345, 37.802411 in Donetsk", 48.012345, 37.802411, id="decimal"
        ),
        pytest.param("Position -33.918861, 18.423300", -33.918861, 18.4233, id="decimal-negative"),
        # The trailing '.' is punctuation, not a longer dotted number.
        pytest.param(
            "POV from approx 48.592153, 38.00248.", 48.592153, 38.00248, id="sentence-end"
        ),
        pytest.param("Grid 48.621451°  38.041689° confirmed", 48.621451, 38.041689, id="degrees"),
        pytest.param("Coordinates 48°00'45\"N 37°48'08\"E in the report.", *_DMS_48, id="dms"),
        pytest.param(
            "Position 33°55'07\"S 18°25'24\"W",
            -(33 + 55 / 60 + 7 / 3600),
            -(18 + 25 / 60 + 24 / 3600),
            id="dms-south-west",
        ),
        # Google Earth emits U+2032 / U+2033, not ASCII quotes.
        pytest.param("Geolocated 12°30′30″N 98°15′15″E", *_DMS_12, id="dms-primes"),
        # Real archives put U+202F before the hemisphere letter.
        pytest.param("12°30′30″\u202fN 98°15′15″\u202fE", *_DMS_12, id="dms-narrow-space"),
        pytest.param(
            "See https://www.google.com/maps/place/X/@48.012345,37.802411,15z for details",
            48.012345,
            37.802411,
            id="maps-url",
        ),
        pytest.param("Hit confirmed 33.123°N 35.456°E overnight", 33.123, 35.456, id="hemi-suffix"),
        pytest.param("Coordinates: 33.123N, 35.456E", 33.123, 35.456, id="hemi-comma"),
        pytest.param("Location N33.123 E35.456 per the report", 33.123, 35.456, id="hemi-prefix"),
        pytest.param("Grid 33.123° N / 35.456° E", 33.123, 35.456, id="hemi-slash"),
        pytest.param("Position 33.918861S 18.423300W", -33.918861, -18.4233, id="hemi-south-west"),
        # The hemisphere letter is the discriminator, so one decimal suffices.
        pytest.param("33.1°N 35.5°E", 33.1, 35.5, id="hemi-one-decimal"),
        pytest.param(
            "Decimal: 48.012345, 37.802411\n"
            "Maps: https://www.google.com/maps/@48.012345,37.802411,15z\n",
            48.012345,
            37.802411,
            id="deduped-across-extractors",
        ),
    ],
)
def test_scan_coords_reads_one_pair(text, lat, lng):
    [coords] = scan_coords(text).coords
    assert coords.lat == pytest.approx(lat)
    assert coords.lng == pytest.approx(lng)


@pytest.mark.parametrize(
    "text",
    [
        # The `.\d{3,}` floor rules out dates, versions and counts.
        pytest.param("Today is 2025-11-12 and version 1.2.3", id="date-and-version"),
        pytest.param("1.5k retweets, 200 likes", id="counts"),
        pytest.param("Reading: 200.123456, 50.123456", id="out-of-bounds"),
        pytest.param("ratio 48.012345, 37.802411.5 here", id="longer-dotted-number"),
        pytest.param("range 5.5° 10.2° today", id="degrees-under-three-decimals"),
        pytest.param("Temperature 48° in Donetsk yesterday", id="bare-degree"),
        pytest.param("Tagging @user1 @user2 for visibility", id="mentions"),
        pytest.param("vitamin N12.5 area E34.6 batteries", id="hemi-not-adjacent"),
        pytest.param("heading 48.5N then onward", id="hemi-lone-latitude"),
        pytest.param("233.5N 999.9E", id="hemi-out-of-bounds"),
        # Known limitation: latitude (N/S) must come first.
        pytest.param("35.5°E 33.1°N", id="hemi-longitude-first"),
        pytest.param("48.012345,\n37.802411", id="decimal-across-lines"),
        pytest.param("48.5N\n35.5E", id="hemi-across-lines"),
        pytest.param("12°30′30″N\n98°15′15″E", id="dms-across-lines"),
    ],
)
def test_scan_coords_reads_no_pair(text):
    assert scan_coords(text).coords == []


def test_every_regex_digit_parses():
    # ``scan_coords`` converts its groups unguarded: every character ``\d`` matches must read.
    digits = re.findall(r"\d", "".join(map(chr, range(sys.maxunicode + 1))))
    assert len(digits) > 10
    for digit in digits:
        assert int(digit * 2) == int(digit) * 11
        assert float(f"{digit}.{digit * 3}") == pytest.approx(int(digit) * 1.111)


def test_unicode_digits_read_as_a_coordinate():
    pair, dms = scan_coords("٤٨.٠١٢٣٤٥, ٣٧.٨٠٢٤١١ and ٤٨°٠٠'٤٥\"N ٣٧°٤٨'٠٨\"W").coords
    assert (pair.lat, pair.lng) == pytest.approx((48.012345, 37.802411))
    assert (dms.lat, dms.lng) == pytest.approx((48.0125, -(37 + 48 / 60 + 8 / 3600)))


# Sanitized posts whose text holds the coordinate, or none for a coordinate-free post.
_GOLDEN = json.loads((Path(__file__).parent / "typology" / "fixtures.json").read_text("utf-8"))


@pytest.mark.parametrize("fixture", _GOLDEN, ids=lambda fixture: fixture["typology"])
def test_golden_fixture_still_parses(fixture: dict) -> None:
    text = fixture["op_text"] + (
        "\n" + fixture["quoted_text"] if fixture.get("quoted_text") else ""
    )
    coords = scan_coords(text).coords
    expected = fixture.get("expected_coord")
    if expected is None:
        assert coords == [], f"expected no coordinate, parser invented {coords}"
    else:
        assert any(
            c.lat == pytest.approx(expected["lat"], abs=1e-4)
            and c.lng == pytest.approx(expected["lng"], abs=1e-4)
            for c in coords
        ), f"parsed {coords} != expected {expected}"


def test_title_first_non_empty_line():
    assert derive_title("Strike on ammunition depot, Donetsk\n\nMore details below") == (
        "Strike on ammunition depot, Donetsk"
    )


def test_title_keeps_hashtags_and_inline_urls():
    # Taken verbatim: a line is skipped only when it is nothing but coordinates and links.
    text = "Strike on depot https://example.com #ukraine #war"
    assert derive_title(text) == text


def test_title_skips_a_url_only_line():
    assert derive_title("https://example.com") == ""
    assert derive_title("https://example.com\nStrike on depot") == "Strike on depot"
    assert derive_title("") == ""


def test_title_truncates_long_input_on_word_boundary():
    text = "This is a really long title " * 20
    out = derive_title(text)
    assert len(out) <= 120
    # The cut lands on a word boundary, never mid-token like "titl".
    last_word = out.rsplit(" ", 1)[-1]
    assert text.split().count(last_word) > 0, (
        f"truncated title ends on partial token {last_word!r}; full output: {out!r}"
    )


def test_title_hard_cuts_unbroken_token():
    text = "a" * 200
    out = derive_title(text)
    assert len(out) <= 120


@pytest.mark.parametrize(
    "raw",
    [
        "1. Strike near the depot",
        "- Strike near the depot",
        "• Strike near the depot",
    ],
)
def test_title_keeps_a_leading_list_marker(raw):
    assert derive_title(raw) == raw


def test_title_keeps_a_coordinate_inside_prose():
    line = "Strike on depot 48.012345, 37.802411"
    assert derive_title(line) == line


def test_title_skips_coordinate_only_first_line():
    assert derive_title("48.012345, 37.802411\nStrike on the depot") == "Strike on the depot"


def test_title_empty_when_only_coordinates():
    assert derive_title("48.012345, 37.802411") == ""


def test_title_skips_every_coordinate_spelling_alone_on_its_line():
    for line in ("48.012345, 37.802411", "33.1°N 35.5°E", "48°00'45\"N 37°48'08\"E"):
        assert derive_title(f"{line}\nDepot strike") == "Depot strike"


@pytest.mark.parametrize(
    "line",
    [
        # Coordinate plus its maps link, the commonest pairing.
        "48.012345, 37.802411 https://www.google.com/maps/@48.012345,37.802411,15z",
        "48.012345, 37.802411 - https://t.co/abc123",
        "48.012345, 37.802411 | 50.450100, 30.523400",
        "1. 48.012345, 37.802411",
        # Several links alone: how X appends its media wrapper.
        "https://example.com https://t.co/abc123",
    ],
)
def test_title_skips_a_line_of_coordinates_and_links(line):
    # Neither a coordinate nor a link is text, whatever punctuation or marker surrounds them.
    assert derive_title(f"{line}\nDepot strike") == "Depot strike"


def test_title_keeps_a_line_pairing_a_coordinate_with_words():
    # One word beyond the coordinate and the link makes it the title.
    line = "48.012345, 37.802411 depot https://t.co/abc123"
    assert derive_title(line) == line


def test_title_empty_when_every_line_is_coordinates_and_links():
    text = "48.012345, 37.802411\nhttps://t.co/abc123\n50.450100, 30.523400 https://example.com"
    assert derive_title(text) == ""


def test_title_collapses_whitespace():
    assert derive_title("  Strike   on  the depot  ") == "Strike on the depot"


def test_clean_proof_keeps_the_text_and_drops_the_media_wrapper():
    # Only attached-media wrappers go; coordinate lines and list markers stay.
    raw = (
        "1. Strike on the depot 48.012345, 37.802411\n"
        "Footage via https://t.co/abc123\n"
        "- second angle 33.1°N 35.5°E"
    )
    assert clean_proof_text(raw) == (
        "1. Strike on the depot 48.012345, 37.802411\nFootage via\n- second angle 33.1°N 35.5°E"
    )


def test_clean_proof_drops_lines_emptied_by_removal():
    raw = "48.012345, 37.802411\nReal narrative here\nhttps://t.co/xyz"
    assert clean_proof_text(raw) == "48.012345, 37.802411\nReal narrative here"


def test_clean_proof_collapses_internal_whitespace():
    raw = "Strike    on     the   depot"
    assert clean_proof_text(raw) == "Strike on the depot"


def test_clean_proof_empty_input():
    assert clean_proof_text("") == ""
    assert clean_proof_text("\n\nhttps://t.co/x") == ""


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://pbs.twimg.com/media/foo.jpg", True),
        ("https://video.twimg.com/ext_tw_video/123.mp4", True),
        ("https://PBS.twimg.com/MEDIA/foo.jpg", True),  # case-insensitive host
        ("http://pbs.twimg.com/media/foo.jpg", False),  # http rejected
        ("https://evil.com/media/foo.jpg", False),
        ("https://pbs.twimg.com.evil.com/media/foo.jpg", False),
        ("not a url at all", False),
        # Telegram CDN: apex, shard subdomains and telesco.pe, https only.
        ("https://cdn-telegram.org/file/x.jpg", True),
        ("https://cdn4.cdn-telegram.org/file/x.jpg", True),
        ("https://CDN4.CDN-TELEGRAM.ORG/file/x.jpg", True),  # case-insensitive
        ("https://telesco.pe/file/x.mp4", True),
        ("http://cdn4.cdn-telegram.org/file/x.jpg", False),  # http rejected
        # Look-alikes a substring check would admit.
        ("https://evil-cdn-telegram.org/file/x.jpg", False),
        ("https://cdn-telegram.org.evil.com/file/x.jpg", False),
        ("https://telesco.pe.evil.com/file/x.mp4", False),
        ("https://nottelesco.pe/file/x.mp4", False),
    ],
)
def test_is_trusted_media_url(url, expected):
    assert is_trusted_media_url(url) is expected


_POST_ID = "1657834636792287232"
_AUTHOR_ID = "4400000000000000001"

# The shape of a lookup response as the X API serves it: a long self-reply quoting a post,
# with a photo and a video. The values are synthetic.
_LOOKUP = {
    "data": [
        {
            "id": _POST_ID,
            "author_id": _AUTHOR_ID,
            "in_reply_to_user_id": _AUTHOR_ID,
            "created_at": "2026-03-04T13:20:00.000Z",
            "edit_history_tweet_ids": [_POST_ID],
            "text": "@analyst Strike on the depot, cut at 280 characters… https://t.co/media1",
            "note_tweet": {
                "text": "@analyst Strike on the depot 48.012345, 37.802411 https://t.co/tg1",
                "entities": {
                    "urls": [
                        {
                            "start": 50,
                            "end": 68,
                            "url": "https://t.co/tg1",
                            "expanded_url": "https://t.me/frontline/42",
                            "display_url": "t.me/frontline/42",
                        }
                    ]
                },
            },
            "referenced_tweets": [
                {"type": "quoted", "id": "1650000000000000002"},
                {"type": "replied_to", "id": "1650000000000000001"},
            ],
            "attachments": {"media_keys": ["3_1", "13_2", "3_missing"]},
            "entities": {
                "mentions": [{"start": 0, "end": 8, "username": "analyst", "id": _AUTHOR_ID}],
                "urls": [
                    {
                        "url": "https://t.co/media1",
                        "expanded_url": f"https://x.com/analyst/status/{_POST_ID}/photo/1",
                        "media_key": "3_1",
                    },
                    {
                        "url": "https://t.co/quote1",
                        "expanded_url": "https://twitter.com/front_cam/status/1650000000000000002",
                    },
                ],
            },
        }
    ],
    "includes": {
        "media": [
            {
                "media_key": "13_2",
                "type": "video",
                "preview_image_url": "https://pbs.twimg.com/amplify_video_thumb/2/img/t.jpg",
                "variants": [
                    {
                        "bit_rate": 632000,
                        "content_type": "video/mp4",
                        "url": "https://video.twimg.com/amplify_video/2/vid/avc1/320x568/low.mp4",
                    },
                    {
                        "content_type": "application/x-mpegURL",
                        "url": "https://video.twimg.com/amplify_video/2/pl/list.m3u8",
                    },
                    {
                        "bit_rate": 950000,
                        "content_type": "video/mp4",
                        "url": "https://video.twimg.com/amplify_video/2/vid/avc1/480x852/high.mp4",
                    },
                ],
            },
            {"media_key": "3_1", "type": "photo", "url": "https://pbs.twimg.com/media/SHOT.jpg"},
        ],
        "users": [{"id": _AUTHOR_ID, "name": "Analyst", "username": "Analyst"}],
    },
    "meta": {"result_count": 1},
}


def _fetch(response: httpx.Response) -> x_post.XPost:
    with httpx.Client(transport=httpx.MockTransport(lambda _request: response)) as client:
        return x_post.fetch_post(_POST_ID, client=client)


def _problem(problem: str) -> httpx.Response:
    return httpx.Response(200, json=x_api_problem(_POST_ID, problem))


def test_fetch_post_reads_a_lookup_response():
    post = _fetch(httpx.Response(200, json=_LOOKUP))

    assert post.post_id == _POST_ID
    assert post.author == "Analyst"
    assert post.created_at == "2026-03-04T13:20:00.000Z"
    # The whole text of a long post, not the 280-character cut.
    assert post.text == "@analyst Strike on the depot 48.012345, 37.802411 https://t.co/tg1"
    # The post's order, a video as its best mp4; a key with no media object is dropped.
    assert post.media == (
        ("image", "https://pbs.twimg.com/media/SHOT.jpg"),
        ("video", "https://video.twimg.com/amplify_video/2/vid/avc1/480x852/high.mp4"),
    )
    parsed = post.parsed_media("op")
    assert parsed[0].fallback_urls == ()
    assert parsed[1].fallback_urls == (
        "https://video.twimg.com/amplify_video/2/vid/avc1/320x568/low.mp4",
    )
    assert post.own_parent_id == "1650000000000000001"
    assert post.quoted_id == "1650000000000000002"
    # The full text's links, then the quote's permalink; the media wrapper is no link.
    assert [(link.url, link.shortlink) for link in post.links] == [
        ("https://t.me/frontline/42", "https://t.co/tg1"),
        ("https://twitter.com/front_cam/status/1650000000000000002", "https://t.co/quote1"),
    ]


def test_fetch_post_sends_the_bearer_token_and_names_the_post():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_LOOKUP)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        x_post.fetch_post(_POST_ID, client=client)

    [request] = seen
    assert (request.url.host, request.url.path) == ("api.x.com", "/2/tweets")
    assert request.url.params["ids"] == _POST_ID
    assert request.headers["Authorization"] == "Bearer test-bearer"


def test_a_reply_to_another_author_names_no_parent():
    """The acquisition never reads another author's parent, so the read hides its id."""
    body = {"data": [{**_LOOKUP["data"][0], "in_reply_to_user_id": "4400000000000000009"}]}
    assert _fetch(httpx.Response(200, json=body)).own_parent_id is None


def test_a_post_without_an_author_object_reads_authorless():
    body = {"data": [_LOOKUP["data"][0]], "includes": {}}
    assert _fetch(httpx.Response(200, json=body)).author is None


@pytest.mark.parametrize("problem", [NOT_FOUND_PROBLEM, NOT_AUTHORIZED_PROBLEM])
def test_fetch_post_reads_a_post_x_serves_to_nobody_as_not_accessible(problem):
    """X answers ``200`` with a problem and no post: gone, or protected, suspended, withheld."""
    with pytest.raises(TweetNotAccessible):
        _fetch(_problem(problem))


def test_fetch_post_does_not_cache_a_refusal():
    """A cached refusal would keep answering "not readable" after X lifts the restriction."""
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return _problem(NOT_AUTHORIZED_PROBLEM)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        for _ in range(2):
            with pytest.raises(TweetNotAccessible):
                x_post.fetch_post(_POST_ID, client=client)
    assert calls == 2


def test_fetch_post_carries_an_unknown_problem_into_the_failure():
    """An unmapped problem stays a ``TweetFetchFailed`` (502, the alert) and names what X sent."""
    with pytest.raises(TweetFetchFailed) as excinfo:
        _fetch(_problem("https://api.x.com/2/problems/invalid-request"))
    assert not isinstance(excinfo.value, TweetNotAccessible)
    assert "invalid-request" in str(excinfo.value)


def test_fetch_post_fails_on_a_body_with_no_post_and_no_problem():
    with pytest.raises(TweetFetchFailed):
        _fetch(httpx.Response(200, json={}))


@pytest.mark.parametrize("status", [429, 500, 503])
def test_fetch_post_maps_a_refused_upstream_to_busy(status):
    """A throttled or failing X reads as "retry" (503), not a payload change."""
    with pytest.raises(TweetUpstreamBusy):
        _fetch(httpx.Response(status))


@pytest.mark.parametrize("status", [401, 402, 403])
def test_fetch_post_other_refusals_stay_plain_failures(status):
    """Bad credentials or spent credits must not read as "retry in a minute"."""
    with pytest.raises(TweetFetchFailed) as excinfo:
        _fetch(httpx.Response(status, json={"title": "refused"}))
    assert not isinstance(excinfo.value, TweetUpstreamBusy)
    assert str(status) in str(excinfo.value)


def test_fetch_post_without_a_bearer_token_makes_no_request(monkeypatch):
    monkeypatch.setattr(settings, "x_bot_bearer_token", "")

    def handler(_request: httpx.Request) -> httpx.Response:
        pytest.fail("no request may leave without the bearer token")

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        pytest.raises(TweetFetchFailed) as excinfo,
    ):
        x_post.fetch_post(_POST_ID, client=client)
    assert "X_BOT_BEARER_TOKEN" in str(excinfo.value)


def test_cache_lru_evicts_oldest_when_full(monkeypatch):
    """The cache is bounded: a scraper could otherwise accumulate ~10k entries in hours."""
    from app.cache import TTLCache

    cache = TTLCache(ttl=3600, max_size=3)
    monkeypatch.setattr(x_post, "_cache", cache)
    cache.set("a", {"x": 1})
    cache.set("b", {"x": 2})
    cache.set("c", {"x": 3})
    # Touching ``a`` makes ``b`` the LRU entry.
    assert cache.get("a") == {"x": 1}
    cache.set("d", {"x": 4})
    assert cache.get("b") is None
    assert cache.get("a") == {"x": 1}
    assert cache.get("c") == {"x": 3}
    assert cache.get("d") == {"x": 4}


def test_cache_ttl_evicts_expired_on_get(monkeypatch):
    """Expired entries are not served even while still in the dict."""
    from app.cache import TTLCache

    cache = TTLCache(ttl=0.01, max_size=16)
    monkeypatch.setattr(x_post, "_cache", cache)
    cache.set("a", {"x": 1})
    import time as _t

    _t.sleep(0.05)
    assert cache.get("a") is None


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://twitter.com/user/status/123?s=20", "https://x.com/user/status/123"),
        ("https://www.t.me/channel/42?single", "https://t.me/channel/42"),
        (
            "https://m.tiktok.com/@user/video/7400000000000000001?is_from_webapp=1",
            "https://www.tiktok.com/@user/video/7400000000000000001",
        ),
        ("https://vm.tiktok.com/ZMabc123/", "https://vm.tiktok.com/ZMabc123/"),
        (
            "https://m.facebook.com/watch/?v=1720193052961298&locale=en",
            "https://www.facebook.com/watch/?v=1720193052961298",
        ),
        (
            "https://www.facebook.com/reel/1152582827384984/",
            "https://www.facebook.com/reel/1152582827384984",
        ),
        ("https://fb.watch/FyzbuXC3fe", "https://fb.watch/FyzbuXC3fe/"),
        ("https://www.facebook.com/UkrainianSOF", None),
        ("https://bsky.app/profile/vidit.example/post/3kxyz", None),
        ("https://example.com/clip.mp4", None),
    ],
)
def test_assist_post_url_names_supported_posts_only(url: str, expected: str | None) -> None:
    assert assist_post_url(url) == expected
