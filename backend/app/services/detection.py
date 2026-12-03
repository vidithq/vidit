"""Persist machine detections: the one write path every entry shares.

A ``Resolution``'s detections become ``detected`` rows (:func:`persist_detections`) and a
``RequestDraft`` a ``requested`` row (:func:`open_request`). The ``Detection`` never reaches
the ORM, which keeps the engine pure.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

import httpx
from geoalchemy2.shape import from_shape, to_shape
from shapely.geometry import Point
from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.cache import points_cache
from app.errors import CodedError
from app.models.event import (
    STATUS_DETECTED,
    DetectedVia,
    Event,
    EventDetection,
    EventVersion,
)
from app.models.media import Media, MediaRole
from app.models.source import (
    EVIDENCE_ROLES,
    CaptureDevice,
    EventSource,
    Source,
    SourceLink,
    SourceRole,
)
from app.models.user import User
from app.schemas.event import EventRequestWrite
from app.schemas.source import SourceCreate, SourceLinkCreate
from app.services import uploads
from app.services.events import ImportProvenance, stamp_provenance, submit_request
from app.services.events.sources import delete_orphan_sources
from app.services.evidence_intake import (
    EvidenceIntakeError,
    StoredObject,
    media_objects,
    sweep_unreferenced,
)
from app.services.row_locks import lock_event
from app.services.sanitize import extract_image_srcs, html_from_text
from app.services.storage import (
    PreparedMedia,
    content_sha256,
    detected_media_key,
    prepare_media,
    safe_storage_extension,
    sweep_keys,
    upload_prepared_media,
    validate_bytes,
)
from app.services.tweet_ingest import (
    DUPLICATE_MEDIA,
    FOOTAGE_UNUSABLE,
    SOURCE_AMBIGUOUS,
    SOURCE_DATE_UNKNOWN,
    SOURCE_FETCH_FAILED,
    SOURCE_FOOTAGE_MISSING,
    SOURCE_MISSING,
    Detection,
    ParsedMedia,
    RequestDraft,
    Resolution,
    acquire_from_post,
    archive_media_fetcher,
    chase_thread,
    fetch_cdn_media,
    read_pasted_post,
    read_tweets,
    resolve_threads,
    sole_refusal,
    stitch,
)

logger = logging.getLogger(__name__)

# Hands the write path the bytes for one media: ``(bytes, content_type)``, or ``None`` to skip
# (missing archive file, untrusted host, fetch failure).
MediaFetcher = Callable[[ParsedMedia], tuple[bytes, str] | None]

# ``(media reference, with derivatives)`` to prepared bytes (``None`` skips), cached per thread so
# a multi-coordinate thread prepares identical media once.
_MediaCache = dict[tuple[str, bool], PreparedMedia | None]

# Coordinate-equality tolerance, matching the dedup rounding in ``scan_coords``.
_COORD_PLACES = 6


@dataclass
class Outcome:
    """What one import pass did, row by row.

    Verdicts carry event ids in engine order, not ORM rows: an export resolves thousands of
    detections, and holding the mapped objects would pin them out of the weak identity map.
    """

    created: list[uuid.UUID] = field(default_factory=list)
    updated: list[uuid.UUID] = field(default_factory=list)
    # A matched row the import must not touch, or one already up to date.
    skipped: list[uuid.UUID] = field(default_factory=list)
    failed: int = 0  # a detection raised mid-persist and was skipped
    # Review warnings on the rows written (created and updated only), from the engine and the
    # write path. One home, so the bot reply, archive email and paste response agree.
    warnings: dict[str, int] = field(default_factory=dict)
    # Threads the engine refused, per code.
    refusals: dict[str, int] = field(default_factory=dict)

    @property
    def reason(self) -> str | None:
        """The one refusal to name back to the analyst, or ``None``.

        Set exactly when the pass wrote no row and refused for a single reason. An export
        refusing several threads reads :attr:`refusals`.
        """
        if self.created or self.updated or self.skipped:
            return None
        return sole_refusal(self.refusals)


Verdict = Literal["skip", "create", "upsert"]


def _media_type(content_type: str) -> str:
    return "video" if content_type.startswith("video/") else "image"


def _row_disposition(row: Event) -> Verdict:
    """What a re-import may do with one matched row (the matrix in ``docs/ingestion.md``).

    Only an open detection at version 0 is machine-authored with no analyst path editing it in
    place; anything else live, a ``requested`` row matched through its source URL included,
    belongs to a human flow.
    """
    if row.deleted_at is not None:
        return "skip"
    if row.hidden_at is not None:
        return "skip"
    if row.version_no > 0:
        return "skip"
    if row.status == STATUS_DETECTED:
        return "upsert"
    return "skip"


def _match_legs(
    *, tweet_id: int | None, thread_tweet_ids: Sequence[int], source_url: str | None
) -> list[ColumnElement[bool]]:
    """The OR legs a row is recognised by (provenance, then source).

    Shared by :func:`_disposition` and :func:`_existing_row_for`. Empty when the work declares
    no post id, thread or source.
    """
    legs: list[ColumnElement[bool]] = []
    if tweet_id is not None:
        legs.append(
            Event.id.in_(
                select(EventDetection.event_id).where(EventDetection.from_post_id == tweet_id)
            )
        )
    if thread_tweet_ids:
        legs.append(
            Event.id.in_(
                select(EventDetection.event_id).where(
                    EventDetection.thread_post_ids.overlap(list(thread_tweet_ids))
                )
            )
        )
    if source_url is not None:
        legs.append(Event.sources.any(Source.links.any(SourceLink.url == source_url)))
        legs.append(
            Event.id.in_(
                select(EventVersion.event_id).where(
                    EventVersion.snapshot.contains({"sources": [{"links": [{"url": source_url}]}]})
                )
            )
        )
    return legs


def _disposition(db: Session, owner: User, detection: Detection) -> tuple[Verdict, Event | None]:
    """Verdict for one detection, with the row it applies to (only ``create`` has none).

    Matches the owner's rows in any state on the coordinate to ``_COORD_PLACES`` (the legs:
    ``docs/ingestion.md``, Re-import); a single ``skip`` wins. The anchor equality stays for
    rows written before ``thread_post_ids``.
    """
    legs = _match_legs(
        tweet_id=detection.detected_from_post_id,
        thread_tweet_ids=detection.thread_tweet_ids,
        source_url=detection.source_url,
    )
    if not legs:
        # Nothing to recognise an existing row by: it can only be new.
        return "create", None
    rows = (
        db.query(Event)
        .filter(
            Event.owner_id == owner.id,
            or_(*legs),
        )
        # Deterministic pick: the oldest.
        .order_by(Event.created_at, Event.id)
        .all()
    )
    open_row: Event | None = None
    for row in rows:
        # A ``detected`` row may have no coordinate; skip it rather than let
        # ``to_shape(None)`` abort the whole re-import.
        if row.coords is None:
            continue
        if not _same_coordinate(row, detection):
            continue
        if _row_disposition(row) == "skip":
            return "skip", row
        if open_row is None:
            open_row = row
    if open_row is None:
        return "create", None
    return "upsert", open_row


def _same_coordinate(row: Event, detection: Detection) -> bool:
    lat, lng = _projected(row)
    return round(lat, _COORD_PLACES) == round(detection.coordinate.lat, _COORD_PLACES) and round(
        lng, _COORD_PLACES
    ) == round(detection.coordinate.lng, _COORD_PLACES)


def _prepared_media(
    parsed: ParsedMedia, role: MediaRole, fetch_media: MediaFetcher, cache: _MediaCache
) -> PreparedMedia | None:
    """Fetch, validate and prepare one media, memoised in ``cache``; ``None`` skips it.

    Only a source image gets hero and thumbnail derivatives: a proof image renders from its
    original, like one uploaded through the form. Unusable media (missing file, bad type or size,
    undecodable) skips rather than failing the detection.
    """
    derivatives = role == "source"
    cache_key = (parsed.remote_url, derivatives)
    if cache_key in cache:
        return cache[cache_key]
    prepared: PreparedMedia | None = None
    fetched = fetch_media(parsed)
    if fetched is not None:
        data, content_type = fetched
        try:
            validate_bytes(data, content_type)
            prepared = prepare_media(data, content_type, produce_derivatives=derivatives)
        except ValueError:
            # validate_bytes and EvidenceProcessingError both subclass ValueError; a broader
            # catch would hide real bugs as silent media skips.
            logger.warning("Skipping unusable detection media %s", parsed.remote_url)
            prepared = None
    cache[cache_key] = prepared
    return prepared


@dataclass(frozen=True)
class _ResolvedMedia:
    """One media fetched and prepared, not yet stored.

    ``sha256`` matches what :func:`storage.upload_prepared_media` persists, so the upsert
    compares bytes without uploading.
    """

    role: MediaRole
    prepared: PreparedMedia
    sha256: str


@dataclass(frozen=True)
class _DetectionMedia:
    """A detection's resolved media; ``complete`` is False when declared media failed to fetch.

    The create path stores ``items`` regardless. The upsert reads ``complete``, because a short
    list is indistinguishable from "the post lost its media" and would delete what the row holds.
    """

    items: list[_ResolvedMedia]
    complete: bool


def _resolve_media(
    detection: Detection, fetch_media: MediaFetcher, media_cache: _MediaCache
) -> _DetectionMedia:
    """The media a detection wants stored, in row order, marked incomplete if any went missing.

    Source slot first: the first source media that prepares cleanly (one file per source).
    Then proof images, no cap. A re-import reads the incomplete
    mark before replacing anything.
    """
    resolved: list[_ResolvedMedia] = []
    source_filled = False
    for parsed in detection.source_media:
        prepared = _prepared_media(parsed, "source", fetch_media, media_cache)
        if prepared is None:
            continue
        resolved.append(_ResolvedMedia("source", prepared, content_sha256(prepared.cleaned)))
        source_filled = True
        break
    # A declared source whose every candidate failed leaves the slot empty.
    missing = bool(detection.source_media) and not source_filled
    for parsed in detection.proof_media:
        # The proof body holds images only, so a non-image proof media would be an
        # unreadable orphan. Not a miss: nothing could ever store it.
        if parsed.kind != "image":
            continue
        prepared = _prepared_media(parsed, "proof", fetch_media, media_cache)
        if prepared is None:
            missing = True
            continue
        resolved.append(_ResolvedMedia("proof", prepared, content_sha256(prepared.cleaned)))
    return _DetectionMedia(resolved, not missing)


@dataclass(frozen=True)
class _Siblings:
    """What the owner's live events born from the same post already cite.

    Read from the database, never carried across transactions: a sibling whose write rolled
    back left no row, so nothing points at the objects its rollback swept.
    """

    sources: list[Source]
    # A proof row per ``sha256``, to name its stored object again.
    proof: dict[str, Media]


def _siblings(db: Session, owner_id: uuid.UUID, work: Detection) -> _Siblings:
    """The sources and proof images of the owner's live events whose provenance shares a post
    with ``work`` (the provenance legs of :func:`_match_legs`).

    Site and standalone sources are left out: an import only ever writes plain sources. So are
    superseded versions: they are immutable, and only a head is cited anew. So are withheld
    sources, which no new citation names.
    """
    legs = _match_legs(
        tweet_id=work.detected_from_post_id,
        thread_tweet_ids=work.thread_tweet_ids,
        source_url=None,
    )
    if not legs:
        return _Siblings([], {})
    events = select(Event.id).where(
        Event.owner_id == owner_id, Event.deleted_at.is_(None), or_(*legs)
    )
    sources = db.scalars(
        select(Source)
        .where(
            Source.id.in_(select(EventSource.source_id).where(EventSource.event_id.in_(events))),
            Source.owner_id == owner_id,
            Source.site_id.is_(None),
            Source.is_standalone.is_(False),
            Source.deleted_at.is_(None),
            Source.hidden_at.is_(None),
            Source.head_id.is_(None),
        )
        .options(selectinload(Source.links), selectinload(Source.media))
        .order_by(Source.created_at, Source.id)
    ).all()
    proof = {
        m.sha256: m
        for m in db.scalars(select(Media).where(Media.event_id.in_(events)).order_by(Media.id))
    }
    return _Siblings(list(sources), proof)


def _new_media(file: _ResolvedMedia | Media, uploaded_keys: list[str]) -> Media:
    """A media row for ``file``: a stored ``Media`` is named again, a resolved one uploaded.

    Appends landed keys to ``uploaded_keys`` so a failed transaction can sweep them.
    """
    if isinstance(file, Media):
        return Media(
            storage_url=file.storage_url,
            kind=file.kind,
            sha256=file.sha256,
            original_sha256=file.original_sha256,
            mime=file.mime,
            original_filename=file.original_filename,
        )
    result = upload_prepared_media(file.prepared, detected_media_key(file.prepared.content_type))
    uploaded_keys.append(result.key)
    uploaded_keys.extend(result.derivative_keys)
    return Media(
        storage_url=result.url,
        kind=_media_type(file.prepared.content_type),
        sha256=result.sha256,
        original_sha256=result.original_sha256,
        mime=result.mime,
    )


def _store_proof(
    db: Session,
    geo: Event,
    resolved: list[_ResolvedMedia],
    siblings: _Siblings,
    uploaded_keys: list[str],
) -> list[str]:
    """Add ``geo``'s proof rows, naming a sibling's object for the same bytes; returns the
    image URLs."""
    urls: list[str] = []
    for item in resolved:
        if item.role != "proof":
            continue
        media = _new_media(siblings.proof.get(item.sha256, item), uploaded_keys)
        media.event_id = geo.id
        db.add(media)
        if media.kind == "image":
            urls.append(media.storage_url)
    return urls


# What an import owns of one source: its role, capture device, title and ``(url, posted_at)`` links.
_SourceShape = tuple[
    SourceRole | None, CaptureDevice | None, str, list[tuple[str, datetime | None]]
]


def _declared_shape(work: Detection | RequestDraft, has_footage: bool) -> list[_SourceShape]:
    """The sources the engine's work declares, in order.

    The declared source, ``direct`` with unset capture device (a review may name one), with its
    URL and post time, when there is a URL or footage; then one source per mirror or context link,
    with the role, capture device, title and post time the resolution gave it.
    """
    shape: list[_SourceShape] = []
    if work.source_url is not None:
        shape.append(("direct", None, "", [(work.source_url, work.source_posted_at)]))
    elif has_footage:
        shape.append(("direct", None, "", []))
    shape += [
        (extra.role, extra.capture_device, extra.title, [(extra.url, extra.posted_at)])
        for extra in work.secondary_sources
    ]
    return shape


def _cite_sources(
    detection: Detection,
    footage: _ResolvedMedia | Media | None,
    siblings: _Siblings,
    *,
    owner_id: uuid.UUID,
    uploaded_keys: list[str],
) -> list[EventSource]:
    """The event-source links a detection declares, the footage on the declared one.

    Each declared source cites a sibling's source with the same capture device, title, links and
    file digest (or no file); only an unmatched one is created, and only its footage uploaded.
    """
    links: list[EventSource] = []
    cited: set[uuid.UUID] = set()
    for position, (role, capture_device, title, urls) in enumerate(
        _declared_shape(detection, footage is not None)
    ):
        file = footage if position == 0 else None
        wanted = (capture_device, title, urls, None if file is None else file.sha256)
        source = next(
            (s for s in siblings.sources if s.id not in cited and _source_key(s) == wanted),
            None,
        )
        if source is not None:
            cited.add(source.id)
            # By id: a pending link on a persistent source's collection warns at autoflush.
            links.append(EventSource(role=role, position=position, source_id=source.id))
            continue
        source = Source(
            owner_id=owner_id,
            capture_device=capture_device,
            title=title,
            links=[SourceLink(url=url, posted_at=posted_at) for url, posted_at in urls],
        )
        if file is not None:
            source.media = _new_media(file, uploaded_keys)
        links.append(EventSource(role=role, position=position, source=source))
    return links


def _source_key(
    source: Source,
) -> tuple[CaptureDevice | None, str, list[tuple[str, datetime | None]], str | None]:
    return (
        source.capture_device,
        source.title,
        [(sl.url, sl.posted_at) for sl in source.links],
        None if source.media is None else source.media.sha256,
    )


def _import_shape(event_sources: Sequence[EventSource]) -> list[_SourceShape]:
    """What an import owns of a row's sources, in order."""
    return [
        (
            link.role,
            link.source.capture_device,
            link.source.title,
            [(sl.url, sl.posted_at) for sl in link.source.links],
        )
        for link in event_sources
    ]


