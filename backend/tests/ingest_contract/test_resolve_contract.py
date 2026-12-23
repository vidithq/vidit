"""Parametrized contract check: each typology resolves to its expected shape.

Runs the shared ``resolve_threads`` core per typology and asserts every derived field of
every detection against ``expected.json``. Offline; the archive integration lives in
``test_archive_contract``.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.services.tweet_ingest import COORDS_MISSING, chase_thread, resolve_threads
from app.services.tweet_ingest.records import (
    ParsedMedia,
    SourceLink,
    SourcePost,
    TweetRecord,
)
from tests._fixtures import (
    TELEGRAM_POST_URL,
    XPost,
    mock_http_client,
    single_detection,
    x_post_of,
)

from . import loader


@pytest.mark.parametrize("typology", loader.typology_names())
def test_typology_resolves_to_expected(typology: str, tmp_path: Path) -> None:
    """One detection per coordinate, each with the source, dates, title and media split the expectation names."""
    resolution = resolve_threads([loader.thread_for(typology, tmp_path)])
    loader.assert_resolution_matches(typology, "resolve", resolution)


def test_marker_lines_reach_the_proof_as_typed(tmp_path: Path) -> None:
    """The ``T:`` / ``C:`` / ``S:`` markers are the analyst's own words and are kept in the proof, with ``S:`` expanded to its status; only the bot tag (addressing, not content) goes."""
    typology = "marker_lines"
    detection = single_detection(loader.thread_for(typology, tmp_path))
    assert detection.proof_text == loader.load_expected(typology)["proof_text"]


def test_x_status_link_chase_fills_source_from_chased_tweet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The archive chase branch: an X status link with no inline quote takes its source from the chased tweet, while the OP's own photo stays proof."""
    import app.services.tweet_ingest.archive as archive_mod
    import app.services.tweet_ingest.chase as chase_mod

    typology = "x_status_link"
    body = loader.load_body(typology)
    expected = loader.load_expected(typology)
    chased_body = loader.load_chased(typology, expected["chased_status_id"])

    # The OP as one archive tweet with the x-status link and its photo.
    archive = tmp_path / "chase_archive"
    loader.build_consolidated_archive([typology], archive)

    def fake_fetch(tweet_id: str, *, client: Any = None) -> XPost:
        assert tweet_id == expected["chased_status_id"]
        return x_post_of(chased_body)

    monkeypatch.setattr(chase_mod, "fetch_post", fake_fetch)
    records = chase_thread(archive_mod.read_tweets(archive, handle=loader.author(body)))

    detection = single_detection(records)
    assert detection.source_url == expected["source_url"]
    assert detection.source_posted_at == datetime.fromisoformat(expected["source_posted_at"])
    assert loader.media_roles(detection.source_media) == [
        list(pair) for pair in expected["source_media"]
    ]
    assert loader.media_roles(detection.proof_media) == [
        list(pair) for pair in expected["proof_media"]
    ]


def _telegram_record(
    telegram: SourcePost | None,
    *,
    extra_links: list[SourceLink] | None = None,
) -> TweetRecord:
    """A geoloc tweet linking a t.me post: one OP photo, a Telegram link, an optional chased embed (``telegram``) and ``extra_links`` for the ambiguity rule."""
    return TweetRecord(
        tweet_id="8400000000000000001",
        handle="osint_stork",
        text=f"Geolocated 44.612300, 33.522100 airfield perimeter\nSource: {TELEGRAM_POST_URL}",
        created_at="2026-03-04T13:20:00+00:00",
        media=[ParsedMedia("image", "https://pbs.twimg.com/media/op.jpg", "op")],
        external_sources=[SourceLink(TELEGRAM_POST_URL), *(extra_links or [])],
        linked=[telegram] if telegram is not None else [],
    )


