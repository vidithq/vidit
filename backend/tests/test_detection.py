"""Integration tests for the machine-detection write path (``persist_detections``)."""

from __future__ import annotations

import dataclasses
import io
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest

from app.cache import points_cache
from app.config import settings
from app.models.event import (
    ORIGIN_X_ARCHIVE,
    ORIGIN_X_BOT,
    STATUS_CLOSED,
    STATUS_DRAFT,
    STATUS_GEOLOCATED,
    Event,
    EventOrigin,
    EventVersion,
)
from app.models.media import Media
from app.models.source import EventSource, Source, SourceLink
from app.models.user import User
from app.services import admin, versions
from app.services.detection import (
    Outcome,
    _row_disposition,
    _write_warnings,
    backfill_from_archive,
    persist_detections,
    published_event_ids,
)
from app.services.sanitize import extract_image_srcs, html_text
from app.services.storage import derivative_key, get_storage
from app.services.tweet_ingest import (
    DUPLICATE_MEDIA,
    DUPLICATE_SOURCE,
    SOURCE_DATE_UNKNOWN,
    SOURCE_FETCH_FAILED,
    SOURCE_FOOTAGE_MISSING,
    SOURCE_MISSING,
    Detection,
    ParsedCoord,
    ParsedMedia,
    Resolution,
)
from app.services.tweet_ingest.resolve import LinkSource
from tests._fixtures import (
    SYNTHETIC_ARCHIVE,
    TINY_JPEG,
    make_event,
    storage_key,
    store_bytes,
    stored_bytes,
    stored_keys,
)


def _blue_jpeg() -> bytes:
    """Different bytes for the same media, to force the upsert replacement branch.

    Real pixels: the strip pass re-encodes and would erase a doctored ``TINY_JPEG``.
    """
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (2, 2), color="blue").save(buf, format="JPEG", quality=95)
    return buf.getvalue()


OTHER_JPEG = _blue_jpeg()


@pytest.fixture
def owner(make_user):
    return make_user("own", x_handle=f"own{uuid.uuid4().hex[:8]}")


def _image_fetcher(_parsed: ParsedMedia) -> tuple[bytes, str]:
    return TINY_JPEG, "image/jpeg"


def _missing_fetcher(_parsed: ParsedMedia) -> tuple[bytes, str] | None:
    return None


def _persist(
    db,
    *,
    owner: User,
    detections: list[Detection],
    fetch_media,
    origin: EventOrigin = ORIGIN_X_ARCHIVE,
) -> Outcome:
    """Persist ``detections`` as one resolution."""
    return persist_detections(
        db,
        owner=owner,
        resolution=Resolution(detections=detections),
        origin=origin,
        fetch_media=fetch_media,
    )


def _row(db, event_id) -> Event:
    """Re-read the row an id in ``Outcome`` names (``Outcome`` carries ids, not rows)."""
    return db.query(Event).filter(Event.id == event_id).one()


def _sources(
    row: Event,
) -> list[tuple[str | None, str | None, list[tuple[str, datetime | None]], bool]]:
    """Each source as ``(role, capture_device, [(url, posted_at)], has_file)``, in the derived order."""
    return [
        (
            link.role,
            link.source.capture_device,
            [(sl.url, sl.posted_at) for sl in link.source.links],
            link.source.media is not None,
        )
        for link in row.event_sources
    ]


def _source_media(db, event_id: uuid.UUID) -> list[Media]:
    """The files on an event's sources (proof images hang off the event instead)."""
    return (
        db.query(Media)
        .join(Source, Media.source_id == Source.id)
        .join(EventSource, EventSource.source_id == Source.id)
        .filter(EventSource.event_id == event_id)
        .all()
    )


def _all_media(row: Event) -> set[tuple[str, str, str]]:
    """``(role, storage_url, sha256)`` for the proof images and the source files of ``row``."""
    files = list(row.media) + [s.media for s in row.sources if s.media is not None]
    return {(m.role, m.storage_url, m.sha256) for m in files}


def _detection(
    *,
    lat: float = 48.5,
    lng: float = 34.5,
    url: str = "https://x.com/own/status/1",
    thread_tweet_ids: tuple[int, ...] | None = None,
    media: list[ParsedMedia] | None = None,
    proof_media: list[ParsedMedia] | None = None,
    source_url: str | None = None,
    source_posted_at: datetime | None = None,
    source_fetch_failed: bool = False,
    secondary_source_urls: list[str] | None = None,
    secondary_sources: list[LinkSource] | None = None,
    title: str = "Strike at Bakhmut",
    proof_text: str = "Strike at Bakhmut\nGeolocated by analyst",
) -> Detection:
    """A source-less detection by default; sourced tests pass ``source_url`` explicitly."""
    return Detection(
        coordinate=ParsedCoord(lat=lat, lng=lng),
        title=title,
        proof_text=proof_text,
        source_url=source_url,
        # The engine keys on the post id, so it follows the URL.
        detected_from_post_id=int(url.rsplit("/", 1)[-1]),
        detected_from_url=url,
        # One-post thread by default; a stitched thread passes its ids.
        thread_tweet_ids=(
            thread_tweet_ids if thread_tweet_ids is not None else (int(url.rsplit("/", 1)[-1]),)
        ),
        occurred_date=date(2025, 11, 12),
        source_posted_at=source_posted_at,
        detected_post_at=datetime(2025, 11, 12, 14, 33, tzinfo=UTC),
        secondary_sources=(
            secondary_sources
            if secondary_sources is not None
            else [LinkSource(url=url) for url in secondary_source_urls or []]
        ),
        source_media=media or [],
        proof_media=proof_media or [],
        source_fetch_failed=source_fetch_failed,
    )


def _img() -> ParsedMedia:
    return ParsedMedia(kind="image", remote_url="https://pbs.twimg.com/media/x.jpg")


def _publish_the_default_pair(db, owner: User) -> None:
    """A ``geolocated`` row at the post and coordinate ``_detection()`` defaults to."""
    geo = make_event(
        db,
        author=owner,
        title="Human submit",
        occurred_date=date(2025, 11, 12),
        source_url="https://example.com/footage",
        detected_from_url="https://x.com/own/status/1",
    )
    geo.detection.from_post_id = 1
    db.commit()


def test_assemble_injects_proof_images_into_the_proof(db, owner):
    # Proof media persist as proof rows on the event and as images in the proof HTML.
    detection = _detection(proof_media=[_img(), _img()])
    outcome = _persist(db, owner=owner, detections=[detection], fetch_media=_image_fetcher)
    geo = _row(db, outcome.created[0])
    srcs = extract_image_srcs(geo.proof)
    assert len(srcs) == 2
    assert all(src.startswith("http") for src in srcs)
    assert db.query(Media).filter(Media.event_id == geo.id).count() == 2
    assert geo.sources == []


def test_proof_image_kept_when_mixed_with_video(db, owner):
    video = ParsedMedia(kind="video", remote_url="https://video.twimg.com/v.mp4")
    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(proof_media=[_img(), video])],
        fetch_media=_image_fetcher,
    )
    geo = _row(db, outcome.created[0])
    proof_rows = db.query(Media).filter(Media.event_id == geo.id).all()
    assert len(proof_rows) == 1 and proof_rows[0].kind == "image"
    assert len(extract_image_srcs(geo.proof)) == 1


def test_assemble_persists_detected_row(db, owner):
    sourced = _detection(
        media=[_img()],
        source_url="https://x.com/src/status/9",
        source_posted_at=datetime(2025, 11, 11, 9, 0, tzinfo=UTC),
    )
    outcome = _persist(db, owner=owner, detections=[sourced], fetch_media=_image_fetcher)
    assert len(outcome.created) == 1
    assert len(outcome.skipped) == 0 and len(outcome.updated) == 0

    geo = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert geo.status == STATUS_DRAFT
    assert geo.detection.from_url == "https://x.com/own/status/1"
    assert geo.occurred_date == date(2025, 11, 12)
    assert geo.proof.startswith("<p>")
    # One direct source: the declared URL with its post time, and the footage.
    assert _sources(geo) == [
        (
            "direct",
            None,
            [("https://x.com/src/status/9", datetime(2025, 11, 11, 9, 0, tzinfo=UTC))],
            True,
        )
    ]
    assert db.query(Media).filter(Media.event_id == geo.id).count() == 0

    media = _source_media(db, geo.id)
    assert len(media) == 1
    assert media[0].kind == "image"
    assert media[0].sha256 and len(media[0].sha256) == 64


def test_each_mirror_lands_as_its_own_direct_source_after_the_declared_one(db, owner):
    """A mirror carries its URL only: no file, no post time, capture_device None."""
    sourced = _detection(
        source_url="https://x.com/src/status/9",
        secondary_source_urls=["https://t.me/channel/11", "https://www.youtube.com/watch?v=M1"],
    )
    outcome = _persist(db, owner=owner, detections=[sourced], fetch_media=_image_fetcher)
    geo = _row(db, outcome.created[0])
    assert _sources(geo) == [
        ("direct", None, [("https://x.com/src/status/9", None)], False),
        ("direct", None, [("https://t.me/channel/11", None)], False),
        ("direct", None, [("https://www.youtube.com/watch?v=M1", None)], False),
    ]


