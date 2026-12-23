"""Acquisition over canned X API responses (``MockTransport``, no network).

Covers link extraction, the one-hop parent read, the bare-tag climb and the chase.
What the acquired thread resolves to is pinned by ``tests/ingest_contract``.
"""

import httpx
import pytest

import app.services.tweet_ingest.chase.facebook as facebook_mod
import app.services.tweet_ingest.chase.telegram as telegram_mod
import app.services.tweet_ingest.chase.tiktok as tiktok_mod
from app.services.tweet_ingest import (
    COORDS_MISSING,
    SOURCE_AMBIGUOUS,
    THREAD_TRUNCATED,
    TweetNotAccessible,
    acquire_thread,
    resolve_threads,
)
from app.services.tweet_ingest.records import (
    ChaseResult,
    ParsedMedia,
    SourceLink,
    SourcePost,
    extract_source_links,
)
from tests._fixtures import (
    TELEGRAM_POST_URL,
    ingest_client,
    x_photo,
    x_post_response,
    x_posts,
    x_video,
)


def test_extract_source_links_expands_dedupes_skips_tco():
    body = {
        "entities": {
            "urls": [
                {"url": "https://t.co/aaa", "expanded_url": "https://t.me/foo/123"},
                {"url": "https://t.co/bbb", "expanded_url": "https://x.com/bar/status/456"},
                {"url": "https://t.co/ccc", "expanded_url": "https://t.me/foo/123"},  # duplicate
                {"expanded_url": "https://t.co/wrapped"},  # skipped (wrapper)
                {"expanded_url": "https://youtu.be/xyz"},  # no wrapper token supplied
            ]
        }
    }
    assert extract_source_links(body) == [
        SourceLink("https://t.me/foo/123", "https://t.co/aaa"),
        SourceLink("https://x.com/bar/status/456", "https://t.co/bbb"),
        SourceLink("https://youtu.be/xyz", None),
    ]


def test_extract_source_links_empty_without_entities():
    assert extract_source_links({}) == []


_POST_ID = "1940000000000000301"
_PARENT_ID = "1940000000000000302"
_COORD_TEXT = "POV: 57.567596, 39.935483"
_EARLIER_COORD_TEXT = "Earlier: 48.012345, 37.802411"


def _client(
    bodies: dict[str, dict], seen: list[str] | None = None, *, down: frozenset[str] = frozenset()
) -> httpx.Client:
    """An X API transport serving ``bodies`` by post id, 503 for ``down``, not found elsewhere."""

    def route(req: httpx.Request) -> httpx.Response | None:
        tweet_id = req.url.params.get("ids", "")
        if seen is not None:
            seen.append(tweet_id)
        return httpx.Response(503) if tweet_id in down else None

    return ingest_client(bodies, route)


def test_acquire_thread_joins_the_same_authors_parent():
    bodies = {
        _POST_ID: x_post_response(_POST_ID, "analyst", "Source: here", reply_to=_PARENT_ID),
        _PARENT_ID: x_post_response(_PARENT_ID, "analyst", "48.123456, 37.654321"),
    }
    with _client(bodies) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    # Parent first: the head anchors provenance and the event date.
    assert [r.tweet_id for r in acquired.records] == [_PARENT_ID, _POST_ID]


def test_acquire_thread_joins_the_parent_whatever_case_the_caller_spelled():
    # The same-author guard runs on the screen names X answered with, not the caller's spelling.
    bodies = {
        _POST_ID: x_post_response(_POST_ID, "Analyst", "reply", reply_to=_PARENT_ID),
        _PARENT_ID: x_post_response(_PARENT_ID, "Analyst", "48.123456, 37.654321"),
    }
    with _client(bodies) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_PARENT_ID, _POST_ID]


def test_acquire_thread_reads_one_hop_only():
    grandparent = "1940000000000000303"
    bodies = {
        _POST_ID: x_post_response(_POST_ID, "analyst", "third", reply_to=_PARENT_ID),
        _PARENT_ID: x_post_response(_PARENT_ID, "analyst", "second", reply_to=grandparent),
        grandparent: x_post_response(grandparent, "analyst", "first"),
    }
    seen: list[str] = []
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_PARENT_ID, _POST_ID]
    assert seen == [_POST_ID, _PARENT_ID]