def test_chased_telegram_fills_source_date_and_media() -> None:
    footage = SourcePost(
        url=TELEGRAM_POST_URL,
        posted_at="2026-03-04T09:00:00+00:00",
        media=[ParsedMedia("video", "https://cdn4.cdn-telegram.org/file/v.mp4", "quote")],
    )
    detection = single_detection([_telegram_record(footage)])
    assert detection.source_url == TELEGRAM_POST_URL
    assert detection.source_posted_at == datetime.fromisoformat("2026-03-04T09:00:00+00:00")
    assert loader.media_roles(detection.source_media) == [["video", "quote"]]
    assert loader.media_roles(detection.proof_media) == [["image", "op"]]


def test_chased_telegram_sensitive_is_date_only() -> None:
    footage = SourcePost(url=TELEGRAM_POST_URL, posted_at="2026-03-04T09:00:00+00:00", media=[])
    detection = single_detection([_telegram_record(footage)])
    assert detection.source_url == TELEGRAM_POST_URL
    assert detection.source_posted_at == datetime.fromisoformat("2026-03-04T09:00:00+00:00")
    assert detection.source_media == []
    assert loader.media_roles(detection.proof_media) == [["image", "op"]]


_REUPLOAD_ID = "8400000000000000777"
_REUPLOAD_URL = f"https://x.com/war_aggregator/status/{_REUPLOAD_ID}"
_TELEGRAM_VIDEO = ParsedMedia("video", "https://cdn4.cdn-telegram.org/file/v.mp4", "quote")
_REUPLOAD_VIDEO = ParsedMedia("video", "https://video.twimg.com/ext_tw_video/1/v.mp4", "quote")


def _quoting_record(quoted: SourcePost | None = None) -> TweetRecord:
    """A geoloc tweet quoting a third party's re-upload."""
    return TweetRecord(
        tweet_id="8400000000000000002",
        handle="osint_stork",
        text="Geolocated 44.612300, 33.522100 airfield perimeter",
        created_at="2026-03-04T13:20:00+00:00",
        quoted_status_id=_REUPLOAD_ID,
        quoted=quoted,
    )


def _reupload(upstream: SourcePost | None) -> SourcePost:
    return SourcePost.x_status(
        _REUPLOAD_ID,
        "war_aggregator",
        posted_at="2026-03-04T11:00:00+00:00",
        media=[_REUPLOAD_VIDEO],
        external_sources=[SourceLink(TELEGRAM_POST_URL)],
        upstream=upstream,
    )


def test_the_post_a_quote_names_is_the_source_and_the_quote_a_mirror() -> None:
    upstream = SourcePost(
        url=TELEGRAM_POST_URL, posted_at="2026-03-04T09:00:00+00:00", media=[_TELEGRAM_VIDEO]
    )
    detection = single_detection([_quoting_record(_reupload(upstream))])
    assert detection.source_url == TELEGRAM_POST_URL
    assert detection.source_posted_at == datetime.fromisoformat("2026-03-04T09:00:00+00:00")
    assert detection.source_media == [_TELEGRAM_VIDEO]
    assert [extra.url for extra in detection.secondary_sources] == [_REUPLOAD_URL]
    assert detection.warnings == []


def test_an_upstream_post_without_media_keeps_the_quote_footage() -> None:
    """A sensitive Telegram post serves its date only: the re-upload's file fills the slot."""
    upstream = SourcePost(url=TELEGRAM_POST_URL, posted_at="2026-03-04T09:00:00+00:00")
    detection = single_detection([_quoting_record(_reupload(upstream))])
    assert detection.source_url == TELEGRAM_POST_URL
    assert detection.source_media == [_REUPLOAD_VIDEO]


def _x_post(links: list[str]) -> XPost:
    return XPost(
        post_id=_REUPLOAD_ID,
        author="war_aggregator",
        text="Footage of the strike",
        created_at="2026-03-04T11:00:00+00:00",
        media=(("video", _REUPLOAD_VIDEO.remote_url),),
        own_parent_id=None,
        quoted_id=None,
        links=tuple(SourceLink(url) for url in links),
    )


_TELEGRAM_EMBED = (
    '<div class="tgme_widget_message">'
    '<video class="tgme_widget_message_video" '
    'src="https://cdn4.cdn-telegram.org/file/v.mp4"></video>'
    '<time datetime="2026-03-04T09:00:00+00:00"></time>'
    "</div>"
)