def _provenance(work: Detection | RequestDraft, via: DetectedVia) -> ImportProvenance:
    return ImportProvenance(
        tweet_id=work.detected_from_post_id,
        url=work.detected_from_url,
        thread_tweet_ids=list(work.thread_tweet_ids),
        via=via,
        post_at=work.detected_post_at,
    )


def _persist_one(
    db: Session,
    *,
    owner: User,
    detection: Detection,
    via: DetectedVia,
    fetch_media: MediaFetcher,
    media_cache: _MediaCache,
) -> Event:
    resolved = _resolve_media(detection, fetch_media, media_cache).items
    uploaded_keys: list[str] = []
    try:
        geo = Event(
            owner_id=owner.id,
            title=detection.title,
            coords=from_shape(Point(detection.coordinate.lng, detection.coordinate.lat), srid=4326),
            proof=html_from_text(detection.proof_text),
            occurred_date=detection.occurred_date,
            status=STATUS_DETECTED,
            detected_at=datetime.now(UTC),
        )
        # Written once (see :func:`_apply_import_fields`).
        stamp_provenance(geo, _provenance(detection, via))
        db.add(geo)
        db.flush()  # populate geo.id for the Media FK

        siblings = _siblings(db, owner.id, detection)
        proof_image_urls = _store_proof(db, geo, resolved, siblings, uploaded_keys)
        # Mirrors and context links already normalized and capped by the resolution.
        geo.event_sources = _cite_sources(
            detection,
            _footage(resolved),
            siblings,
            owner_id=owner.id,
            uploaded_keys=uploaded_keys,
        )
        if proof_image_urls:
            geo.proof = html_from_text(detection.proof_text, image_srcs=proof_image_urls)
        db.commit()
    except Exception:
        # Roll back before the sweep so an autoflush can't resurrect the half-added Media rows.
        db.rollback()
        sweep_keys(uploaded_keys, context=f"detection persist {detection.detected_from_url}")
        raise
    # No post-commit refresh: a failure would misclassify a durable row as failed.
    return geo