def test_acquire_thread_fetches_nothing_for_a_non_reply():
    bodies = {_POST_ID: x_post_response(_POST_ID, "analyst", "standalone")}
    seen: list[str] = []
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_POST_ID]
    assert seen == [_POST_ID]


def test_acquire_thread_drops_another_authors_parent():
    # The guard runs on the fetched handle: the X API returns whoever really wrote it.
    bodies = {
        _POST_ID: x_post_response(
            _POST_ID,
            "analyst",
            "tagging this",
            reply_to=_PARENT_ID,
            reply_to_author="someone_else",
        ),
        _PARENT_ID: x_post_response(_PARENT_ID, "someone_else", "48.123456, 37.654321"),
    }
    with _client(bodies) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_POST_ID]


def test_acquire_thread_unreadable_parent_degrades_to_the_post_alone():
    # A deleted or protected parent leaves the post alone.
    bodies = {_POST_ID: x_post_response(_POST_ID, "analyst", "reply", reply_to=_PARENT_ID)}
    with _client(bodies) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_POST_ID]
    # Gone is an end of the thread, not a cut: the refusal stays ``coords_missing``.
    assert acquired.truncated is False
    assert acquired.resolve().reason == COORDS_MISSING


def test_a_parent_x_will_not_serve_truncates_the_one_hop_read():
    bodies = {_POST_ID: x_post_response(_POST_ID, "analyst", "reply", reply_to=_PARENT_ID)}
    with _client(bodies, down=frozenset({_PARENT_ID})) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_POST_ID]
    assert acquired.truncated is True
    assert acquired.resolve().reason == THREAD_TRUNCATED


def test_a_truncated_read_that_holds_a_coordinate_still_detects():
    bodies = {_POST_ID: x_post_response(_POST_ID, "analyst", _COORD_TEXT, reply_to=_PARENT_ID)}
    with _client(bodies, down=frozenset({_PARENT_ID})) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    assert acquired.truncated is True
    resolution = acquired.resolve()
    assert resolution.reason is None
    [detection] = resolution.detections
    assert detection.coordinate.lat == pytest.approx(57.567596)


def test_acquire_thread_raises_when_the_post_itself_is_unreadable():
    with _client({}) as client, pytest.raises(TweetNotAccessible):
        acquire_thread(_POST_ID, handle="analyst", client=client)


# A bare ``@ViditBot`` under the last post of the analyst's own thread says nothing,
# so it re-anchors on the coordinate post instead of reading one hop and refusing.

_CLIMB_IDS = [f"19400000000000005{n:02d}" for n in range(6)]


_PHOTO = [x_photo("https://pbs.twimg.com/media/x.jpg")]


def _chain(*, texts: list[str], extra: dict[int, dict] | None = None) -> dict[str, dict]:
    """Posts for a reply chain: ``texts[0]`` is the tagged post, the last is the head.

    ``extra`` gives a post, by its index, further ``x_post_response`` arguments.
    """
    bodies: dict[str, dict] = {}
    for index, text in enumerate(texts):
        parent = _CLIMB_IDS[index + 1] if index + 1 < len(texts) else None
        fields = {"text": text, "reply_to": parent, **(extra or {}).get(index, {})}
        bodies[_CLIMB_IDS[index]] = x_post_response(_CLIMB_IDS[index], "analyst", **fields)
    return bodies


def test_a_bare_tag_climbs_past_the_source_reply_to_the_coordinate_post():
    # The tag replies to a "Source:" post, which replies to the coordinate post.
    bodies = _chain(texts=["@viditbot", "Source: https://example.org/clip", _COORD_TEXT])
    seen: list[str] = []
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[2], _CLIMB_IDS[1], _CLIMB_IDS[0]]
    assert seen == [_CLIMB_IDS[0], _CLIMB_IDS[1], _CLIMB_IDS[2]]

    [detection] = resolve_threads([acquired.records]).detections
    assert detection.coordinate.lat == pytest.approx(57.567596)
    assert detection.coordinate.lng == pytest.approx(39.935483)