_EARTH = LinkSource(
    url="https://earth.google.com/web/@48.5,34.5,50a",
    role="context",
    capture_device="satellite",
    title="Google Earth",
)


def test_a_context_link_lands_as_a_context_source_with_its_device_and_title(db, owner):
    """A dated mirror keeps its post time; a context link keeps its role, capture device and title."""
    mirror = LinkSource(url="https://x.com/m/status/9", posted_at=datetime(2024, 5, 1, tzinfo=UTC))
    sourced = _detection(
        source_url="https://x.com/src/status/9", secondary_sources=[mirror, _EARTH]
    )
    outcome = _persist(db, owner=owner, detections=[sourced], fetch_media=_image_fetcher)
    geo = _row(db, outcome.created[0])
    assert [(es.role, es.source.capture_device, es.source.title) for es in geo.event_sources] == [
        ("direct", None, ""),
        ("direct", None, ""),
        ("context", "satellite", "Google Earth"),
    ]
    assert [link.posted_at for link in geo.sources[1].links] == [mirror.posted_at]


def test_a_re_import_rebuilds_a_mirror_the_resolution_now_reads_as_context(db, owner):
    """The re-import shape reads role, capture device and title, not only the links."""
    before = _detection(source_url="https://x.com/src/status/9", secondary_source_urls=[_EARTH.url])
    _persist(db, owner=owner, detections=[before], fetch_media=_image_fetcher)

    after = dataclasses.replace(before, secondary_sources=[_EARTH])
    outcome = _persist(db, owner=owner, detections=[after], fetch_media=_image_fetcher)

    assert len(outcome.updated) == 1
    geo = _row(db, outcome.updated[0])
    assert [(es.role, es.source.capture_device) for es in geo.event_sources] == [
        ("direct", None),
        ("context", "satellite"),
    ]


def test_a_file_on_a_context_source_is_no_footage(db, owner):
    """The footage warning reads direct and indirect sources only, as the publish floor does."""
    sourced = _detection(source_url="https://x.com/src/status/9", media=[_img()])
    outcome = _persist(db, owner=owner, detections=[sourced], fetch_media=_image_fetcher)
    assert SOURCE_FOOTAGE_MISSING not in outcome.warnings
    geo = _row(db, outcome.created[0])
    geo.event_sources[0].role = "context"
    db.commit()

    assert _write_warnings(db, [(geo.id, sourced)]) == {
        SOURCE_FOOTAGE_MISSING: 1,
        SOURCE_DATE_UNKNOWN: 1,
    }


def test_two_fetchable_source_media_store_one_file_on_the_declared_source(db, owner):
    # uq_media_source_id allows one file per source: the loop must stop after the first
    # success instead of raising IntegrityError on a second insert.
    def _both_fetcher(parsed: ParsedMedia) -> tuple[bytes, str]:
        if parsed.content_type.startswith("video/"):
            return b"\x00\x00\x00\x18ftypmp42fake", "video/mp4"
        return TINY_JPEG, "image/jpeg"

    video = ParsedMedia(kind="video", remote_url="https://video.twimg.com/v.mp4")
    sourced = _detection(media=[_img(), video], source_url="https://x.com/src/status/9")
    outcome = _persist(db, owner=owner, detections=[sourced], fetch_media=_both_fetcher)
    assert len(outcome.created) == 1 and outcome.failed == 0

    geo = _row(db, outcome.created[0])
    source_rows = _source_media(db, geo.id)
    assert len(source_rows) == 1
    assert source_rows[0].kind == "image"  # the first entry (photo) wins
    assert len(geo.sources) == 1


def test_media_less_detection_persists(db, owner):
    # Unlike a human submit, no media, source URL or source date is required or fabricated.
    outcome = _persist(db, owner=owner, detections=[_detection()], fetch_media=_missing_fetcher)
    assert len(outcome.created) == 1
    geo = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert geo.sources == []
    assert db.query(Media).filter(Media.event_id == geo.id).count() == 0


def test_a_pass_that_wrote_a_row_drops_the_points_cache(db, owner):
    """A ``draft`` row is public on landing, so the map cache must drop."""
    points_cache.set("points:whatever", b"[]")
    _persist(db, owner=owner, detections=[_detection()], fetch_media=_missing_fetcher)
    assert points_cache.get("points:whatever") is None


def test_a_pass_that_wrote_nothing_leaves_the_points_cache_alone(db, owner):
    """The invalidation follows the write, not the pass."""
    _persist(db, owner=owner, detections=[_detection()], fetch_media=_missing_fetcher)
    points_cache.set("points:whatever", b"[]")
    outcome = _persist(db, owner=owner, detections=[_detection()], fetch_media=_missing_fetcher)
    assert len(outcome.skipped) == 1
    assert points_cache.get("points:whatever") == b"[]"


@pytest.mark.parametrize(
    "takedown",
    [
        # A re-import must not resurrect an admin takedown or add a live twin.
        pytest.param({"deleted_at": datetime.now(UTC)}, id="soft-deleted"),
        # A takedown freezes the row: no overwrite, no second copy.
        pytest.param({"hidden_at": datetime.now(UTC)}, id="withheld"),
        # An owner reject (``closed``, version_no=0) is respected.
        pytest.param(
            {
                "status": "closed",
                "closed_at": datetime.now(UTC),
            },
            id="closed-detection",
        ),
    ],
)
def test_a_taken_down_pair_is_skipped(db, owner, takedown):
    _persist(db, owner=owner, detections=[_detection()], fetch_media=_missing_fetcher)
    geo = db.query(Event).filter(Event.owner_id == owner.id).one()
    for column, value in takedown.items():
        setattr(geo, column, value)
    db.commit()
    geo_id, stored_title = geo.id, geo.title

    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(title="Rewritten by the newer parser")],
        fetch_media=_missing_fetcher,
    )
    assert outcome.created == [] and len(outcome.skipped) == 1 and len(outcome.updated) == 0
    db.expire_all()
    rows = db.query(Event).filter(Event.owner_id == owner.id).all()
    assert [r.id for r in rows] == [geo_id]
    assert rows[0].title == stored_title
    assert {column: getattr(rows[0], column) for column in takedown} == takedown


def test_retracted_event_is_skipped(db, owner):
    """Closing a published row does not let a re-import reopen it as a fresh ``draft`` row."""
    _publish_the_default_pair(db, owner)
    geo = db.query(Event).filter(Event.owner_id == owner.id).one()
    geo_id, stored_title = geo.id, geo.title
    geo.status = "closed"
    geo.closed_at = datetime.now(UTC)
    geo.close_reason = "Wrong village"
    db.commit()

    outcome = _persist(db, owner=owner, detections=[_detection()], fetch_media=_missing_fetcher)
    assert outcome.created == [] and len(outcome.skipped) == 1 and len(outcome.updated) == 0

    db.expire_all()
    rows = db.query(Event).filter(Event.owner_id == owner.id).all()
    assert [r.id for r in rows] == [geo_id]
    assert rows[0].status == "closed"
    assert rows[0].title == stored_title


def test_a_detection_stays_at_version_0_while_re_imports_overwrite_it(db, owner):
    _persist(db, owner=owner, detections=[_detection()], fetch_media=_missing_fetcher)
    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(title="Rewritten by the newer parser")],
        fetch_media=_missing_fetcher,
    )
    assert len(outcome.updated) == 1
    db.expire_all()
    geo = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert geo.title == "Rewritten by the newer parser"
    assert geo.version_no == 0
    assert db.query(EventVersion).filter(EventVersion.event_id == geo.id).count() == 0


def test_a_published_detection_is_never_re_imported(db, owner):
    """Once a person saved a version (the publish files version 0), the import leaves it."""
    _persist(db, owner=owner, detections=[_detection()], fetch_media=_missing_fetcher)
    geo = db.query(Event).filter(Event.owner_id == owner.id).one()
    geo_id, stored_title = geo.id, geo.title
    versions.file_version(db, geo=geo, edited_by=owner, note=None)
    geo.status = STATUS_GEOLOCATED
    geo.geolocated_at = datetime.now(UTC)
    db.commit()

    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(title="Rewritten by the newer parser")],
        fetch_media=_missing_fetcher,
    )
    assert outcome.created == [] and outcome.skipped == [geo_id] and outcome.updated == []
    db.expire_all()
    row = db.get(Event, geo_id)
    assert row.title == stored_title
    assert row.version_no == 1


def test_the_import_writes_only_onto_version_0():
    """The rule reads the version, not only the status: a detection a person saved a version
    of is skipped too."""
    assert _row_disposition(Event(status=STATUS_DRAFT, version_no=0)) == "upsert"
    assert _row_disposition(Event(status=STATUS_DRAFT, version_no=1)) == "skip"