def _footage(resolved: list[_ResolvedMedia]) -> _ResolvedMedia | None:
    return next((item for item in resolved if item.role == "source"), None)


def _drop_sources(db: Session, row: Event) -> list[StoredObject]:
    """Unlink every source of ``row`` and delete those no other event or case cites. Returns
    the files of the heads that went with them (:func:`delete_orphan_sources`), to sweep.

    A source a sibling still cites keeps its row, links and file; its object goes only through
    the caller's :func:`evidence_intake.sweep_unreferenced`.
    """
    old_source_ids = [es.source_id for es in row.event_sources]
    row.event_sources = []
    # Flush the unlinks (and any proof deletes) before the new rows land beside them.
    db.flush()
    return delete_orphan_sources(db, old_source_ids, owner_id=row.owner_id)


def _media_unchanged(stored: list[Media], resolved: list[_ResolvedMedia]) -> bool:
    """Whether the row holds exactly the media the detection resolved to.

    Compared by ``(role, sha256)`` as a multiset, since S3 keys carry a fresh ``uuid4`` per
    upload.
    """
    if len(stored) != len(resolved):
        return False
    return sorted((m.role, m.sha256) for m in stored) == sorted(
        (item.role, item.sha256) for item in resolved
    )


def _apply_import_fields(row: Event, detection: Detection) -> bool:
    """Write the scalar state the import owns onto ``row``; returns whether anything moved.

    Each field is compared before assignment, so an unchanged re-import emits no UPDATE and
    ``updated_at`` stays still. ``id``, ``owner_id``, ``created_at``, ``detected_at``,
    ``status`` and the ``event_detections`` row are not the import's to move (a bot tag over an
    archive detection still reads ``archive``), except its ``post_at``. The sources are
    :func:`_upsert_one`'s.
    """
    changed = False
    if _projected(row) != (detection.coordinate.lat, detection.coordinate.lng):
        row.coords = from_shape(
            Point(detection.coordinate.lng, detection.coordinate.lat), srid=4326
        )
        changed = True
    for name, value in (
        ("title", detection.title),
        ("occurred_date", detection.occurred_date),
    ):
        if getattr(row, name) != value:
            setattr(row, name, value)
            changed = True
    if row.detection is not None and row.detection.post_at != detection.detected_post_at:
        row.detection.post_at = detection.detected_post_at
        changed = True
    return changed