def test_the_climb_joins_the_footage_post_above_the_coordinate_post():
    # Footage in the head, the coordinate in the reply: the media post joins, the next is unread.
    bodies = _chain(
        texts=[
            "@viditbot",
            f"2 | 2 {_COORD_TEXT}",
            "1 | 2 footage",
            "unrelated earlier post",
        ],
        extra={2: {"media": _PHOTO}},
    )
    seen: list[str] = []
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[2], _CLIMB_IDS[1], _CLIMB_IDS[0]]
    assert seen == [_CLIMB_IDS[0], _CLIMB_IDS[1], _CLIMB_IDS[2]]


def test_the_climb_drops_a_post_above_that_carries_no_media():
    # The extra read is for footage: a media-less post above only blurs the resolution
    # (a stray link leaves the source ambiguous).
    bodies = _chain(texts=["@viditbot", _COORD_TEXT, "just some words"])
    seen: list[str] = []
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[1], _CLIMB_IDS[0]]
    assert seen == [_CLIMB_IDS[0], _CLIMB_IDS[1], _CLIMB_IDS[2]]


def test_a_coordinate_post_carrying_its_own_media_ends_the_read():
    # The coordinate post carries its own footage, so the fetch above it is not spent.
    bodies = _chain(
        texts=["@viditbot", _COORD_TEXT, "the footage above"], extra={1: {"media": _PHOTO}}
    )
    seen: list[str] = []
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[1], _CLIMB_IDS[0]]
    assert seen == [_CLIMB_IDS[0], _CLIMB_IDS[1]]


def test_serial_coordinate_posts_produce_one_detection():
    # A post above with a coordinate of its own is a separate geolocation, media or not.
    bodies = _chain(
        texts=["@viditbot", _COORD_TEXT, _EARLIER_COORD_TEXT], extra={2: {"media": _PHOTO}}
    )
    with _client(bodies) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[1], _CLIMB_IDS[0]]

    [detection] = resolve_threads([acquired.records]).detections
    assert detection.coordinate.lat == pytest.approx(57.567596)


def test_a_coordinate_carried_only_by_a_maps_link_stops_the_climb():
    # A Google Maps ``@lat,lng`` link reaches the raw text as an opaque ``t.co`` token:
    # the climb scans the expanded text, as the resolution does.
    maps_url = "https://www.google.com/maps/@48.012345,37.802411,15z"
    link = {"url": "https://t.co/mapsLINK", "expanded_url": maps_url}
    bodies = _chain(
        texts=["@viditbot", "Geolocated https://t.co/mapsLINK", _COORD_TEXT],
        extra={1: {"links": [link]}},
    )
    with _client(bodies) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[1], _CLIMB_IDS[0]]

    [detection] = resolve_threads([acquired.records]).detections
    assert detection.coordinate.lat == pytest.approx(48.012345)


def test_an_out_of_bounds_coordinate_stops_the_climb_and_refuses():
    # Stopping at a typo'd coordinate yields a refusal the analyst can act on;
    # climbing past it would mint a detection at a place they never wrote.
    bodies = _chain(texts=["@viditbot", "Grid 233.500000, 999.900000", _COORD_TEXT])
    with _client(bodies) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[1], _CLIMB_IDS[0]]
    assert resolve_threads([acquired.records]).reason == "coords_invalid"


def test_a_coordinate_further_up_than_the_cap_is_never_fetched():
    # The cap is three parent fetches beyond the tag; a coordinate above it is never read.
    bodies = _chain(texts=["@viditbot", "one", "two", "three", "four", _COORD_TEXT])
    seen: list[str] = []
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert seen == _CLIMB_IDS[:4]
    assert [r.tweet_id for r in acquired.records] == list(reversed(_CLIMB_IDS[:4]))
    # The coordinate may sit above the cap, so the refusal says the read was cut.
    assert acquired.truncated is True
    assert acquired.resolve().reason == THREAD_TRUNCATED