def test_same_source_and_coordinate_skips_across_provenance_urls(db, owner):
    # Delete-and-repost: two tweets declaring the same source at one coordinate are one event.
    first = _detection(url="https://x.com/own/status/1", source_url="https://t.me/chan/1")
    second = _detection(url="https://x.com/own/status/2", source_url="https://t.me/chan/1")
    _persist(db, owner=owner, detections=[first], fetch_media=_missing_fetcher)
    outcome = _persist(db, owner=owner, detections=[second], fetch_media=_missing_fetcher)
    assert outcome.created == [] and len(outcome.skipped) == 1
    assert db.query(Event).filter(Event.owner_id == owner.id).count() == 1


def test_a_corrected_source_url_still_matches_its_own_re_import(db, owner):
    """A hand-submitted row is matched by source URL, so the match must also read the versions.

    After the owner corrects the URL only the filed version still holds the original.
    """
    original = "https://t.me/chan/original"
    geo = make_event(
        db,
        author=owner,
        title="Human submit",
        occurred_date=date(2025, 11, 12),
        source_url="https://t.me/chan/corrected",
    )
    db.add(
        EventVersion(
            event_id=geo.id,
            version_no=1,
            edited_by_id=owner.id,
            snapshot={
                "sources": [
                    {
                        "role": "direct",
                        "capture_device": "smartphone",
                        "links": [
                            {
                                "url": original,
                                "posted_at": None,
                                "snapshot_url": None,
                                "archived_at": None,
                            }
                        ],
                        "media": None,
                    }
                ]
            },
        )
    )
    geo.version_no = 2
    db.commit()
    geo_id = geo.id

    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(url="https://x.com/own/status/77", source_url=original)],
        fetch_media=_missing_fetcher,
    )
    assert outcome.created == [] and len(outcome.skipped) == 1

    db.expire_all()
    assert [row.id for row in db.query(Event).filter(Event.owner_id == owner.id)] == [geo_id]


def test_same_source_different_coordinate_still_creates(db, owner):
    # One video can show two strikes: the source URL leg must not collapse them.
    first = _detection(url="https://x.com/own/status/1", source_url="https://t.me/chan/1")
    second = _detection(
        url="https://x.com/own/status/2", source_url="https://t.me/chan/1", lat=48.6, lng=34.6
    )
    _persist(db, owner=owner, detections=[first], fetch_media=_missing_fetcher)
    outcome = _persist(db, owner=owner, detections=[second], fetch_media=_missing_fetcher)
    assert len(outcome.created) == 1 and len(outcome.skipped) == 0
    assert db.query(Event).filter(Event.owner_id == owner.id).count() == 2


def test_sourceless_dtos_do_not_dedup_on_null_source(db, owner):
    # A detection with no source URL declares nothing, so it cannot collide.
    first = _detection(url="https://x.com/own/status/1")
    second = _detection(url="https://x.com/own/status/2")
    _persist(db, owner=owner, detections=[first], fetch_media=_missing_fetcher)
    outcome = _persist(db, owner=owner, detections=[second], fetch_media=_missing_fetcher)
    assert len(outcome.created) == 1 and len(outcome.skipped) == 0


def test_two_spellings_of_one_post_land_on_one_detection(db, owner):
    # The match anchor is the post id, not the URL (``twitter.com`` vs ``x.com``).
    _persist(
        db,
        owner=owner,
        detections=[_detection(url="https://x.com/own/status/7", title="First read")],
        fetch_media=_missing_fetcher,
    )
    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(url="https://twitter.com/Own/status/7", title="Second read")],
        fetch_media=_missing_fetcher,
    )
    assert len(outcome.updated) == 1 and outcome.created == []
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert row.title == "Second read"
    # Provenance is not the import's to move.
    assert row.detection.from_url == "https://x.com/own/status/7"


def test_an_archive_thread_then_a_bot_tag_on_its_tail_is_one_detection(db, owner):
    """Self-thread A, B, C with the coordinate in C: the export anchors on A, a bot tag on C on B.

    The match reads the threads' post ids, so one row results whichever entry ran first.
    """
    archive = _detection(
        url="https://x.com/own/status/101",
        thread_tweet_ids=(101, 102, 103),
        title="From the export",
    )
    _persist(
        db, owner=owner, detections=[archive], fetch_media=_missing_fetcher, origin=ORIGIN_X_ARCHIVE
    )

    tagged = _detection(
        url="https://x.com/own/status/102",
        thread_tweet_ids=(102, 103),
        title="From the tag",
    )
    outcome = _persist(
        db, owner=owner, detections=[tagged], fetch_media=_missing_fetcher, origin=ORIGIN_X_BOT
    )

    assert len(outcome.updated) == 1 and outcome.created == []
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert row.title == "From the tag"
    # Provenance and origin stay those of the first read.
    assert row.detection.from_url == "https://x.com/own/status/101"
    assert row.detection.thread_post_ids == [101, 102, 103]
    assert row.origin == ORIGIN_X_ARCHIVE


def test_a_bot_tag_then_the_archive_of_the_same_thread_is_one_detection(db, owner):
    """The reverse order of the archive-then-tag case."""
    tagged = _detection(
        url="https://x.com/own/status/102",
        thread_tweet_ids=(102, 103),
        title="From the tag",
    )
    _persist(
        db, owner=owner, detections=[tagged], fetch_media=_missing_fetcher, origin=ORIGIN_X_BOT
    )

    archive = _detection(
        url="https://x.com/own/status/101",
        thread_tweet_ids=(101, 102, 103),
        title="From the export",
    )
    outcome = _persist(
        db, owner=owner, detections=[archive], fetch_media=_missing_fetcher, origin=ORIGIN_X_ARCHIVE
    )

    assert len(outcome.updated) == 1 and outcome.created == []
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert row.title == "From the export"
    assert row.detection.from_url == "https://x.com/own/status/102"
    assert row.origin == ORIGIN_X_BOT


def test_two_threads_sharing_no_post_are_two_detections(db, owner):
    """Only an overlap matches: unrelated threads at one coordinate stay two rows."""
    first = _detection(url="https://x.com/own/status/201", thread_tweet_ids=(201, 202))
    second = _detection(url="https://x.com/own/status/301", thread_tweet_ids=(301, 302))
    _persist(db, owner=owner, detections=[first], fetch_media=_missing_fetcher)
    outcome = _persist(db, owner=owner, detections=[second], fetch_media=_missing_fetcher)

    assert len(outcome.created) == 1 and outcome.updated == []
    assert db.query(Event).filter(Event.owner_id == owner.id).count() == 2


@pytest.mark.parametrize(
    ("origin", "tweet_id"),
    [(ORIGIN_X_BOT, 401), (ORIGIN_X_ARCHIVE, 403)],
)
def test_the_entry_that_produced_a_detection_is_stamped_on_the_row(db, owner, origin, tweet_id):
    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(url=f"https://x.com/own/status/{tweet_id}")],
        fetch_media=_missing_fetcher,
        origin=origin,
    )
    [row_id] = outcome.created
    row = _row(db, row_id)
    assert row.origin == origin


def test_detected_detection_is_upserted_in_place(db, owner):
    # A newer parse lands on the same row; its identity fields survive.
    _persist(db, owner=owner, detections=[_detection()], fetch_media=_missing_fetcher)
    stored = db.query(Event).filter(Event.owner_id == owner.id).one()
    before = {
        "id": stored.id,
        "owner_id": stored.owner_id,
        "created_at": stored.created_at,
        "drafted_at": stored.drafted_at,
    }
    provenance = stored.detection.from_url
    assert stored.sources == []

    richer = _detection(
        title="Depot hit, Shebekino",
        proof_text="Depot hit, Shebekino\nGeolocated by analyst",
        source_url="https://t.me/channel/42",
        source_posted_at=datetime(2025, 11, 11, 9, 0, tzinfo=UTC),
        secondary_source_urls=["https://www.youtube.com/watch?v=M1"],
        media=[_img()],
    )
    outcome = _persist(db, owner=owner, detections=[richer], fetch_media=_image_fetcher)
    assert outcome.created == [] and len(outcome.updated) == 1 and len(outcome.skipped) == 0

    db.expire_all()
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert {k: getattr(row, k) for k in before} == before
    assert row.detection.from_url == provenance
    assert row.status == STATUS_DRAFT
    # Import-owned fields are overwritten.
    assert row.title == "Depot hit, Shebekino"
    assert _sources(row) == [
        (
            "direct",
            None,
            [("https://t.me/channel/42", datetime(2025, 11, 11, 9, 0, tzinfo=UTC))],
            True,
        ),
        ("direct", None, [("https://www.youtube.com/watch?v=M1", None)], False),
    ]
    assert html_text(row.proof).split("\n")[0] == "Depot hit, Shebekino"
    assert db.query(Media).filter(Media.event_id == row.id).count() == 0