def _projected(row: Event) -> tuple[float, float]:
    """``(lat, lng)`` for a stored point, the shape a detection carries."""
    point = cast(Point, to_shape(row.coords))
    return point.y, point.x


def _upsert_one(
    db: Session,
    *,
    row: Event,
    detection: Detection,
    fetch_media: MediaFetcher,
    media_cache: _MediaCache,
) -> bool:
    """Overwrite an open detection's import-owned state; ``True`` when anything moved.

    Rewrites title, coordinate, event date, sources (the declared one and the mirrors, with the
    source post time), the post instant, proof body and media. Keeps id, owner, created and
    detected times, and provenance. A source list whose links moved is rebuilt whole: an open
    detection is machine-authored, so nothing an analyst wrote is on it.

    Commit-then-sweep (:func:`evidence_intake.sweep_unreferenced`): replaced media leaves
    storage only after the transaction lands, and fresh uploads are swept if it fails.

    Media the fetch could not resolve leaves stored media untouched: a CDN outage looks like a
    post whose media is gone, and replacing would delete rows for a failure that clears itself.
    """
    media_resolution = _resolve_media(detection, fetch_media, media_cache)
    resolved = media_resolution.items
    # Re-read under a lock and re-run the matrix, as ``events.publish_version`` does: the owner may
    # have published, rejected or been taken down since the unlocked read.
    lock_event(db, row.id)
    if _row_disposition(row) != "upsert":
        db.rollback()  # drop the lock; a scan of unchanged rows must not hoard them
        return False
    stored_source_media = [
        es.source.media for es in row.event_sources if es.source.media is not None
    ]
    stored = list(row.media) + stored_source_media
    if stored and not media_resolution.complete:
        # The fetch came back short, so an outage is indistinguishable from a deletion: keep
        # the stored media.
        logger.warning(
            "Keeping stored media on %s: the re-import resolved none of %s",
            row.id,
            detection.detected_from_url,
        )
        reuse_media = True
    else:
        reuse_media = _media_unchanged(stored, resolved)
        if reuse_media:
            # Proof rows whose images are missing from the body: replace them rather than
            # strand them.
            image_srcs = extract_image_srcs(row.proof)
            reuse_media = len(image_srcs) == sum(1 for item in resolved if item.role == "proof")
    uploaded_keys: list[str] = []
    replaced: list[StoredObject] = []
    try:
        changed = _apply_import_fields(row, detection)
        if reuse_media:
            proof_image_urls = extract_image_srcs(row.proof)
            footage = stored_source_media[0] if stored_source_media else None
            if _import_shape(row.event_sources) != _declared_shape(detection, footage is not None):
                replaced.extend(_drop_sources(db, row))
                # The stored object is named again when no sibling's source holds it.
                row.event_sources = _cite_sources(
                    detection,
                    footage,
                    _siblings(db, row.owner_id, detection),
                    owner_id=row.owner_id,
                    uploaded_keys=uploaded_keys,
                )
                changed = True
        else:
            replaced = media_objects(stored)
            for media in list(row.media):
                db.delete(media)
            replaced.extend(_drop_sources(db, row))
            siblings = _siblings(db, row.owner_id, detection)
            proof_image_urls = _store_proof(db, row, resolved, siblings, uploaded_keys)
            row.event_sources = _cite_sources(
                detection,
                _footage(resolved),
                siblings,
                owner_id=row.owner_id,
                uploaded_keys=uploaded_keys,
            )
            changed = True
        proof = html_from_text(detection.proof_text, image_srcs=proof_image_urls)
        if row.proof != proof:
            row.proof = proof
            changed = True
        if not changed:
            # Nothing dirtied. Roll back to drop the row lock the re-read took.
            db.rollback()
            return False
        db.commit()
    except Exception:
        db.rollback()
        sweep_keys(uploaded_keys, context=f"detection upsert {detection.detected_from_url}")
        raise
    sweep_unreferenced(db, replaced, context=f"detection upsert {row.id} replaced media")
    return True