def test_a_climb_that_spends_the_cap_on_the_whole_thread_is_not_truncated():
    # The third parent opens the thread: nothing is left unread, so no coordinate is missed.
    bodies = _chain(texts=["@viditbot", "one", "two", "three"])
    with _client(bodies) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert len(acquired.records) == 4
    assert acquired.truncated is False
    assert acquired.resolve().reason == COORDS_MISSING


def test_a_complete_climb_with_no_coordinate_refuses_coords_missing():
    bodies = _chain(texts=["@viditbot", "one", "two"])
    with _client(bodies) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert len(acquired.records) == 3
    assert acquired.truncated is False
    assert acquired.resolve().reason == COORDS_MISSING


def test_a_parent_x_will_not_serve_mid_climb_truncates_the_read(retry_sleeps):
    # The coordinate post is down: the climb keeps what it read and says it was cut.
    bodies = _chain(texts=["@viditbot", "Source: https://example.org/clip", _COORD_TEXT])
    seen: list[str] = []
    with _client(bodies, seen, down=frozenset({_CLIMB_IDS[2]})) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    # The fetch was retried before the climb gave up on it.
    assert seen == [_CLIMB_IDS[0], _CLIMB_IDS[1], _CLIMB_IDS[2], _CLIMB_IDS[2], _CLIMB_IDS[2]]
    assert retry_sleeps
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[1], _CLIMB_IDS[0]]
    assert acquired.truncated is True
    resolution = acquired.resolve()
    assert resolution.reason == THREAD_TRUNCATED


def test_a_footage_read_x_will_not_serve_leaves_the_detection_untouched():
    # The coordinate is already read: the lost footage post above it cuts nothing.
    bodies = _chain(texts=["@viditbot", _COORD_TEXT, "the footage above"])
    with _client(bodies, down=frozenset({_CLIMB_IDS[2]})) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[1], _CLIMB_IDS[0]]
    assert acquired.truncated is False
    assert len(acquired.resolve().detections) == 1


def test_the_cap_bounds_the_footage_read_too():
    # The footage read above the coordinate post counts against the same cap.
    bodies = _chain(
        texts=["@viditbot", "one", "two", _COORD_TEXT, "the footage above"],
        extra={4: {"media": _PHOTO}},
    )
    seen: list[str] = []
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert seen == _CLIMB_IDS[:4]
    assert [r.tweet_id for r in acquired.records] == list(reversed(_CLIMB_IDS[:4]))


def test_a_bare_tag_under_another_authors_post_acquires_the_tag_alone():
    # The same-author guard ends the climb and is the loop guard for a tag under the bot's reply.
    tag = x_post_response(
        _CLIMB_IDS[0],
        "analyst",
        "@viditbot",
        reply_to=_CLIMB_IDS[1],
        reply_to_author="someone_else",
    )
    bodies = x_posts(tag, x_post_response(_CLIMB_IDS[1], "someone_else", _COORD_TEXT))
    seen: list[str] = []
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[0]]
    # The reply names its target's author, so the other author's post is never read.
    assert seen == [_CLIMB_IDS[0]]


_QUOTED_ID = "1940000000000000900"


@pytest.mark.parametrize(
    "content,chased",
    [
        pytest.param({"text": "@viditbot geolocated below"}, [], id="text"),
        pytest.param({"media": _PHOTO}, [], id="media"),
        pytest.param(
            {"quoted_url": f"https://x.com/front_cam/status/{_QUOTED_ID}"}, [_QUOTED_ID], id="quote"
        ),
    ],
)
def test_a_tag_carrying_content_of_its_own_reads_one_hop_only(content, chased):
    # Text, media or a quote beside the tag means the post is content, not a pointer.
    # A quote is an id on the post: the chase reads it once the thread is acquired.
    bodies = _chain(texts=["@viditbot", "one", _COORD_TEXT], extra={0: content})
    seen: list[str] = []
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[1], _CLIMB_IDS[0]]
    assert seen == [_CLIMB_IDS[0], _CLIMB_IDS[1], *chased]