def test_a_re_import_whose_fetch_comes_back_short_keeps_the_stored_media(db, owner):
    """A failed fetch (CDN outage) must not read as the post losing its media."""
    _persist(
        db,
        owner=owner,
        detections=[_detection(media=[_img()], proof_media=[_img()])],
        fetch_media=_image_fetcher,
    )
    stored = db.query(Event).filter(Event.owner_id == owner.id).one()
    before = _all_media(stored)
    keys = {get_storage().key_from_url(url) for _role, url, _sha in before}
    assert len(before) == 2

    outcome = _persist(
        db,
        owner=owner,
        # A newer title gives the write path something to update.
        detections=[_detection(media=[_img()], proof_media=[_img()], title="Corrected wording")],
        fetch_media=_missing_fetcher,
    )
    assert len(outcome.updated) == 1

    db.expire_all()
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert row.title == "Corrected wording"
    assert _all_media(row) == before
    for key in keys:
        assert key is not None and stored_bytes(key)
    assert extract_image_srcs(row.proof) == [
        url for role, url, _sha in sorted(before) if role == "proof"
    ]


def test_a_re_import_that_only_loses_its_media_moves_nothing(db, owner):
    """With nothing else to write, the row is untouched and counted skipped."""
    _persist(db, owner=owner, detections=[_detection(media=[_img()])], fetch_media=_image_fetcher)
    db.expire_all()
    stored = db.query(Event).filter(Event.owner_id == owner.id).one()
    updated_at = stored.updated_at

    outcome = _persist(
        db, owner=owner, detections=[_detection(media=[_img()])], fetch_media=_missing_fetcher
    )
    assert outcome.updated == [] and outcome.skipped == [stored.id]

    db.expire_all()
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert row.updated_at == updated_at
    assert [source.media is not None for source in row.sources] == [True]
    assert row.media == []


def test_the_warnings_count_the_rows_the_pass_wrote(db, owner):
    """Two detections, one already published: only the one that landed is counted."""
    _publish_the_default_pair(db, owner)

    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(), _detection(lat=50.0, lng=30.0, url="https://x.com/own/status/2")],
        fetch_media=_missing_fetcher,
    )

    assert len(outcome.created) == 1 and len(outcome.skipped) == 1
    assert outcome.warnings == {SOURCE_FOOTAGE_MISSING: 1, SOURCE_DATE_UNKNOWN: 1}


def test_upsert_rewrites_proof_media_and_the_body_that_carries_it(db, owner):
    # The proof body and the media rows must move together, or the body points at a swept object.
    _persist(
        db, owner=owner, detections=[_detection(proof_media=[_img()])], fetch_media=_image_fetcher
    )
    stored = db.query(Event).filter(Event.owner_id == owner.id).one()
    old_src = extract_image_srcs(stored.proof)[-1]

    def other_image(_parsed: ParsedMedia) -> tuple[bytes, str]:
        return OTHER_JPEG, "image/jpeg"

    outcome = _persist(
        db, owner=owner, detections=[_detection(proof_media=[_img()])], fetch_media=other_image
    )
    assert len(outcome.updated) == 1

    db.expire_all()
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    new_src = extract_image_srcs(row.proof)[-1]
    assert new_src != old_src
    rows = db.query(Media).filter(Media.event_id == row.id).all()
    assert [m.storage_url for m in rows] == [new_src]


def _with_derivatives(key: str) -> set[str]:
    return {key, derivative_key(key, "hero"), derivative_key(key, "thumb")}


def _import_source_and_proof(db, owner: User, fetch_media=_image_fetcher) -> Event:
    _persist(
        db,
        owner=owner,
        detections=[_detection(media=[_img()], proof_media=[_img()])],
        fetch_media=fetch_media,
    )
    db.expire_all()
    return db.query(Event).filter(Event.owner_id == owner.id).one()


def _stored_keys_of(db, row: Event) -> tuple[str, str]:
    """``(source key, proof key)`` of a row holding one of each."""
    [source] = _source_media(db, row.id)
    [proof] = row.media
    return storage_key(source.storage_url), storage_key(proof.storage_url)


def _store_proof_derivatives(row: Event) -> None:
    """Stage hero and thumbnail keys beside each proof image: a sweep must take them whatever
    wrote them."""
    for media in row.media:
        key = storage_key(media.storage_url)
        for suffix in ("hero", "thumb"):
            store_bytes(TINY_JPEG, derivative_key(key, suffix))


def test_an_imported_proof_image_is_stored_without_derivatives(db, owner):
    """Only the source image gets the hero and thumbnail its renders read."""
    row = _import_source_and_proof(db, owner)

    source_key, proof_key = _stored_keys_of(db, row)
    assert stored_keys() == _with_derivatives(source_key) | {proof_key}


@pytest.mark.parametrize("erasure", ["event", "user", "purge"])
def test_every_erasure_path_leaves_no_stored_object(db, owner, admin_user, erasure):
    """Hard delete of the event, of its owner, and the detection purge each sweep every
    original and every derivative, whatever the media's role."""
    row = _import_source_and_proof(db, owner)
    _store_proof_derivatives(row)
    source_key, proof_key = _stored_keys_of(db, row)
    assert stored_keys() == _with_derivatives(source_key) | _with_derivatives(proof_key)

    if erasure == "event":
        admin.hard_delete_event(db, actor_id=admin_user.id, event_id=row.id)
    elif erasure == "user":
        admin.hard_delete_user(db, actor_id=admin_user.id, user_id=owner.id)
    else:
        admin.purge_draft_events(db, actor_id=admin_user.id, user_id=owner.id)

    assert stored_keys() == set()


def test_a_re_import_sweeps_every_object_of_the_media_it_replaces(db, owner):
    row = _import_source_and_proof(db, owner)
    _store_proof_derivatives(row)
    [old_source] = _source_media(db, row.id)
    old_sha256 = old_source.sha256

    def other_image(_parsed: ParsedMedia) -> tuple[bytes, str]:
        return OTHER_JPEG, "image/jpeg"

    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(media=[_img()], proof_media=[_img()])],
        fetch_media=other_image,
    )
    assert len(outcome.updated) == 1

    db.expire_all()
    [fresh_source] = _source_media(db, row.id)
    assert fresh_source.sha256 != old_sha256
    source_key, proof_key = _stored_keys_of(db, _row(db, row.id))
    assert stored_keys() == _with_derivatives(source_key) | {proof_key}


def test_upsert_matched_through_the_source_url_leg(db, owner):
    # Delete-and-repost: the second post updates the first one's detection.
    first = _detection(url="https://x.com/own/status/1", source_url="https://t.me/chan/1")
    _persist(db, owner=owner, detections=[first], fetch_media=_missing_fetcher)
    stored_id = db.query(Event).filter(Event.owner_id == owner.id).one().id

    second = _detection(
        url="https://x.com/own/status/2",
        source_url="https://t.me/chan/1",
        title="Corrected wording",
    )
    outcome = _persist(db, owner=owner, detections=[second], fetch_media=_missing_fetcher)
    assert outcome.created == [] and len(outcome.updated) == 1

    db.expire_all()
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert row.id == stored_id
    assert row.title == "Corrected wording"
    assert row.detection.from_url == "https://x.com/own/status/1"


def test_upsert_drops_a_snapshot_of_a_source_url_the_row_no_longer_declares(db, owner):
    # An archived copy must not outlive the source URL it was filed for.
    first = _detection(source_url="https://t.me/chan/1")
    _persist(db, owner=owner, detections=[first], fetch_media=_missing_fetcher)
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    [link] = row.sources[0].links
    link.snapshot_url = "https://web.archive.org/web/20260101120000/https://t.me/chan/1"
    link.archive_provider = "wayback"
    link.archived_at = datetime.now(UTC)
    db.commit()

    moved = _detection(source_url="https://t.me/chan/2")
    outcome = _persist(db, owner=owner, detections=[moved], fetch_media=_missing_fetcher)
    assert len(outcome.updated) == 1

    db.expire_all()
    fresh = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert _sources(fresh) == [("direct", None, [("https://t.me/chan/2", None)], False)]
    assert fresh.sources[0].links[0].snapshot_url is None
    assert db.query(SourceLink).filter(SourceLink.url == "https://t.me/chan/1").count() == 0


def test_upsert_whose_source_links_moved_keeps_the_unchanged_file(db, owner):
    """The sources are rebuilt around the stored object: no re-upload, no sweep."""
    _persist(
        db,
        owner=owner,
        detections=[_detection(source_url="https://t.me/chan/1", media=[_img()])],
        fetch_media=_image_fetcher,
    )
    stored = db.query(Event).filter(Event.owner_id == owner.id).one()
    [old] = _source_media(db, stored.id)
    old_url, old_sha = old.storage_url, old.sha256
    before_objects = stored_keys()

    moved = _detection(
        source_url="https://t.me/chan/2",
        secondary_source_urls=["https://www.youtube.com/watch?v=M1"],
        media=[_img()],
    )
    outcome = _persist(db, owner=owner, detections=[moved], fetch_media=_image_fetcher)
    assert len(outcome.updated) == 1

    db.expire_all()
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert _sources(row) == [
        ("direct", None, [("https://t.me/chan/2", None)], True),
        ("direct", None, [("https://www.youtube.com/watch?v=M1", None)], False),
    ]
    assert [(m.storage_url, m.sha256) for m in _source_media(db, row.id)] == [(old_url, old_sha)]
    assert stored_keys() == before_objects