def _chase_quote(
    monkeypatch: pytest.MonkeyPatch, links: list[str], *, fetched: list[str]
) -> SourcePost:
    """The quote slot after one chase of a quoted post carrying ``links``."""
    import app.services.tweet_ingest.chase as chase_mod

    def handler(request: httpx.Request) -> httpx.Response:
        fetched.append(str(request.url))
        return httpx.Response(200, text=_TELEGRAM_EMBED)

    monkeypatch.setattr(chase_mod, "fetch_post", lambda _id, *, client=None: _x_post(links))
    with mock_http_client(handler) as client:
        [record] = chase_thread([_quoting_record()], client=client)
    assert record.quoted is not None
    return record.quoted


def test_the_chase_reads_the_sole_link_of_a_chased_x_post(monkeypatch: pytest.MonkeyPatch) -> None:
    fetched: list[str] = []
    quoted = _chase_quote(monkeypatch, [TELEGRAM_POST_URL], fetched=fetched)
    assert len(fetched) == 1
    assert quoted.upstream is not None
    assert quoted.upstream.url == TELEGRAM_POST_URL
    assert quoted.upstream.posted_at == "2026-03-04T09:00:00+00:00"


@pytest.mark.parametrize(
    "links",
    [
        # Two candidates are ambiguous.
        [TELEGRAM_POST_URL, "https://t.me/otherchannel/7"],
        # An X status would cost a billed read.
        ["https://x.com/someone/status/8400000000000000999"],
        # No chaser serves the host.
        ["https://example.com/article"],
        [],
    ],
)
def test_the_second_hop_reads_nothing_else(
    monkeypatch: pytest.MonkeyPatch, links: list[str]
) -> None:
    fetched: list[str] = []
    quoted = _chase_quote(monkeypatch, links, fetched=fetched)
    assert quoted.upstream is None
    assert fetched == []


def test_two_candidate_links_leave_the_source_empty() -> None:
    """Two candidate links make the source ambiguous: the primary slot stays empty while chased links keep their date and media on secondary sources."""
    footage = SourcePost(
        url=TELEGRAM_POST_URL,
        posted_at="2026-03-04T09:00:00+00:00",
        media=[_TELEGRAM_VIDEO],
    )
    record = _telegram_record(
        footage,
        extra_links=[SourceLink("https://www.youtube.com/watch?v=FAKEVIDEO01")],
    )
    detection = single_detection([record])
    assert detection.source_url is None
    assert detection.source_posted_at is None
    assert detection.source_media == []
    # Both candidates land as secondary sources; the chased Telegram post keeps its date and media.
    assert [extra.url for extra in detection.secondary_sources] == [
        TELEGRAM_POST_URL,
        "https://www.youtube.com/watch?v=FAKEVIDEO01",
    ]
    assert detection.secondary_sources[0].posted_at == datetime.fromisoformat(
        "2026-03-04T09:00:00+00:00"
    )
    assert detection.secondary_sources[0].media == [_TELEGRAM_VIDEO]
    assert detection.secondary_sources[1].posted_at is None
    assert detection.secondary_sources[1].media == []


def test_second_link_becomes_a_secondary_source() -> None:
    """A quoted footage tweet outranks links and takes the source slot; the OP's own link lands as a secondary source."""
    record = TweetRecord(
        tweet_id="8400000000000000009",
        handle="osint_stork",
        text=f"Geolocated 44.612300, 33.522100 airfield perimeter\nMirror: {TELEGRAM_POST_URL}",
        created_at="2026-03-04T13:20:00+00:00",
        external_sources=[SourceLink(TELEGRAM_POST_URL)],
        quoted=SourcePost.x_status(
            status_id="8400000000000000002",
            author="front_cam",
            text="raw footage",
            posted_at="2026-03-04T09:00:00+00:00",
        ),
    )
    detection = single_detection([record])
    assert detection.source_url == "https://x.com/front_cam/status/8400000000000000002"
    assert [extra.url for extra in detection.secondary_sources] == [TELEGRAM_POST_URL]