def test_a_dot_mention_tag_is_content_and_reads_one_hop_only():
    # Deliberate: the leading period makes it content. Misreading a pointer as content
    # only costs a refusal the analyst fixes by tagging again.
    bodies = _chain(texts=[".@viditbot", "one", _COORD_TEXT])
    seen: list[str] = []
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_CLIMB_IDS[0], handle="analyst", client=client)
    assert [r.tweet_id for r in acquired.records] == [_CLIMB_IDS[1], _CLIMB_IDS[0]]
    assert seen == [_CLIMB_IDS[0], _CLIMB_IDS[1]]


_CHASED_ID = "1940000000000000401"


def _linking_body(url: str, *, wrapper: str = "https://t.co/fakeLINK") -> dict:
    return x_post_response(
        _POST_ID,
        "analyst",
        f"Geolocated 48.012345, 37.802411\n{wrapper}",
        links=[{"url": wrapper, "expanded_url": url}],
    )


def test_the_sole_x_status_candidate_is_chased_into_the_quote_slot():
    chased = x_post_response(
        _CHASED_ID, "front_cam", "raw footage", media=[x_video("https://video.twimg.com/v.mp4")]
    )
    bodies = {
        _POST_ID: _linking_body(f"https://x.com/front_cam/status/{_CHASED_ID}"),
        _CHASED_ID: chased,
    }
    with _client(bodies) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    [record] = acquired.records
    assert record.quoted is not None
    assert record.quoted.status_id == _CHASED_ID
    assert [m.kind for m in record.quoted.media] == ["video"]


def test_chasing_an_x_status_preserves_its_external_sources():
    maps_url = "https://www.google.com/maps/@48.123456,37.654321,15z"
    chased = x_post_response(
        _CHASED_ID,
        "front_cam",
        "Geolocated https://t.co/chasedMAP",
        links=[{"url": "https://t.co/chasedMAP", "expanded_url": maps_url}],
        media=_PHOTO,
    )
    link = f"https://x.com/front_cam/status/{_CHASED_ID}"
    op = x_post_response(
        _POST_ID,
        "analyst",
        "Someone locate this https://t.co/fakeLINK",
        links=[{"url": "https://t.co/fakeLINK", "expanded_url": link}],
    )
    with _client({_POST_ID: op, _CHASED_ID: chased}) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    [record] = acquired.records
    assert record.quoted is not None
    assert record.quoted.external_sources == [SourceLink(maps_url, "https://t.co/chasedMAP")]
    assert acquired.resolve().detections == []


def test_a_chase_that_404s_degrades_to_link_only():
    bodies = {_POST_ID: _linking_body(f"https://x.com/front_cam/status/{_CHASED_ID}")}
    with _client(bodies) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    [record] = acquired.records
    assert record.quoted is None
    assert record.linked == []


def test_a_chased_status_that_turns_out_to_be_the_analysts_own_is_dropped():
    # The ``i/web`` form slips the URL-level own-handle skip; the chased screen name reveals it.
    bodies = {
        _POST_ID: _linking_body(f"https://x.com/i/web/status/{_CHASED_ID}"),
        _CHASED_ID: x_post_response(_CHASED_ID, "analyst", "my earlier post"),
    }
    with _client(bodies) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    assert acquired.records[0].quoted is None


def test_the_sole_telegram_candidate_is_chased_into_the_telegram_slot(monkeypatch):
    def fake_chase(target: str, **_kwargs) -> ChaseResult:
        assert target == TELEGRAM_POST_URL
        return ChaseResult(
            outcome="chased",
            post=SourcePost(url=target, posted_at="2026-03-04T09:00:00+00:00"),
        )

    monkeypatch.setattr(telegram_mod, "chase", fake_chase)
    with _client({_POST_ID: _linking_body(TELEGRAM_POST_URL)}) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    [record] = acquired.records
    assert len(record.linked) == 1
    assert record.linked[0].posted_at == "2026-03-04T09:00:00+00:00"