def test_reimporting_the_same_detection_twice_writes_nothing(db, owner):
    # Idempotence: no field churn, re-upload, new objects, or ``updated_at`` move.
    detection = _detection(
        source_url="https://t.me/chan/1",
        secondary_sources=[
            LinkSource(url="https://x.com/m/status/9", posted_at=datetime(2024, 5, 1, tzinfo=UTC)),
            _EARTH,
        ],
        media=[_img()],
        proof_media=[_img()],
    )
    _persist(db, owner=owner, detections=[detection], fetch_media=_image_fetcher)
    stored = db.query(Event).filter(Event.owner_id == owner.id).one()
    before_updated_at = stored.updated_at
    before_sources = [source.id for source in stored.sources]
    before_media = _all_media(stored)
    before_objects = stored_keys()

    outcome = _persist(db, owner=owner, detections=[detection], fetch_media=_image_fetcher)
    assert outcome.created == [] and len(outcome.updated) == 0 and len(outcome.skipped) == 1

    db.expire_all()
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert row.updated_at == before_updated_at
    assert [source.id for source in row.sources] == before_sources
    assert _all_media(row) == before_media
    assert stored_keys() == before_objects


def test_a_backfill_refuses_an_owner_with_no_linked_handle(db, owner):
    """Never fall back onto the username (it may be someone else's on X).

    Backstop behind the worker's gate in ``archive_jobs.process``.
    """
    owner.x_handle = None
    db.commit()

    with pytest.raises(ValueError):
        backfill_from_archive(db, owner=owner, archive_dir=SYNTHETIC_ARCHIVE)
    assert db.query(Event).filter(Event.owner_id == owner.id).all() == []


def test_thread_media_fetched_and_prepared_once_across_coordinates(db, owner):
    # Two coordinates from one post: two rows, one fetch of the shared image.
    calls = {"n": 0}

    def counting_fetcher(_parsed: ParsedMedia) -> tuple[bytes, str]:
        calls["n"] += 1
        return TINY_JPEG, "image/jpeg"

    img = _img()
    detections = [
        _detection(lat=48.5, lng=34.5, url="https://x.com/own/status/9", media=[img]),
        _detection(lat=50.0, lng=30.0, url="https://x.com/own/status/9", media=[img]),
    ]
    outcome = _persist(db, owner=owner, detections=detections, fetch_media=counting_fetcher)
    assert len(outcome.created) == 2
    assert calls["n"] == 1  # fetched once, shared across both coordinate rows
    assert [len(_source_media(db, geo_id)) for geo_id in outcome.created] == [1, 1]


def test_unusable_media_is_skipped_and_detection_still_persists(db, owner):
    # An undecodable image leaves the detection media-incomplete, not failed.
    def bad_image_fetcher(_parsed: ParsedMedia) -> tuple[bytes, str]:
        return b"this is not a real image", "image/jpeg"

    outcome = _persist(
        db, owner=owner, detections=[_detection(media=[_img()])], fetch_media=bad_image_fetcher
    )
    assert len(outcome.created) == 1 and outcome.failed == 0
    geo = db.query(Event).filter(Event.owner_id == owner.id).one()
    assert geo.sources == []
    assert db.query(Media).filter(Media.event_id == geo.id).count() == 0


def test_over_cap_media_is_skipped_and_detection_still_persists(db, owner, monkeypatch):
    # Over ``max_image_size`` raises the same ``ValueError`` as an undecodable image.
    # Only the dropped source photo warns (``source_footage_missing``).
    monkeypatch.setattr(settings, "max_image_size", len(TINY_JPEG) - 1)

    def over_cap_fetcher(_parsed: ParsedMedia) -> tuple[bytes, str]:
        return TINY_JPEG, "image/jpeg"

    detection = _detection(
        source_url="https://t.me/chan/42",
        source_posted_at=datetime(2025, 11, 11, 8, 0, tzinfo=UTC),
        media=[_img()],
        # A distinct URL: the fetch cache keys on it.
        proof_media=[ParsedMedia(kind="image", remote_url="https://pbs.twimg.com/media/y.jpg")],
    )
    outcome = _persist(db, owner=owner, detections=[detection], fetch_media=over_cap_fetcher)

    assert len(outcome.created) == 1 and outcome.failed == 0
    assert outcome.warnings == {SOURCE_FOOTAGE_MISSING: 1}
    row = _row(db, outcome.created[0])
    assert _sources(row) == [
        (
            "direct",
            None,
            [("https://t.me/chan/42", datetime(2025, 11, 11, 8, 0, tzinfo=UTC))],
            False,
        )
    ]
    assert db.query(Media).filter(Media.event_id == row.id).count() == 0
    assert not extract_image_srcs(row.proof)


def test_failed_detection_is_isolated_not_lost(db, owner, monkeypatch):
    # A mid-persist failure is rolled back and counted; the others still land.
    def boom(*_a, **_k):
        raise RuntimeError("upload exploded")

    monkeypatch.setattr("app.services.detection.upload_prepared_media", boom)

    bad = _detection(lat=48.5, lng=34.5, url="https://x.com/own/status/11", media=[_img()])
    good = _detection(lat=50.0, lng=30.0, url="https://x.com/own/status/12")  # no media
    outcome = _persist(db, owner=owner, detections=[bad, good], fetch_media=_image_fetcher)
    assert outcome.failed == 1
    assert len(outcome.created) == 1
    assert db.query(Event).filter(Event.owner_id == owner.id).count() == 1


_SOURCED = {"source_url": "https://t.me/chan/42", "source_posted_at": None}


@pytest.mark.parametrize(
    ("detection_kw", "fetch_media", "warnings", "expected"),
    [
        # A declared source that stored no file and has an unknown post date warns.
        pytest.param(
            _SOURCED,
            _missing_fetcher,
            [],
            {SOURCE_FOOTAGE_MISSING: 1, SOURCE_DATE_UNKNOWN: 1},
            id="no-footage-no-date",
        ),
        # An upstream failure differs from a source with no footage: a re-run may fill it.
        pytest.param(
            {**_SOURCED, "source_fetch_failed": True},
            _missing_fetcher,
            [],
            {SOURCE_FETCH_FAILED: 1, SOURCE_DATE_UNKNOWN: 1},
            id="unreachable-source-may-come-back",
        ),
        pytest.param(
            {**_SOURCED, "source_posted_at": datetime(2025, 11, 11, 8, 0, tzinfo=UTC)},
            _image_fetcher,
            [],
            {},
            id="footage-and-date-warn-about-neither",
        ),
        # A source-less detection already says why there is no footage or date.
        pytest.param(
            {},
            _missing_fetcher,
            [SOURCE_MISSING],
            {SOURCE_MISSING: 1},
            id="empty-source-slot-suppresses-footage-and-date",
        ),
    ],
)
def test_the_source_warnings_a_pass_counts(
    db, owner, detection_kw, fetch_media, warnings, expected
):
    detection = _detection(media=[_img()], **detection_kw)
    if warnings:
        detection = dataclasses.replace(detection, warnings=warnings)
    outcome = _persist(db, owner=owner, detections=[detection], fetch_media=fetch_media)
    assert len(outcome.created) == 1
    assert outcome.warnings == expected


def test_media_already_on_another_event_warns_once_per_row(db, owner):
    """Exact sha256 match against events outside the pass; the pass's own rows do not flag each other."""
    first = _persist(
        db, owner=owner, detections=[_detection(proof_media=[_img()])], fetch_media=_image_fetcher
    )
    assert len(first.created) == 1
    assert DUPLICATE_MEDIA not in first.warnings

    second = _persist(
        db,
        owner=owner,
        detections=[
            _detection(url="https://x.com/own/status/2", lat=49.5, proof_media=[_img()]),
            _detection(url="https://x.com/own/status/3", lat=50.5, proof_media=[_img()]),
        ],
        fetch_media=_image_fetcher,
    )
    assert len(second.created) == 2
    assert second.warnings[DUPLICATE_MEDIA] == 2


def test_a_source_file_already_on_another_event_warns(db, owner):
    """The duplicate check reads source files as well as proof images."""
    _persist(db, owner=owner, detections=[_detection(media=[_img()])], fetch_media=_image_fetcher)

    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(url="https://x.com/own/status/2", lat=49.5, media=[_img()])],
        fetch_media=_image_fetcher,
    )
    assert len(outcome.created) == 1
    assert outcome.warnings[DUPLICATE_MEDIA] == 1


def _other_image(_parsed: ParsedMedia) -> tuple[bytes, str]:
    return OTHER_JPEG, "image/jpeg"


def _sibling(lat: float, **kw) -> Detection:
    """One coordinate of the default post, with footage, a mirror and a proof image."""
    return _detection(
        lat=lat,
        source_url="https://t.me/chan/1",
        secondary_source_urls=["https://www.youtube.com/watch?v=M1"],
        media=[_img()],
        proof_media=[ParsedMedia(kind="image", remote_url="https://pbs.twimg.com/media/p.jpg")],
        **kw,
    )