def _links_record(links: list[SourceLink]) -> TweetRecord:
    """A geoloc tweet carrying ``links`` and nothing else that could source it."""
    return TweetRecord(
        tweet_id="8400000000000000010",
        handle="osint_stork",
        text="Geolocated 44.612300, 33.522100 airfield perimeter",
        created_at="2026-03-04T13:20:00+00:00",
        external_sources=links,
    )


def test_primary_link_is_not_repeated_as_a_secondary() -> None:
    """The source link in another spelling (``twitter.com``, a tracking query) is the primary, not a mirror."""
    status = "https://x.com/source_gull/status/8500000000000000002"
    detection = single_detection(
        [
            _links_record(
                [
                    SourceLink(f"{status}?s=20"),
                    SourceLink("https://twitter.com/source_gull/status/8500000000000000002"),
                    SourceLink(status),
                ]
            )
        ]
    )
    assert detection.source_url == f"{status}?s=20"
    assert [extra.url for extra in detection.secondary_sources] == []


def test_tracking_query_spelling_of_the_primary_is_not_a_mirror() -> None:
    """Same video id with share provenance only in the query is one link, so the slot is not ambiguous."""
    video = "https://www.youtube.com/watch?v=FAKEVIDEO01"
    detection = single_detection(
        [_links_record([SourceLink(video), SourceLink(f"{video}&si=abc123&utm_source=x")])]
    )
    assert detection.source_url == video
    assert [extra.url for extra in detection.secondary_sources] == []


def test_distinct_videos_sharing_a_path_are_two_candidates() -> None:
    """Two YouTube ids on one ``/watch`` path are two links (the identity rule reads the query), so the source is ambiguous and both land as mirrors."""
    first = "https://www.youtube.com/watch?v=FAKEVIDEO01"
    second = "https://www.youtube.com/watch?v=FAKEVIDEO02"
    detection = single_detection([_links_record([SourceLink(first), SourceLink(second)])])
    assert detection.source_url is None
    assert [extra.url for extra in detection.secondary_sources] == [first, second]


def test_a_maps_link_is_never_a_source() -> None:
    """A Google Maps link is where the coordinate came from, not the footage: it is not a candidate."""
    detection = single_detection(
        [_links_record([SourceLink("https://www.google.com/maps/@44.6123,33.5221,15z")])]
    )
    assert detection.source_url is None
    assert [extra.url for extra in detection.secondary_sources] == []


def test_an_article_link_is_a_source() -> None:
    """Host-blind: a link on no chase-vocabulary host is a candidate like any other, so a sole article link fills the slot link-only."""
    article = "https://example-news.test/2026/03/04/strike-report"
    detection = single_detection([_links_record([SourceLink(article)])])
    assert detection.source_url == article
    assert detection.source_posted_at is None


def test_a_retweet_produces_nothing() -> None:
    """A post opening on the retweet prefix carries someone else's words, so the engine reads no thread."""
    record = _links_record([])
    retweet = TweetRecord(
        tweet_id=record.tweet_id,
        handle=record.handle,
        text=f"RT @front_cam: {record.text}",
        created_at=record.created_at,
    )
    resolution = resolve_threads([[retweet]])
    assert resolution.detections == []
    assert resolution.refusals == {COORDS_MISSING: 1}


_ENTRY_PATHS = ("bot", "paste", "archive")


def test_no_entry_answers_a_typology_differently() -> None:
    """No ``paths.<entry>`` block may override what a typology resolves to: only the entry's own vocabulary (the bot's failure reason) or a ``skip``."""
    for typology in loader.typology_names():
        paths = loader.load_expected(typology).get("paths", {})
        assert set(paths) <= set(_ENTRY_PATHS), typology
        for entry, block in paths.items():
            assert set(block) <= {"reason", "skip"}, f"{typology}: {entry} overrides the grammar"


def test_every_skip_carries_its_reason() -> None:
    """A declared gap says why in prose."""
    for typology in loader.typology_names():
        for entry, block in loader.load_expected(typology).get("paths", {}).items():
            skip = block.get("skip")
            if skip is not None:
                assert isinstance(skip, str) and len(skip) > 40, f"{typology}: {entry}"