@pytest.mark.parametrize(
    "outcome,expected",
    [("transient_failure", True), ("not_accessible", False), ("no_target", False)],
)
def test_a_chase_that_found_nothing_reports_its_class_to_the_resolution(
    monkeypatch, outcome, expected
):
    """The chase is fail-soft, but its outcome class travels on the record: only a transient
    failure is worth re-importing, and the resolution turns it into the detection's warning."""
    monkeypatch.setattr(
        telegram_mod, "chase", lambda target, **_kwargs: ChaseResult(outcome=outcome)
    )
    with _client({_POST_ID: _linking_body(TELEGRAM_POST_URL)}) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    [record] = acquired.records
    assert record.linked == []
    assert (record.chase_outcome == "transient_failure") is expected

    [detection] = resolve_threads([acquired.records]).detections
    assert detection.source_url == TELEGRAM_POST_URL
    assert detection.source_fetch_failed is expected


def test_ambiguous_off_x_candidates_are_all_chased(monkeypatch):
    """Two off-X links (Telegram + Facebook) both chase onto secondary sources while keeping source_ambiguous."""
    fb_url = "https://www.facebook.com/reel/2703502276503468"
    tg_media = ParsedMedia("video", "https://cdn4.cdn-telegram.org/file/tg.mp4", "quote")
    fb_media = ParsedMedia("video", "https://video.xx.fbcdn.net/v/fb.mp4", "quote")

    monkeypatch.setattr(
        telegram_mod,
        "chase",
        lambda target, **_kwargs: (
            ChaseResult(
                outcome="chased",
                post=SourcePost(
                    url=target, posted_at="2026-03-04T09:00:00+00:00", media=[tg_media]
                ),
            )
            if target == TELEGRAM_POST_URL
            else ChaseResult(outcome="no_target")
        ),
    )
    monkeypatch.setattr(
        facebook_mod,
        "chase",
        lambda target, **_kwargs: (
            ChaseResult(
                outcome="chased",
                post=SourcePost(
                    url=target, posted_at="2026-03-04T10:30:00+00:00", media=[fb_media]
                ),
            )
            if target == fb_url
            else ChaseResult(outcome="no_target")
        ),
    )
    body = _linking_body(TELEGRAM_POST_URL)
    body["data"][0]["entities"]["urls"].append({"url": "https://t.co/fb", "expanded_url": fb_url})
    with _client({_POST_ID: body}) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)

    [detection] = acquired.resolve().detections
    assert detection.source_url is None
    assert detection.warnings == [SOURCE_AMBIGUOUS]
    assert [
        (extra.url, extra.posted_at.isoformat() if extra.posted_at else None, extra.media)
        for extra in detection.secondary_sources
    ] == [
        (TELEGRAM_POST_URL, "2026-03-04T09:00:00+00:00", [tg_media]),
        (fb_url, "2026-03-04T10:30:00+00:00", [fb_media]),
    ]


def test_ambiguous_thread_chases_single_x_and_off_x_without_chasing_multiple_x(monkeypatch):
    """One X link beside Telegram spends the thread's single X read; two X links spend zero."""
    tg_media = ParsedMedia("video", "https://cdn4.cdn-telegram.org/file/tg.mp4", "quote")
    monkeypatch.setattr(
        telegram_mod,
        "chase",
        lambda target, **_kwargs: (
            ChaseResult(
                outcome="chased",
                post=SourcePost(
                    url=target, posted_at="2026-03-04T09:00:00+00:00", media=[tg_media]
                ),
            )
            if target == TELEGRAM_POST_URL
            else ChaseResult(outcome="no_target")
        ),
    )
    x_url_1 = f"https://x.com/front_cam/status/{_CHASED_ID}"
    x_id_2 = "9000000000000000098"
    x_url_2 = f"https://x.com/other_cam/status/{x_id_2}"

    # 1) Telegram + 1 X link: both chased.
    body_one_x = _linking_body(TELEGRAM_POST_URL)
    body_one_x["data"][0]["entities"]["urls"].append(
        {"url": "https://t.co/x1", "expanded_url": x_url_1}
    )
    seen_one: list[str] = []
    with _client(
        {
            _POST_ID: body_one_x,
            _CHASED_ID: x_post_response(
                _CHASED_ID,
                "front_cam",
                "raw clip",
                media=[x_video("https://video.twimg.com/v.mp4")],
            ),
        },
        seen_one,
    ) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    assert seen_one == [_POST_ID, _CHASED_ID]
    [detection] = acquired.resolve().detections
    assert detection.warnings == [SOURCE_AMBIGUOUS]
    assert [len(extra.media) for extra in detection.secondary_sources] == [1, 1]

    # 2) Telegram + 2 X links: Telegram chased, neither X link chased.
    post_id_two = "1940000000000000399"
    body_two_x = x_post_response(
        post_id_two,
        "analyst",
        f"Strike 48.012345, 37.802411 source {TELEGRAM_POST_URL}",
        links=[
            {"url": "https://t.co/fakeLINK", "expanded_url": TELEGRAM_POST_URL},
            {"url": "https://t.co/x1", "expanded_url": x_url_1},
            {"url": "https://t.co/x2", "expanded_url": x_url_2},
        ],
    )
    seen_two: list[str] = []
    with _client({post_id_two: body_two_x}, seen_two) as client:
        acquired_two = acquire_thread(post_id_two, handle="analyst", client=client)
    assert seen_two == [post_id_two]
    [detection_two] = acquired_two.resolve().detections
    assert [len(extra.media) for extra in detection_two.secondary_sources] == [1, 0, 0]