def _source_ids(db, event_id: uuid.UUID) -> list[uuid.UUID]:
    return [es.source_id for es in _row(db, event_id).event_sources]


def _object_keys() -> set[str]:
    """The stored originals, derivatives left out."""
    return {key for key in stored_keys() if not key.endswith(("_hero.jpg", "_thumb.jpg"))}


def test_the_coordinates_of_one_post_cite_one_source_and_one_stored_file(db, owner):
    outcome = _persist(
        db, owner=owner, detections=[_sibling(48.5), _sibling(49.5)], fetch_media=_image_fetcher
    )
    first, second = outcome.created

    assert _source_ids(db, first) == _source_ids(db, second)
    assert db.query(Source).filter(Source.owner_id == owner.id).count() == 2
    proof_urls = {
        m.storage_url for m in db.query(Media).filter(Media.event_id.in_([first, second]))
    }
    assert len(proof_urls) == 1
    # One footage object with its derivatives, one proof image.
    assert len(_object_keys()) == 2
    assert DUPLICATE_MEDIA not in outcome.warnings


def test_a_later_pass_of_the_same_post_cites_the_sources_it_already_holds(db, owner):
    [first] = _persist(
        db, owner=owner, detections=[_sibling(48.5)], fetch_media=_image_fetcher
    ).created
    before = stored_keys()

    outcome = _persist(
        db, owner=owner, detections=[_sibling(48.5), _sibling(49.5)], fetch_media=_image_fetcher
    )
    [second] = outcome.created

    assert _source_ids(db, second) == _source_ids(db, first)
    assert stored_keys() == before


def test_a_new_detection_never_cites_a_superseded_version_of_a_sibling_source(db, owner):
    head = Source(
        owner_id=owner.id,
        version_no=2,
        links=[SourceLink(url="https://t.me/chan/1-edited")],
    )
    db.add(head)
    db.flush()
    version = Source(
        owner_id=owner.id,
        head_id=head.id,
        links=[SourceLink(url="https://t.me/chan/1")],
    )
    db.add(version)
    db.flush()
    published = make_event(
        db,
        author=owner,
        source_url=None,
        detected_from_url="https://x.com/own/status/1",
        sources=[EventSource(role="direct", position=0, source=version)],
    )
    published.detection.from_post_id = 1
    db.commit()
    version_id, head_id = version.id, head.id

    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(lat=49.5, source_url="https://t.me/chan/1")],
        fetch_media=_missing_fetcher,
    )
    [created] = outcome.created

    db.expire_all()
    cited = db.query(Source).filter(Source.id.in_(_source_ids(db, created))).all()
    assert cited and all(source.head_id is None for source in cited)
    assert version_id not in _source_ids(db, created)
    kept = db.get(Source, version_id)
    assert (kept.head_id, [sl.url for sl in kept.links]) == (head_id, ["https://t.me/chan/1"])


def test_a_new_detection_never_cites_a_withheld_sibling_source(db, owner):
    [first] = _persist(
        db, owner=owner, detections=[_sibling(48.5)], fetch_media=_image_fetcher
    ).created
    withheld = set(_source_ids(db, first))
    db.query(Source).filter(Source.id.in_(withheld)).update(
        {Source.hidden_at: datetime.now(UTC)}, synchronize_session=False
    )
    db.commit()

    [second] = _persist(
        db, owner=owner, detections=[_sibling(49.5)], fetch_media=_image_fetcher
    ).created

    assert not withheld & set(_source_ids(db, second))


def test_another_post_by_same_owner_reuses_sources_and_warns_duplicate_media(db, owner):
    """Another post by the same analyst cites the owner's existing sources without copying files."""
    [first] = _persist(
        db, owner=owner, detections=[_sibling(48.5)], fetch_media=_image_fetcher
    ).created
    before_source_count = db.query(Source).filter(Source.owner_id == owner.id).count()
    before_source_urls = {m.storage_url for m in _source_media(db, first)}

    outcome = _persist(
        db,
        owner=owner,
        detections=[_sibling(49.5, url="https://x.com/own/status/2")],
        fetch_media=_image_fetcher,
    )
    [second] = outcome.created

    assert _source_ids(db, second) == _source_ids(db, first)
    assert db.query(Source).filter(Source.owner_id == owner.id).count() == before_source_count
    assert {m.storage_url for m in _source_media(db, second)} == before_source_urls
    assert outcome.warnings[DUPLICATE_MEDIA] == 1
    assert DUPLICATE_SOURCE not in outcome.warnings


def test_a_re_import_with_new_footage_moves_every_sibling_to_one_new_source(db, owner):
    first, second = _persist(
        db, owner=owner, detections=[_sibling(48.5), _sibling(49.5)], fetch_media=_image_fetcher
    ).created
    old_ids = _source_ids(db, first)

    outcome = _persist(
        db, owner=owner, detections=[_sibling(48.5), _sibling(49.5)], fetch_media=_other_image
    )
    assert sorted(outcome.updated) == sorted([first, second])

    db.expire_all()
    new_ids = _source_ids(db, first)
    assert new_ids == _source_ids(db, second)
    # The footage moved to a new source; the unchanged mirror stays cited.
    assert new_ids[0] != old_ids[0] and new_ids[1] == old_ids[1]
    assert db.query(Source).filter(Source.id == old_ids[0]).count() == 0
    assert len(_object_keys()) == 2


def test_a_re_import_of_one_sibling_leaves_the_source_the_other_cites(db, owner):
    """The re-imported row moves to a new source; the sibling keeps its source, links and file."""
    first, second = _persist(
        db, owner=owner, detections=[_sibling(48.5), _sibling(49.5)], fetch_media=_image_fetcher
    ).created
    shared = _source_ids(db, second)
    [footage] = _source_media(db, second)
    kept_url, before = footage.storage_url, stored_keys()

    outcome = _persist(db, owner=owner, detections=[_sibling(48.5)], fetch_media=_other_image)
    assert outcome.updated == [first]

    db.expire_all()
    assert _source_ids(db, first)[0] != shared[0]
    assert _source_ids(db, second) == shared
    assert _sources(_row(db, second)) == [
        ("direct", None, [("https://t.me/chan/1", None)], True),
        ("direct", None, [("https://www.youtube.com/watch?v=M1", None)], False),
    ]
    assert [m.storage_url for m in _source_media(db, second)] == [kept_url]
    assert before < stored_keys()


def test_a_re_import_whose_links_moved_leaves_the_source_a_sibling_cites(db, owner):
    first, second = _persist(
        db, owner=owner, detections=[_sibling(48.5), _sibling(49.5)], fetch_media=_image_fetcher
    ).created
    shared = _source_ids(db, second)
    before = stored_keys()

    # Changing only the declared URL while keeping identical media keeps citing the shared footage head.
    same_footage = dataclasses.replace(_sibling(48.5), source_url="https://t.me/chan/2")
    assert _persist(
        db, owner=owner, detections=[same_footage], fetch_media=_image_fetcher
    ).skipped == [first]

    # Moving a link-only mirror URL creates a new v0 mirror while leaving the sibling untouched.
    moved_mirror = dataclasses.replace(
        _sibling(48.5),
        secondary_sources=[LinkSource(url="https://www.youtube.com/watch?v=M2")],
    )
    assert _persist(
        db, owner=owner, detections=[moved_mirror], fetch_media=_image_fetcher
    ).updated == [first]

    db.expire_all()
    declared, mirror = _source_ids(db, first)
    assert declared == shared[0] and mirror not in shared
    assert _source_ids(db, second) == shared
    assert {m.storage_url for m in _source_media(db, first)} == {
        m.storage_url for m in _source_media(db, second)
    }
    assert stored_keys() == before


@pytest.mark.parametrize("erasure", ["soft", "hard"])
def test_deleting_one_sibling_keeps_the_source_and_file_the_other_cites(
    db, owner, admin_user, erasure
):
    first, second = _persist(
        db, owner=owner, detections=[_sibling(48.5), _sibling(49.5)], fetch_media=_image_fetcher
    ).created
    shared = _source_ids(db, second)
    before = stored_keys()

    if erasure == "soft":
        admin.soft_delete_event(db, actor_id=admin_user.id, event_id=first)
    else:
        admin.hard_delete_event(db, actor_id=admin_user.id, event_id=first)

    db.expire_all()
    assert _source_ids(db, second) == shared
    assert stored_keys() == before

    admin.hard_delete_event(db, actor_id=admin_user.id, event_id=second)
    if erasure == "hard":
        assert stored_keys() == set()