# Ids per ``IN (...)`` list: a bind list of thousands defeats the planner's index use and some
# drivers refuse it.
_ID_CHUNK = 500


def _id_chunks(ids: list[uuid.UUID]) -> Iterator[list[uuid.UUID]]:
    for start in range(0, len(ids), _ID_CHUNK):
        yield ids[start : start + _ID_CHUNK]


def _rows_without_footage(db: Session, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """The rows none of whose direct or indirect sources carries a file, read off the durable
    rows: the set the publish floor reads (``EVIDENCE_ROLES``), so a context file is no footage.
    """
    stored: set[uuid.UUID] = set()
    for chunk in _id_chunks(ids):
        stored.update(
            event_id
            for (event_id,) in db.query(EventSource.event_id)
            .join(Media, Media.source_id == EventSource.source_id)
            .filter(EventSource.event_id.in_(chunk), EventSource.role.in_(EVIDENCE_ROLES))
        )
    return set(ids) - stored


def _media_by_event(db: Session, *criteria: ColumnElement[bool]) -> list[tuple[uuid.UUID, str]]:
    """``(event_id, sha256)`` for every file matching ``criteria``: proof images and sources'."""
    event_id = func.coalesce(Media.event_id, EventSource.event_id)
    return [
        (row_event_id, sha)
        for row_event_id, sha in db.query(event_id, Media.sha256)
        .outerjoin(EventSource, EventSource.source_id == Media.source_id)
        .filter(*criteria)
    ]


def _rows_with_duplicate_media(db: Session, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """The rows whose media already exists on an event outside this pass.

    Exact ``Media.sha256`` equality. The pass's own rows are excluded so a thread's coordinate
    detections, which share one media, never flag each other.
    """
    mine: list[tuple[uuid.UUID, str]] = []
    for chunk in _id_chunks(ids):
        mine.extend(
            _media_by_event(db, func.coalesce(Media.event_id, EventSource.event_id).in_(chunk))
        )
    if not mine:
        return set()
    own = set(ids)
    shas = sorted({sha for _event_id, sha in mine})
    # Drop the pass's own rows in Python: a ``NOT IN`` over every id is the bind list the
    # chunking avoids.
    elsewhere: set[str] = set()
    for start in range(0, len(shas), _ID_CHUNK):
        for event_id, sha in _media_by_event(db, Media.sha256.in_(shas[start : start + _ID_CHUNK])):
            if event_id not in own:
                elsewhere.add(sha)
    return {event_id for event_id, sha in mine if sha in elsewhere}


def _engine_warnings(persisted: list[tuple[uuid.UUID, Detection]]) -> dict[str, int]:
    """The engine's warnings, counted over the detections that produced a row.

    A re-import that overwrote nothing must not report a source to pick or a coordinate to split.
    """
    return Counter(code for _event_id, detection in persisted for code in detection.warnings)


def _write_warnings(
    db: Session, persisted: Sequence[tuple[uuid.UUID, Detection]]
) -> dict[str, int]:
    """The warnings only the write path can raise, counted per row it wrote.

    No footage stored from the declared source (``SOURCE_FETCH_FAILED`` when the upstream would
    not answer, else ``SOURCE_FOOTAGE_MISSING``), source post date unknown, and media already on
    Vidit. The footage and date warnings are dropped on a row whose engine work carries
    ``SOURCE_MISSING`` or ``SOURCE_AMBIGUOUS``.
    """
    counts: Counter[str] = Counter()
    if not persisted:
        return counts
    ids = [event_id for event_id, _detection in persisted]
    footage_less = _rows_without_footage(db, ids)
    duplicated = _rows_with_duplicate_media(db, ids)
    for event_id, detection in persisted:
        raised: list[str] = []
        if not set(detection.warnings) & {SOURCE_MISSING, SOURCE_AMBIGUOUS}:
            if event_id in footage_less:
                raised.append(
                    SOURCE_FETCH_FAILED if detection.source_fetch_failed else SOURCE_FOOTAGE_MISSING
                )
            if detection.source_posted_at is None:
                raised.append(SOURCE_DATE_UNKNOWN)
        if event_id in duplicated:
            raised.append(DUPLICATE_MEDIA)
        counts.update(raised)
    return counts


def persist_detections(
    db: Session,
    *,
    owner: User,
    resolution: Resolution,
    via: DetectedVia,
    fetch_media: MediaFetcher,
    on_progress: Callable[[int, int], None] | None = None,
) -> Outcome:
    """Persist each of the resolution's detections as a ``detected`` ``Event`` owned by ``owner``.

    Each detection commits in its own transaction, so one failure neither loses the others nor
    strands S3 objects. ``on_progress(done, total)`` fires after every handled detection, between
    per-row transactions, so a callback that commits on the same session never splits one.
    """
    detections = resolution.detections
    outcome = Outcome(refusals=resolution.refusals)
    # Every row written, with its detection, for the write-path warnings.
    persisted: list[tuple[uuid.UUID, Detection]] = []
    # Cache scoped to the current thread: a thread's detections are contiguous and share media.
    cache_url: str | None = None
    media_cache: _MediaCache = {}
    total = len(detections)
    if on_progress is not None:
        # Announce the exact total up front (0 / N).
        on_progress(0, total)
    for index, detection in enumerate(detections, start=1):
        if detection.detected_from_url != cache_url:
            cache_url, media_cache = detection.detected_from_url, {}
        verdict, matched = _disposition(db, owner, detection)
        if verdict == "skip":
            if matched is not None:  # always: a skip names the row it protects
                outcome.skipped.append(matched.id)
        else:
            try:
                if matched is not None:  # ``upsert``: the verdict carries its row
                    changed = _upsert_one(
                        db,
                        row=matched,
                        detection=detection,
                        fetch_media=fetch_media,
                        media_cache=media_cache,
                    )
                    event_id = matched.id
                else:
                    geo = _persist_one(
                        db,
                        owner=owner,
                        detection=detection,
                        via=via,
                        fetch_media=fetch_media,
                        media_cache=media_cache,
                    )
                    changed, event_id = True, geo.id
            except Exception:
                logger.exception(
                    "Detection %s failed for %s",
                    "persist" if matched is None else "upsert",
                    detection.detected_from_url,
                )
                db.rollback()
                outcome.failed += 1
            else:
                if not changed:
                    outcome.skipped.append(event_id)
                else:
                    (outcome.created if matched is None else outcome.updated).append(event_id)
                    persisted.append((event_id, detection))
        if on_progress is not None:
            on_progress(index, total)
    for counts in (_engine_warnings(persisted), _write_warnings(db, persisted)):
        for code, count in counts.items():
            outcome.warnings[code] = outcome.warnings.get(code, 0) + count
    if outcome.created or outcome.updated:
        # A ``detected`` row is public on landing, so drop the ``/points`` cache, once per pass.
        points_cache.invalidate()
    return outcome


def _existing_row_for(db: Session, owner: User, draft: RequestDraft) -> Event | None:
    """The row ``owner`` already holds for the draft's post or source, oldest first.

    Same legs as detections (:func:`_match_legs`) minus the coordinate. Soft-deleted rows are
    excluded, unlike :func:`_row_disposition`: nothing is written onto the match, so a takedown
    must not also fence the owner off from mirroring that footage again.
    """
    legs = _match_legs(
        tweet_id=draft.detected_from_post_id,
        thread_tweet_ids=draft.thread_tweet_ids,
        source_url=draft.source_url,
    )
    return (
        db.query(Event)
        .filter(Event.owner_id == owner.id, Event.deleted_at.is_(None), or_(*legs))
        .order_by(Event.created_at, Event.id)
        .first()
    )


@dataclass
class RequestOutcome:
    """A row written, a row already held, or neither.

    At most one of ``created`` / ``existing`` is set. ``refusal`` is a ``REFUSAL_MESSAGES`` code
    when neither is and the machine can say why. ``warnings`` use ``WARNING_MESSAGES``.
    """

    created: uuid.UUID | None = None
    existing: uuid.UUID | None = None
    refusal: str | None = None
    warnings: list[str] = field(default_factory=list)


def open_request(
    db: Session,
    *,
    owner: User,
    draft: RequestDraft,
    fetch_media: MediaFetcher,
) -> RequestOutcome | None:
    """Write one :class:`RequestDraft` as a ``requested`` row owned by ``owner``.

    The bot's request branch is the one caller. The row is born through
    ``events.submit_request`` like a person's request, plus provenance (``event_detections.via='bot'``)
    so a second mention recognises it. The footage is the draft's ordered candidates; the first
    that fetches is staged like a person's upload (``uploads.stage_bytes``, which validates
    it) and becomes the file of the declared source. Each mirror and context link becomes a source
    of its own.

    A coordinate-less re-tag lands on the existing row through :func:`_existing_row_for` and
    moves nothing. A coordinate-bearing tag on the same source takes the detections' path and
    lands a ``detected`` row beside the open request (:func:`_row_disposition` leaves a
    ``requested`` row alone).

    The engine drafts no warning; the row raises ``SOURCE_DATE_UNKNOWN`` and ``DUPLICATE_MEDIA``
    as a detection's does.

    ``None`` means nothing was written and there is nothing to name (no candidate fetched, or
    the write raised): the caller degrades to the refusal reply, and a re-tag retries. An intake
    that refused the file returns ``refusal=FOOTAGE_UNUSABLE`` instead.

    The map cache is not invalidated: a ``requested`` row has no coordinate.
    """
    existing = _existing_row_for(db, owner, draft)
    if existing is not None:
        return RequestOutcome(existing=existing.id)
    fetched: tuple[bytes, str] | None = None
    for candidate in draft.footage_candidates:
        fetched = fetch_media(candidate)
        if fetched is not None:
            break
    if fetched is None:
        logger.warning(
            "No footage fetched for the request drafted from %s; refusing instead",
            draft.detected_from_url,
        )
        return None
    data, content_type = fetched
    try:
        staged = uploads.stage_bytes(
            db,
            uploader=owner,
            data=data,
            content_type=content_type,
            name=f"footage{safe_storage_extension(content_type)}",
        )
        form = EventRequestWrite(
            title=draft.title,
            proof=html_from_text(draft.proof_text),
            occurred_date=draft.occurred_date,
            occurred_time=None,
            tag_ids=[],
            conflict_ids=[],
            sources=[
                SourceCreate(
                    role=role,
                    capture_device=capture_device,
                    title=title,
                    links=[SourceLinkCreate(url=url, posted_at=at) for url, at in links],
                    upload_id=staged.id if position == 0 else None,
                )
                for position, (role, capture_device, title, links) in enumerate(
                    _declared_shape(draft, has_footage=True)
                )
            ],
        )
        row = submit_request(
            db, current_user=owner, form=form, provenance=_provenance(draft, "bot")
        )
    except EvidenceIntakeError:
        # Roll back what ``submit_request`` staged (event row, sources) so it does not ride
        # the caller's ledger commit. A staged upload left behind expires with the reaper.
        logger.warning(
            "The request drafted from %s was refused by the evidence intake",
            draft.detected_from_url,
            exc_info=True,
        )
        db.rollback()
        return RequestOutcome(refusal=FOOTAGE_UNUSABLE)
    except Exception:
        # Transient storage or database failure: log, roll back, and let the caller degrade to
        # the refusal reply (a re-tag retries).
        logger.exception("The request drafted from %s failed to write", draft.detected_from_url)
        db.rollback()
        return None
    # The publish floor ``submit_request`` checks holds footage on the row, so only the date and
    # duplicate warnings can apply.
    warnings = [SOURCE_DATE_UNKNOWN] if draft.source_posted_at is None else []
    if _rows_with_duplicate_media(db, [row.id]):
        warnings.append(DUPLICATE_MEDIA)
    return RequestOutcome(created=row.id, warnings=warnings)


def linked_owner(db: Session, handle: str) -> User | None:
    """The live Vidit account whose ``x_handle`` is ``handle`` (case-insensitive), or ``None``.

    ``users.x_handle`` is stored lowercase. An import never mints users, and a soft-deleted or
    deactivated account does not count: its work is hidden or suspended.
    """
    return (
        db.query(User)
        .filter(
            User.x_handle == handle.lower(),
            User.deleted_at.is_(None),
            User.is_active.is_(True),
        )
        .first()
    )


class NotYourPost(CodedError):
    """The pasted post is not the caller's own."""

    code = "not_your_post"
    status_code = 400


def import_pasted_post(
    db: Session,
    *,
    owner: User,
    url: str,
    client: httpx.Client | None = None,
) -> Outcome:
    """Acquire the post at ``url``, then resolve and persist (the paste entry).

    Own posts only: the author must resolve to ``owner`` through :func:`linked_owner`, else
    :class:`NotYourPost`. The post is read alone and its author checked before the rest of the
    acquisition (parents leg, chase), so a linked account pasting a stranger's post cannot drive
    syndication reads of third-party posts on the shared budget. An unlinked caller is refused
    before any fetch.

    Raises what the acquisition raises (``InvalidTweetUrl``, ``TweetNotAccessible``,
    ``TweetFetchFailed``, ``TweetUpstreamBusy``). ``client`` is for tests.
    """
    linked = owner.x_handle
    if linked is None:
        raise NotYourPost(
            "Link your X account to your Vidit profile first: the import only reads "
            "posts from the handle linked to your account."
        )
    scope = (
        nullcontext(client)
        if client is not None
        else httpx.Client(timeout=20.0, follow_redirects=False)
    )
    with scope as active_client:
        post = read_pasted_post(url, client=active_client)
        author = post.handle
        matched = linked_owner(db, author)
        # Compare by id: ``owner`` and the matched row can be different instances of one account.
        if matched is None or matched.id != owner.id:
            raise NotYourPost(
                f"That post is by @{author}. The import only reads posts from @{linked}, "
                "the X account linked to your Vidit profile."
            )
        acquired = acquire_from_post(post, client=active_client)
        return persist_detections(
            db,
            owner=owner,
            resolution=acquired.resolve(),
            via="paste",
            fetch_media=lambda parsed: fetch_cdn_media(parsed, client=active_client),
        )


def backfill_from_archive(
    db: Session,
    *,
    owner: User,
    archive_dir: Path,
    chase: bool = False,
    on_progress: Callable[[int, int], None] | None = None,
) -> Outcome:
    """Read, stitch, resolve and persist an X export under ``archive_dir``.

    ``chase`` runs the chase step over each stitched thread. Off, the read is pure disk and a
    footage link is stored as a link, with no date and no media.

    Requires ``owner.x_handle``: every provenance permalink and the own-status exclusion are
    written from it (``archive_jobs.process`` gates the worker; this raise is the backstop).
    """
    handle = owner.x_handle
    if handle is None:
        raise ValueError("the archive owner has no linked x_handle")
    threads = stitch(read_tweets(archive_dir, handle=handle))
    with httpx.Client(timeout=20.0, follow_redirects=False) as client:
        if chase:
            threads = [chase_thread(thread, client=client) for thread in threads]
        return persist_detections(
            db,
            owner=owner,
            resolution=resolve_threads(threads),
            via="archive",
            fetch_media=archive_media_fetcher(archive_dir, client=client),
            on_progress=on_progress,
        )