def test_quote_plus_off_x_link_chases_both(monkeypatch):
    """A quoted X post fills the primary slot while an accompanying Telegram link chases onto secondary."""
    tg_media = ParsedMedia("video", "https://cdn4.cdn-telegram.org/file/tg.mp4", "quote")
    monkeypatch.setattr(
        telegram_mod,
        "chase",
        lambda target, **_kwargs: (
            ChaseResult(
                outcome="chased",
                post=SourcePost(
                    url=target, posted_at="2026-03-04T09:00:00+00:00", media=[tg_media]
                ),
            )
            if target == TELEGRAM_POST_URL
            else ChaseResult(outcome="no_target")
        ),
    )
    op = x_post_response(
        _POST_ID,
        "analyst",
        f"Strike 48.012345, 37.802411 mirror {TELEGRAM_POST_URL}",
        quoted_url=f"https://x.com/front_cam/status/{_CHASED_ID}",
        links=[{"url": "https://t.co/tg", "expanded_url": TELEGRAM_POST_URL}],
    )
    quoted = x_post_response(
        _CHASED_ID,
        "front_cam",
        "footage",
        media=[x_video("https://video.twimg.com/v.mp4")],
    )
    with _client({_POST_ID: op, _CHASED_ID: quoted}) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    [detection] = acquired.resolve().detections
    assert detection.source_url == f"https://x.com/front_cam/status/{_CHASED_ID}"
    assert len(detection.source_media) == 1
    assert len(detection.secondary_sources) == 1
    assert detection.secondary_sources[0].url == TELEGRAM_POST_URL
    assert detection.secondary_sources[0].posted_at is not None
    assert detection.secondary_sources[0].media == [tg_media]


def test_an_off_vocabulary_candidate_is_not_chased():
    # An article link is a valid link-only source: no fetch.
    seen: list[str] = []
    bodies = {_POST_ID: _linking_body("https://example.com/news/strike")}
    with _client(bodies, seen) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    assert acquired.records[0].quoted is None
    assert acquired.records[0].linked == []
    assert seen == [_POST_ID]


def test_the_sole_tiktok_candidate_is_chased_into_the_off_platform_slot(monkeypatch):
    tiktok = "https://www.tiktok.com/@war/video/7"
    footage = SourcePost(url=tiktok, posted_at="2026-03-04T13:20:00+00:00")
    monkeypatch.setattr(
        tiktok_mod,
        "chase",
        lambda target, **_kwargs: ChaseResult(outcome="chased", post=footage),
    )
    with _client({_POST_ID: _linking_body(tiktok)}) as client:
        acquired = acquire_thread(_POST_ID, handle="analyst", client=client)
    assert len(acquired.records[0].linked) == 1
    assert acquired.records[0].linked[0].url == tiktok