def test_detection_creates_v0_sources_and_reimport_never_deletes_v1_sources(db, owner):
    _persist(
        db,
        owner=owner,
        detections=[_detection(source_url="https://t.me/v0check/1", media=[_img()])],
        fetch_media=_image_fetcher,
    )
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    [source] = row.sources
    assert source.version_no == 0
    v0_id = source.id

    # Re-import replaces an unused v0 source and deletes the replaced v0 head.
    _persist(
        db,
        owner=owner,
        detections=[_detection(source_url="https://t.me/v0check/2", media=[_img()])],
        fetch_media=_image_fetcher,
    )
    db.expire_all()
    assert db.get(Source, v0_id) is None
    row = db.query(Event).filter(Event.owner_id == owner.id).one()
    [replacement] = row.sources
    assert replacement.version_no == 0
    validated_id = replacement.id

    # Once the analyst validates the source to v1, a subsequent re-import does not mutate or delete it.
    replacement.version_no = 1
    db.commit()
    outcome = _persist(
        db,
        owner=owner,
        detections=[_detection(source_url="https://t.me/v0check/3", media=[_img()])],
        fetch_media=_image_fetcher,
    )
    assert outcome.skipped == [row.id]
    db.expire_all()
    kept = db.get(Source, validated_id)
    assert kept is not None
    assert kept.version_no == 1
    assert [sl.url for sl in kept.links] == ["https://t.me/v0check/2"]

    # Even when re-imported with different footage, the v1 source and its media object survive.
    kept_key = storage_key(kept.media.storage_url)
    changed = _persist(
        db,
        owner=owner,
        detections=[_detection(source_url="https://t.me/v0check/3", media=[_img()])],
        fetch_media=_other_image,
    )
    assert changed.updated == [row.id]
    db.expire_all()
    survived = db.get(Source, validated_id)
    assert survived is not None
    assert survived.version_no == 1
    assert kept_key in stored_keys()
    assert _source_ids(db, row.id) != [validated_id]


def test_same_owner_media_dedup_prefers_v1_over_v0_then_oldest_and_matches_original_sha256(
    db, owner
):
    from app.services.storage import content_sha256, prepare_media

    prepared = prepare_media(TINY_JPEG, "image/jpeg", produce_derivatives=False)
    cleaned_sha = content_sha256(prepared.cleaned)
    raw_sha = prepared.original_sha256
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)

    older_v0 = Source(
        owner_id=owner.id,
        version_no=0,
        title="Older v0",
        created_at=t0,
        links=[SourceLink(url="https://t.me/rank/v0")],
        media=Media(
            storage_url="https://cdn.example/v0.jpg",
            kind="image",
            sha256=cleaned_sha,
            mime="image/jpeg",
        ),
    )
    first_v1 = Source(
        owner_id=owner.id,
        version_no=1,
        title="First v1",
        created_at=t0 + timedelta(hours=1),
        links=[SourceLink(url="https://t.me/rank/v1-old")],
        media=Media(
            storage_url="https://cdn.example/v1-old.jpg",
            kind="image",
            sha256=cleaned_sha,
            mime="image/jpeg",
        ),
    )
    newer_v1 = Source(
        owner_id=owner.id,
        version_no=1,
        title="Newer v1",
        created_at=t0 + timedelta(hours=2),
        links=[SourceLink(url="https://t.me/rank/v1-new")],
        media=Media(
            storage_url="https://cdn.example/v1-new.jpg",
            kind="image",
            sha256=cleaned_sha,
            mime="image/jpeg",
        ),
    )
    db.add_all([older_v0, first_v1, newer_v1])
    db.commit()
    before_keys = stored_keys()

    [created] = _persist(
        db,
        owner=owner,
        detections=[
            _detection(
                url="https://x.com/own/status/101",
                source_url="https://t.me/rank/new-link",
                media=[_img()],
            )
        ],
        fetch_media=_image_fetcher,
    ).created
    assert _source_ids(db, created) == [first_v1.id]
    assert stored_keys() == before_keys

    # Also match via original_sha256 when a stored head holds a different cleaned sha256.
    other_prepared = prepare_media(OTHER_JPEG, "image/jpeg", produce_derivatives=False)
    orig_match = Source(
        owner_id=owner.id,
        version_no=1,
        title="Original digest head",
        links=[SourceLink(url="https://t.me/orig/1")],
        media=Media(
            storage_url="https://cdn.example/orig.jpg",
            kind="image",
            sha256="a" * 64,
            original_sha256=other_prepared.original_sha256,
            mime="image/jpeg",
        ),
    )
    db.add(orig_match)
    db.commit()
    assert raw_sha  # sanity check original_sha256 is populated

    [created_orig] = _persist(
        db,
        owner=owner,
        detections=[
            _detection(
                url="https://x.com/own/status/102",
                lat=49.2,
                source_url="https://t.me/orig/mirror",
                media=[_img()],
            )
        ],
        fetch_media=_other_image,
    ).created
    assert _source_ids(db, created_orig) == [orig_match.id]
    assert stored_keys() == before_keys


def test_same_owner_url_dedup_normalizes_prefers_v1_and_guards_distinct_media(db, owner):
    from app.services.storage import content_sha256, prepare_media

    sha_a = content_sha256(
        prepare_media(TINY_JPEG, "image/jpeg", produce_derivatives=False).cleaned
    )
    sha_b = content_sha256(
        prepare_media(OTHER_JPEG, "image/jpeg", produce_derivatives=False).cleaned
    )
    t0 = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)

    v0_link = Source(
        owner_id=owner.id,
        version_no=0,
        created_at=t0,
        links=[SourceLink(url="http://example.com/post/55")],
    )
    v1_link = Source(
        owner_id=owner.id,
        version_no=1,
        created_at=t0 + timedelta(hours=1),
        title="Curated link source",
        links=[SourceLink(url="https://www.Example.COM/post/55/")],
    )
    db.add_all([v0_link, v1_link])
    db.commit()

    # Link-only ingestion matches the normalized URL and picks v1 over older v0.
    res_link = _persist(
        db,
        owner=owner,
        detections=[
            _detection(
                url="https://x.com/own/status/201",
                source_url="https://example.com/post/55",
            )
        ],
        fetch_media=_missing_fetcher,
    )
    assert _source_ids(db, res_link.created[0]) == [v1_link.id]

    # Candidate with media never merges onto an existing head holding different media on URL alone.
    media_head_a = Source(
        owner_id=owner.id,
        version_no=1,
        title="First photo",
        links=[SourceLink(url="https://t.me/album/9")],
        media=Media(
            storage_url="https://cdn.example/album-a.jpg",
            kind="image",
            sha256=sha_a,
            mime="image/jpeg",
        ),
    )
    db.add(media_head_a)
    db.commit()

    res_diff_media = _persist(
        db,
        owner=owner,
        detections=[
            _detection(
                url="https://x.com/own/status/202",
                lat=49.1,
                source_url="https://t.me/album/9",
                media=[_img()],
            )
        ],
        fetch_media=_other_image,
    )
    second_photo_id = _source_ids(db, res_diff_media.created[0])[0]
    assert second_photo_id != media_head_a.id
    assert res_diff_media.warnings[DUPLICATE_SOURCE] == 1
    assert DUPLICATE_MEDIA not in res_diff_media.warnings

    # Now two owner heads share https://t.me/album/9 with distinct media digests (sha_a and sha_b):
    # a link-only ingestion at that URL treats the match as ambiguous and creates a new v0 source.
    assert sha_a != sha_b
    res_ambiguous = _persist(
        db,
        owner=owner,
        detections=[
            _detection(
                url="https://x.com/own/status/203",
                lat=49.3,
                source_url="https://t.me/album/9",
            )
        ],
        fetch_media=_missing_fetcher,
    )
    ambiguous_src_id = _source_ids(db, res_ambiguous.created[0])[0]
    assert ambiguous_src_id not in {media_head_a.id, second_photo_id}
    assert res_ambiguous.warnings[DUPLICATE_SOURCE] == 1


def test_cross_analyst_ingestion_creates_local_v0_and_raises_duplicate_warnings(
    db, owner, make_user
):
    bob = make_user("otheranalyst", x_handle=f"bob{uuid.uuid4().hex[:8]}")
    # Bob creates a media source and a link-only source via his own ingestion, then validates both.
    [bob_ev] = _persist(
        db,
        owner=bob,
        detections=[
            _detection(
                url="https://x.com/bob/status/300",
                source_url="https://t.me/cross/10",
                secondary_sources=[
                    LinkSource(url="https://t.me/cross/20", role="indirect"),
                    LinkSource(
                        url="https://en.wikipedia.org/wiki/Bakhmut",
                        role="context",
                        title="Bakhmut",
                    ),
                ],
                media=[_img()],
            )
        ],
        fetch_media=_image_fetcher,
    ).created
    bob_sources = _source_ids(db, bob_ev)
    db.query(Source).filter(Source.id.in_(bob_sources)).update({Source.version_no: 1})
    db.commit()

    # 1) Same media bytes as Bob: local v0 source created, DUPLICATE_MEDIA warns (not DUPLICATE_SOURCE).
    same_bytes = _persist(
        db,
        owner=owner,
        detections=[
            _detection(
                url="https://x.com/own/status/301",
                lat=48.7,
                source_url="https://t.me/cross/10",
                media=[_img()],
            )
        ],
        fetch_media=_image_fetcher,
    )
    assert _source_ids(db, same_bytes.created[0])[0] not in bob_sources
    assert db.get(Source, _source_ids(db, same_bytes.created[0])[0]).owner_id == owner.id
    assert db.get(Source, _source_ids(db, same_bytes.created[0])[0]).version_no == 0
    assert same_bytes.warnings[DUPLICATE_MEDIA] == 1
    assert DUPLICATE_SOURCE not in same_bytes.warnings

    # 2) Same canonical URL as Bob with re-encoded (different) bytes: DUPLICATE_SOURCE warns.
    diff_bytes = _persist(
        db,
        owner=owner,
        detections=[
            _detection(
                url="https://x.com/own/status/302",
                lat=48.8,
                source_url="http://www.t.me/cross/10/",
                media=[_img()],
            )
        ],
        fetch_media=_other_image,
    )
    assert _source_ids(db, diff_bytes.created[0])[0] not in bob_sources
    assert diff_bytes.warnings[DUPLICATE_SOURCE] == 1
    assert DUPLICATE_MEDIA not in diff_bytes.warnings

    # 3) Link-only URL matching Bob's public source: local v0 created, DUPLICATE_SOURCE warns.
    link_only = _persist(
        db,
        owner=owner,
        detections=[
            _detection(
                url="https://x.com/own/status/303",
                lat=48.9,
                source_url="https://t.me/cross/20",
            )
        ],
        fetch_media=_missing_fetcher,
    )
    assert _source_ids(db, link_only.created[0])[0] not in bob_sources
    assert link_only.warnings[DUPLICATE_SOURCE] == 1

    # 4) Context link matching Bob's context link never raises DUPLICATE_SOURCE.
    ctx_only = _persist(
        db,
        owner=owner,
        detections=[
            _detection(
                url="https://x.com/own/status/304",
                lat=49.0,
                secondary_sources=[
                    LinkSource(
                        url="https://en.wikipedia.org/wiki/Bakhmut",
                        role="context",
                        title="Bakhmut",
                    )
                ],
            )
        ],
        fetch_media=_missing_fetcher,
    )
    assert DUPLICATE_SOURCE not in ctx_only.warnings


def test_secondary_sources_persist_distinct_media_and_idempotent_reimport(db, owner):
    """Two chased secondary sources with distinct bytes create two media-bearing sources and re-import as a no-op."""
    tg_url = "https://t.me/other_nikopol/50504"
    fb_url = "https://www.facebook.com/reel/2703502276503468"
    tg_media = ParsedMedia("image", "https://cdn4.cdn-telegram.org/file/tg.jpg", "quote")
    fb_media = ParsedMedia("image", "https://scontent.xx.fbcdn.net/v/fb.jpg", "quote")
    tg_at = datetime(2026, 7, 8, 9, 0, tzinfo=UTC)
    fb_at = datetime(2026, 7, 8, 10, 30, tzinfo=UTC)

    def fetch(parsed: ParsedMedia) -> tuple[bytes, str] | None:
        if parsed.remote_url == tg_media.remote_url:
            return TINY_JPEG, "image/jpeg"
        if parsed.remote_url == fb_media.remote_url:
            return OTHER_JPEG, "image/jpeg"
        return None

    det = _detection(
        url="https://x.com/own/status/401",
        secondary_sources=[
            LinkSource(url=tg_url, posted_at=tg_at, media=[tg_media]),
            LinkSource(url=fb_url, posted_at=fb_at, media=[fb_media]),
        ],
    )
    first = _persist(db, owner=owner, detections=[det], fetch_media=fetch)
    assert len(first.created) == 1
    row = db.get(Event, first.created[0])
    assert row is not None
    assert [
        (
            es.role,
            [(sl.url, sl.posted_at) for sl in es.source.links],
            es.source.media is not None,
        )
        for es in row.event_sources
    ] == [
        ("direct", [(tg_url, tg_at)], True),
        ("direct", [(fb_url, fb_at)], True),
    ]
    assert row.event_sources[0].source.media.sha256 != row.event_sources[1].source.media.sha256

    # Re-importing the exact same multi-source detection writes nothing.
    second = _persist(db, owner=owner, detections=[det], fetch_media=fetch)
    assert second.updated == []
    assert second.skipped == [row.id]

    # Partial CDN outage on re-import preserves both stored source files.
    def fb_outage(parsed: ParsedMedia) -> tuple[bytes, str] | None:
        if parsed.remote_url == tg_media.remote_url:
            return TINY_JPEG, "image/jpeg"
        return None

    third = _persist(db, owner=owner, detections=[det], fetch_media=fb_outage)
    assert third.updated == []
    assert third.skipped == [row.id]
    db.expire_all()
    row = db.get(Event, first.created[0])
    assert row is not None
    assert all(es.source.media is not None for es in row.event_sources)


def test_secondary_sources_with_identical_bytes_merge_into_one_source(db, owner):
    """Two direct sources whose files share a SHA-256 collapse into one source holding both links."""
    tg_url = "https://t.me/chan/1"
    fb_url = "https://www.facebook.com/reel/2"
    tg_media = ParsedMedia("image", "https://cdn4.cdn-telegram.org/file/same.jpg", "quote")
    fb_media = ParsedMedia("image", "https://scontent.xx.fbcdn.net/v/same.jpg", "quote")
    tg_at = datetime(2026, 7, 8, 9, 0, tzinfo=UTC)
    fb_at = datetime(2026, 7, 8, 10, 30, tzinfo=UTC)

    det = _detection(
        url="https://x.com/own/status/402",
        secondary_sources=[
            LinkSource(url=fb_url, posted_at=fb_at, media=[fb_media]),
            LinkSource(url=tg_url, posted_at=tg_at, media=[tg_media]),
        ],
    )
    first = _persist(db, owner=owner, detections=[det], fetch_media=_image_fetcher)
    assert len(first.created) == 1
    row = db.get(Event, first.created[0])
    assert row is not None
    assert len(row.event_sources) == 1
    src = row.event_sources[0].source
    assert src.media is not None
    assert [(sl.url, sl.posted_at) for sl in src.links] == [
        (tg_url, tg_at),
        (fb_url, fb_at),
    ]

    # Re-importing the merged multi-link source is idempotent.
    second = _persist(db, owner=owner, detections=[det], fetch_media=_image_fetcher)
    assert second.updated == []
    assert second.skipped == [row.id]


def test_reimport_upgrades_link_only_secondary_sources_when_media_arrives(db, owner):
    """A previously link-only multi-source draft updates in place once re-import fetches footage."""
    tg_url = "https://t.me/chan/10"
    fb_url = "https://www.facebook.com/reel/20"
    tg_media = ParsedMedia("image", "https://cdn4.cdn-telegram.org/file/10.jpg", "quote")
    fb_media = ParsedMedia("image", "https://scontent.xx.fbcdn.net/v/20.jpg", "quote")

    link_only = _detection(
        url="https://x.com/own/status/403",
        secondary_sources=[LinkSource(url=tg_url), LinkSource(url=fb_url)],
    )
    first = _persist(db, owner=owner, detections=[link_only], fetch_media=_missing_fetcher)
    row = db.get(Event, first.created[0])
    assert row is not None
    assert all(es.source.media is None for es in row.event_sources)

    def fetch(parsed: ParsedMedia) -> tuple[bytes, str] | None:
        if parsed.remote_url == tg_media.remote_url:
            return TINY_JPEG, "image/jpeg"
        if parsed.remote_url == fb_media.remote_url:
            return OTHER_JPEG, "image/jpeg"
        return None

    with_media = _detection(
        url="https://x.com/own/status/403",
        secondary_sources=[
            LinkSource(url=tg_url, media=[tg_media]),
            LinkSource(url=fb_url, media=[fb_media]),
        ],
    )
    second = _persist(db, owner=owner, detections=[with_media], fetch_media=fetch)
    assert second.updated == [row.id]
    db.expire_all()
    row = db.get(Event, first.created[0])
    assert row is not None
    assert all(es.source.media is not None for es in row.event_sources)


def test_published_event_ids_filters_and_preserves_order(db, owner):
    now = datetime.now(UTC)
    pub_one = make_event(db, author=owner, status=STATUS_GEOLOCATED, version_no=1)
    pub_two = make_event(db, author=owner, status=STATUS_GEOLOCATED, version_no=2)
    draft = make_event(db, author=owner, status=STATUS_DRAFT, version_no=0)
    closed = make_event(db, author=owner, status=STATUS_CLOSED, version_no=1)
    deleted = make_event(db, author=owner, status=STATUS_GEOLOCATED, version_no=1, deleted=True)
    withheld = make_event(db, author=owner, status=STATUS_GEOLOCATED, version_no=1)
    withheld.hidden_at = now
    db.commit()

    assert published_event_ids(db, []) == []
    assert published_event_ids(
        db,
        [pub_two.id, draft.id, closed.id, deleted.id, withheld.id, pub_one.id, pub_two.id],
    ) == [pub_two.id, pub_one.id]
