"""Persist machine detections: the one write path every entry shares.

A ``Resolution``'s detections become ``draft`` rows (:func:`persist_detections`). The
``Detection`` never reaches the ORM, which keeps the engine pure.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter, defaultdict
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
from sqlalchemy.orm import Session

from app.cache import invalidate_points
from app.errors import CodedError
from app.models.case import CaseSource
from app.models.event import (
    ORIGIN_BLUESKY_BOT,
    ORIGIN_X_ARCHIVE,
    ORIGIN_X_BOT,
    STATUS_DRAFT,
    Event,
    EventDetection,
    EventOrigin,
    EventVersion,
)
from app.models.media import Media, MediaRole
from app.models.source import (
    EVIDENCE_ROLES,
    MAX_LINKS_PER_SOURCE,
    CaptureDevice,
    EventSource,
    Source,
    SourceLink,
    SourceRole,
)
from app.models.user import User
from app.services.event_filters import published_events, visible_events
from app.services.events import ImportProvenance, stamp_provenance
from app.services.events.sources import cited_head_ids, delete_orphan_sources
from app.services.evidence_intake import (
    StoredObject,
    media_objects,
    sweep_unreferenced,
)
from app.services.row_locks import lock_event
from app.services.sanitize import extract_image_srcs, html_from_text
from app.services.source_archive import _normalised_target
from app.services.source_match import match_owner_source, url_candidate_predicate
from app.services.storage import (
    PreparedMedia,
    content_sha256,
    detected_media_key,
    prepare_media,
    sweep_keys,
    upload_prepared_media,
    validate_bytes,
)
from app.services.tweet_ingest import (
    DUPLICATE_MEDIA,
    DUPLICATE_SOURCE,
    SOURCE_AMBIGUOUS,
    SOURCE_DATE_UNKNOWN,
    SOURCE_FETCH_FAILED,
    SOURCE_FOOTAGE_MISSING,
    SOURCE_MISSING,
    Detection,
    ParsedMedia,
    Resolution,
    acquire_from_bluesky_post,
    acquire_from_post,
    archive_media_fetcher,
    chase_thread,
    fetch_cdn_media,
    is_bluesky_post_url,
    read_pasted_bluesky_post,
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
    place; anything else live belongs to a human flow.
    """
    if row.deleted_at is not None:
        return "skip"
    if row.hidden_at is not None:
        return "skip"
    if row.version_no > 0:
        return "skip"
    if row.status == STATUS_DRAFT:
        return "upsert"
    return "skip"


def _match_legs(
    *,
    tweet_id: int | None,
    thread_tweet_ids: Sequence[int],
    thread_post_uris: Sequence[str] = (),
    source_url: str | None,
) -> list[ColumnElement[bool]]:
    """The OR legs a row is recognised by (provenance, then source).

    Empty when the work declares no post id, thread or source.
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
    if thread_post_uris:
        legs.append(
            Event.id.in_(
                select(EventDetection.event_id).where(
                    EventDetection.thread_post_uris.overlap(list(thread_post_uris))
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
        thread_post_uris=detection.thread_post_uris,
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
        # A ``draft`` row may have no coordinate; skip it rather than let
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

    The create path stores what resolved regardless. The upsert reads ``complete``, because a
    short list is indistinguishable from "the post lost its media" and would delete what the row
    holds.
    """

    primary_footage: _ResolvedMedia | None
    secondary_footage: tuple[_ResolvedMedia | None, ...]
    proof: tuple[_ResolvedMedia, ...]
    complete: bool


def _first_source_media(
    candidates: Sequence[ParsedMedia], fetch_media: MediaFetcher, media_cache: _MediaCache
) -> tuple[_ResolvedMedia | None, bool]:
    """First source media in ``candidates`` that prepares cleanly, and whether all failed."""
    for parsed in candidates:
        prepared = _prepared_media(parsed, "source", fetch_media, media_cache)
        if prepared is None:
            continue
        return _ResolvedMedia("source", prepared, content_sha256(prepared.cleaned)), False
    return None, bool(candidates)


def _resolve_media(
    detection: Detection, fetch_media: MediaFetcher, media_cache: _MediaCache
) -> _DetectionMedia:
    """The media a detection wants stored, marked incomplete if any declared media went missing.

    Primary source slot first, then each secondary source's first clean media (one file per
    source), then proof images (no cap). A re-import reads the incomplete mark before replacing
    anything.
    """
    primary, missing = _first_source_media(detection.source_media, fetch_media, media_cache)
    secondary: list[_ResolvedMedia | None] = []
    for extra in detection.secondary_sources:
        item, extra_missing = _first_source_media(extra.media, fetch_media, media_cache)
        secondary.append(item)
        if extra_missing:
            missing = True
    proof: list[_ResolvedMedia] = []
    for parsed in detection.proof_media:
        # The proof body holds images only, so a non-image proof media would be an
        # unreadable orphan. Not a miss: nothing could ever store it.
        if parsed.kind != "image":
            continue
        prepared = _prepared_media(parsed, "proof", fetch_media, media_cache)
        if prepared is None:
            missing = True
            continue
        proof.append(_ResolvedMedia("proof", prepared, content_sha256(prepared.cleaned)))
    return _DetectionMedia(primary, tuple(secondary), tuple(proof), not missing)


def _sibling_proof(db: Session, owner_id: uuid.UUID, work: Detection) -> dict[str, Media]:
    """Proof images of the owner's live events whose provenance shares a post with ``work``.

    Read from the database, never carried across transactions: a sibling whose write rolled
    back left no row, so nothing points at the objects its rollback swept.
    """
    legs = _match_legs(
        tweet_id=work.detected_from_post_id,
        thread_tweet_ids=work.thread_tweet_ids,
        thread_post_uris=work.thread_post_uris,
        source_url=None,
    )
    if not legs:
        return {}
    events = select(Event.id).where(
        Event.owner_id == owner_id, Event.deleted_at.is_(None), or_(*legs)
    )
    return {
        m.sha256: m
        for m in db.scalars(select(Media).where(Media.event_id.in_(events)).order_by(Media.id))
    }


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
    proof: Sequence[_ResolvedMedia],
    sibling_proof: dict[str, Media],
    uploaded_keys: list[str],
) -> list[str]:
    """Add ``geo``'s proof rows, naming a sibling's object for the same bytes; returns the
    image URLs."""
    urls: list[str] = []
    for item in proof:
        media = _new_media(sibling_proof.get(item.sha256, item), uploaded_keys)
        media.event_id = geo.id
        db.add(media)
        if media.kind == "image":
            urls.append(media.storage_url)
    return urls


# What an import owns of one source: its role, capture device, title and ordered links.
_SourceShape = tuple[
    SourceRole | None, CaptureDevice | None, str, tuple[tuple[str, datetime | None], ...]
]
_EPOCH_MAX = datetime.max.replace(tzinfo=UTC)


@dataclass(frozen=True)
class _DeclaredSource:
    """One source slot a detection writes, with its optional resolved or stored file."""

    role: SourceRole | None
    capture_device: CaptureDevice | None
    title: str
    links: tuple[tuple[str, datetime | None], ...]
    file: _ResolvedMedia | Media | None


def _ordered_links(
    links: Sequence[tuple[str, datetime | None]],
) -> tuple[tuple[str, datetime | None], ...]:
    return tuple(sorted(links, key=lambda item: (item[1] is None, item[1] or _EPOCH_MAX, item[0])))


def _merge_source_links(
    existing: tuple[tuple[str, datetime | None], ...],
    incoming: Sequence[tuple[str, datetime | None]],
) -> tuple[tuple[str, datetime | None], ...]:
    seen = {url for url, _posted_at in existing}
    combined = list(existing)
    for url, posted_at in incoming:
        if url not in seen and len(combined) < MAX_LINKS_PER_SOURCE:
            seen.add(url)
            combined.append((url, posted_at))
    return _ordered_links(combined)


def _declared_sources(
    work: Detection,
    primary_footage: _ResolvedMedia | Media | None,
    secondary_footage: Sequence[_ResolvedMedia | Media | None],
) -> list[_DeclaredSource]:
    """The sources the engine's work declares, in order, with byte-identical direct sources merged.

    The declared source, ``direct`` with unset capture device (a review may name one), with its
    URL and post time, when there is a URL or footage; then one source per mirror or context link,
    with the role, capture device, title, post time and fetched footage the resolution gave it.
    Two direct sources in the same detection whose files share a SHA-256 collapse into one source
    holding both links.
    """
    raw: list[_DeclaredSource] = []
    if work.source_url is not None:
        raw.append(
            _DeclaredSource(
                "direct", None, "", ((work.source_url, work.source_posted_at),), primary_footage
            )
        )
    elif primary_footage is not None:
        raw.append(_DeclaredSource("direct", None, "", (), primary_footage))
    for extra, extra_file in zip(work.secondary_sources, secondary_footage, strict=True):
        raw.append(
            _DeclaredSource(
                extra.role,
                extra.capture_device,
                extra.title,
                ((extra.url, extra.posted_at),),
                extra_file,
            )
        )

    merged: list[_DeclaredSource] = []
    by_sha: dict[str, int] = {}
    for slot in raw:
        if slot.role == "direct" and slot.file is not None and slot.file.sha256 in by_sha:
            idx = by_sha[slot.file.sha256]
            prev = merged[idx]
            merged[idx] = _DeclaredSource(
                prev.role,
                prev.capture_device,
                prev.title,
                _merge_source_links(prev.links, slot.links),
                prev.file,
            )
            continue
        if slot.role == "direct" and slot.file is not None:
            by_sha[slot.file.sha256] = len(merged)
        merged.append(slot)
    return merged


def _media_digests(file: _ResolvedMedia | Media | None) -> list[str]:
    if file is None:
        return []
    if isinstance(file, Media):
        return [digest for digest in (file.sha256, file.original_sha256) if digest]
    return [digest for digest in (file.sha256, file.prepared.original_sha256) if digest]


def _cite_sources(
    db: Session,
    declared: Sequence[_DeclaredSource],
    *,
    owner_id: uuid.UUID,
    uploaded_keys: list[str],
) -> list[EventSource]:
    """The event-source links a detection declares, each with its own fetched footage.

    Each declared source reuses the best matching live, unhidden, non-site head owned by
    ``owner_id`` (:func:`source_match.match_owner_source`); only an unmatched source is created
    at ``version_no = 0``, and only its footage is uploaded.
    """
    links: list[EventSource] = []
    cited: set[uuid.UUID] = set()
    for position, slot in enumerate(declared):
        source = match_owner_source(
            db,
            owner_id=owner_id,
            sha256s=_media_digests(slot.file),
            urls=[url for url, _posted_at in slot.links],
            has_media=slot.file is not None,
            exclude_ids=cited,
        )
        if source is not None:
            cited.add(source.id)
            # By id: a pending link on a persistent source's collection warns at autoflush.
            links.append(EventSource(role=slot.role, position=position, source_id=source.id))
            continue
        source = Source(
            owner_id=owner_id,
            version_no=0,
            capture_device=slot.capture_device,
            title=slot.title,
            links=[SourceLink(url=url, posted_at=posted_at) for url, posted_at in slot.links],
        )
        if slot.file is not None:
            source.media = _new_media(slot.file, uploaded_keys)
        links.append(EventSource(role=slot.role, position=position, source=source))
    return links


def _source_import_shape(link: EventSource) -> _SourceShape:
    return (
        link.role,
        link.source.capture_device,
        link.source.title,
        _ordered_links([(sl.url, sl.posted_at) for sl in link.source.links]),
    )


def _slot_import_shape(slot: _DeclaredSource) -> _SourceShape:
    return (slot.role, slot.capture_device, slot.title, _ordered_links(slot.links))


def _sources_unchanged(
    db: Session,
    row: Event,
    declared: Sequence[_DeclaredSource],
) -> bool:
    """Whether ``row.event_sources`` already matches what a rebuild would cite."""
    current = list(row.event_sources)
    if len(current) != len(declared):
        return False
    v0_ids = [
        es.source_id
        for es in current
        if es.source.owner_id == row.owner_id
        and es.source.head_id is None
        and es.source.version_no == 0
    ]
    by_event, by_case = cited_head_ids(db, v0_ids, exclude_event_id=row.id)
    shared_v0 = by_event | by_case
    seen: set[uuid.UUID] = set()
    for position, (es, slot) in enumerate(zip(current, declared, strict=True)):
        src = es.source
        if (
            es.role != slot.role
            or es.position != position
            or src.owner_id != row.owner_id
            or src.site_id is not None
            or src.head_id is not None
            or src.deleted_at is not None
            or src.hidden_at is not None
        ):
            return False
        src_sha = src.media.sha256 if src.media is not None else None
        slot_sha = slot.file.sha256 if slot.file is not None else None
        if src_sha != slot_sha:
            return False
        matched = match_owner_source(
            db,
            owner_id=row.owner_id,
            sha256s=_media_digests(slot.file),
            urls=[url for url, _posted_at in slot.links],
            has_media=slot.file is not None,
            exclude_ids=seen,
        )
        is_unshared_v0 = src.version_no == 0 and src.id not in shared_v0
        if is_unshared_v0:
            if matched is not None and matched.id != src.id:
                return False
            if _source_import_shape(es) != _slot_import_shape(slot):
                return False
        elif matched is None or matched.id != src.id:
            return False
        seen.add(src.id)
    return True


def _reused_sources(
    row: Event,
    detection: Detection,
    media_resolution: _DetectionMedia,
    stored_source_media: Sequence[Media],
) -> list[_DeclaredSource]:
    """Rebuild ``detection``'s declared sources pointing at ``row``'s already-stored ``Media``."""
    stored_by_sha = {m.sha256: m for m in stored_source_media}
    stored_by_url: dict[str | None, Media] = {}
    for es in row.event_sources:
        if es.source.media is None:
            continue
        if es.source.links:
            for sl in es.source.links:
                stored_by_url.setdefault(sl.url, es.source.media)
        else:
            stored_by_url.setdefault(None, es.source.media)

    primary_reused: Media | None = None
    if media_resolution.primary_footage is not None:
        primary_reused = stored_by_sha.get(media_resolution.primary_footage.sha256)
    if primary_reused is None and not media_resolution.complete:
        primary_reused = stored_by_url.get(detection.source_url)
        if (
            primary_reused is None
            and (detection.source_url is not None or detection.source_media)
            and stored_source_media
        ):
            primary_reused = stored_source_media[0]

    secondary_reused: list[Media | None] = []
    for extra, sec in zip(
        detection.secondary_sources, media_resolution.secondary_footage, strict=True
    ):
        reused = stored_by_sha.get(sec.sha256) if sec is not None else None
        if reused is None and not media_resolution.complete:
            reused = stored_by_url.get(extra.url)
        secondary_reused.append(reused)

    return _declared_sources(detection, primary_reused, secondary_reused)


def _provenance(work: Detection, origin: EventOrigin) -> ImportProvenance:
    return ImportProvenance(
        tweet_id=work.detected_from_post_id,
        url=work.detected_from_url,
        thread_tweet_ids=list(work.thread_tweet_ids),
        thread_post_uris=list(work.thread_post_uris),
        origin=origin,
        post_at=work.detected_post_at,
    )


def _persist_one(
    db: Session,
    *,
    owner: User,
    detection: Detection,
    origin: EventOrigin,
    fetch_media: MediaFetcher,
    media_cache: _MediaCache,
) -> Event:
    media_resolution = _resolve_media(detection, fetch_media, media_cache)
    declared = _declared_sources(
        detection, media_resolution.primary_footage, media_resolution.secondary_footage
    )
    uploaded_keys: list[str] = []
    try:
        geo = Event(
            owner_id=owner.id,
            title=detection.title,
            coords=from_shape(Point(detection.coordinate.lng, detection.coordinate.lat), srid=4326),
            proof=html_from_text(detection.proof_text),
            occurred_date=detection.occurred_date,
            status=STATUS_DRAFT,
            drafted_at=datetime.now(UTC),
        )
        # Written once (see :func:`_apply_import_fields`).
        stamp_provenance(geo, _provenance(detection, origin))
        db.add(geo)
        db.flush()  # populate geo.id for the Media FK

        sibling_proof = _sibling_proof(db, owner.id, detection)
        proof_image_urls = _store_proof(
            db, geo, media_resolution.proof, sibling_proof, uploaded_keys
        )
        # Mirrors and context links already normalized and capped by the resolution.
        geo.event_sources = _cite_sources(
            db,
            declared,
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


def _drop_sources(db: Session, row: Event) -> list[StoredObject]:
    """Unlink every source of ``row`` and delete those ``v0`` draft heads no other event or case
    cites. Returns the files of the heads that went with them (:func:`delete_orphan_sources`),
    to sweep.

    Validated ``v1+`` sources and sources a sibling still cites keep their rows, links, and
    files; their objects go only through the caller's :func:`evidence_intake.sweep_unreferenced`.
    """
    old_source_ids = [es.source_id for es in row.event_sources]
    row.event_sources = []
    # Flush the unlinks (and any proof deletes) before the new rows land beside them.
    db.flush()
    return delete_orphan_sources(
        db,
        old_source_ids,
        owner_id=row.owner_id,
        draft_only=True,
        include_named_files=True,
    )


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
    ``updated_at`` stays still. ``id``, ``owner_id``, ``created_at``, ``drafted_at``,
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
    declared_resolved = _declared_sources(
        detection, media_resolution.primary_footage, media_resolution.secondary_footage
    )
    resolved: list[_ResolvedMedia] = [
        slot.file for slot in declared_resolved if isinstance(slot.file, _ResolvedMedia)
    ] + list(media_resolution.proof)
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
            reuse_media = len(image_srcs) == len(media_resolution.proof)
    uploaded_keys: list[str] = []
    replaced: list[StoredObject] = []
    try:
        changed = _apply_import_fields(row, detection)
        if reuse_media:
            proof_image_urls = extract_image_srcs(row.proof)
            declared_reused = _reused_sources(row, detection, media_resolution, stored_source_media)
            if not _sources_unchanged(db, row, declared_reused):
                replaced.extend(_drop_sources(db, row))
                # The stored object is named again when no existing owner source holds it.
                row.event_sources = _cite_sources(
                    db,
                    declared_reused,
                    owner_id=row.owner_id,
                    uploaded_keys=uploaded_keys,
                )
                changed = True
        else:
            replaced = media_objects(stored)
            for media in list(row.media):
                db.delete(media)
            replaced.extend(_drop_sources(db, row))
            sibling_proof = _sibling_proof(db, row.owner_id, detection)
            proof_image_urls = _store_proof(
                db, row, media_resolution.proof, sibling_proof, uploaded_keys
            )
            row.event_sources = _cite_sources(
                db,
                declared_resolved,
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


def _rows_with_duplicate_source(db: Session, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """The rows whose evidence source URL matches another live public source with different
    media bytes (or without media on either side).

    Exact byte matches are reported by :func:`_rows_with_duplicate_media`. Sources created
    exclusively for rows in this pass do not flag each other.
    """
    own = set(ids)
    event_sources: list[tuple[uuid.UUID, uuid.UUID, str | None, tuple[str, str, str]]] = []
    all_norms: dict[tuple[str, str, str], None] = {}
    for chunk in _id_chunks(ids):
        rows = (
            db.query(EventSource.event_id, Source.id, Media.sha256, SourceLink.url)
            .join(Source, Source.id == EventSource.source_id)
            .join(SourceLink, SourceLink.source_id == Source.id)
            .outerjoin(Media, Media.source_id == Source.id)
            .filter(
                EventSource.event_id.in_(chunk),
                EventSource.role.in_(EVIDENCE_ROLES),
            )
            .all()
        )
        for event_id, source_id, sha, url in rows:
            norm = _normalised_target(url)
            if norm is None:
                continue
            event_sources.append((event_id, source_id, sha, norm))
            all_norms[norm] = None
    if not all_norms:
        return set()

    norms_list = list(all_norms)
    by_norm: dict[tuple[str, str, str], list[tuple[uuid.UUID, str | None]]] = defaultdict(list)
    candidate_ids: set[uuid.UUID] = set()
    for start in range(0, len(norms_list), 20):
        batch = norms_list[start : start + 20]
        batch_set = set(batch)
        predicates = [url_candidate_predicate(norm) for norm in batch]
        found = (
            db.query(Source.id, Media.sha256, SourceLink.url)
            .join(SourceLink, SourceLink.source_id == Source.id)
            .outerjoin(Media, Media.source_id == Source.id)
            .filter(
                Source.site_id.is_(None),
                Source.head_id.is_(None),
                Source.deleted_at.is_(None),
                Source.hidden_at.is_(None),
                Source.owner.has(User.deleted_at.is_(None)),
                or_(*predicates),
            )
            .all()
        )
        for other_id, other_sha, other_url in found:
            norm = _normalised_target(other_url)
            if norm in batch_set:
                by_norm[norm].append((other_id, other_sha))
                candidate_ids.add(other_id)
    if not candidate_ids:
        return set()

    pass_only: set[uuid.UUID] = set()
    for chunk in _id_chunks(list(candidate_ids)):
        in_pass: set[uuid.UUID] = set()
        outside: set[uuid.UUID] = set()
        for src_id, ev_id in db.execute(
            select(EventSource.source_id, EventSource.event_id).where(
                EventSource.source_id.in_(chunk)
            )
        ):
            if ev_id in own:
                in_pass.add(src_id)
            else:
                outside.add(src_id)
        remaining = in_pass - outside
        if not remaining:
            continue
        in_case = set(
            db.scalars(
                select(CaseSource.source_id).where(CaseSource.source_id.in_(list(remaining)))
            )
        )
        pass_only.update(remaining - in_case)

    flagged: set[uuid.UUID] = set()
    for event_id, source_id, sha, norm in event_sources:
        for other_id, other_sha in by_norm.get(norm, ()):
            if other_id == source_id or other_id in pass_only:
                continue
            if sha is not None and other_sha is not None and sha == other_sha:
                continue
            flagged.add(event_id)
            break
    return flagged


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
    duplicated_source = _rows_with_duplicate_source(db, ids)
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
        if event_id in duplicated_source:
            raised.append(DUPLICATE_SOURCE)
        counts.update(raised)
    return counts


def persist_detections(
    db: Session,
    *,
    owner: User,
    resolution: Resolution,
    origin: EventOrigin,
    fetch_media: MediaFetcher,
    on_progress: Callable[[int, int], None] | None = None,
) -> Outcome:
    """Persist each of the resolution's detections as a ``draft`` ``Event`` owned by ``owner``.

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
                        origin=origin,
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
        # A ``draft`` row is public on landing, so drop the ``/points`` cache, once per pass.
        invalidate_points()
    return outcome


def published_event_ids(db: Session, event_ids: Sequence[uuid.UUID]) -> list[uuid.UUID]:
    """Return the ids in ``event_ids`` that refer to live published events, preserving order."""
    if not event_ids:
        return []
    live = set(
        db.scalars(
            select(Event.id).where(
                Event.id.in_(event_ids),
                published_events(),
                Event.version_no > 0,
                *visible_events(),
            )
        ).all()
    )
    seen: set[uuid.UUID] = set()
    ordered: list[uuid.UUID] = []
    for event_id in event_ids:
        if event_id in live and event_id not in seen:
            seen.add(event_id)
            ordered.append(event_id)
    return ordered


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


def linked_x_handles(db: Session) -> list[str]:
    """Every ``x_handle`` belonging to a live Vidit account, sorted lowercase."""
    rows = (
        db.query(User.x_handle)
        .filter(
            User.x_handle.isnot(None),
            User.deleted_at.is_(None),
            User.is_active.is_(True),
        )
        .all()
    )
    return sorted({raw.strip().lower() for (raw,) in rows if isinstance(raw, str) and raw.strip()})


def linked_bluesky_owner(
    db: Session, *, did: str | None = None, handle: str | None = None
) -> User | None:
    """The live Vidit account linked to Bluesky ``did`` or ``handle``, or ``None``.

    Matches on immutable ``bluesky_did`` first, falling back to lowercase ``bluesky_handle``
    when the DID was not yet stored. When matched by handle with a known DID, opportunistically
    backfills ``bluesky_did`` if unclaimed.
    """
    if did:
        by_did = (
            db.query(User)
            .filter(
                User.bluesky_did == did,
                User.deleted_at.is_(None),
                User.is_active.is_(True),
            )
            .first()
        )
        if by_did is not None:
            return by_did
    if handle:
        normalised = handle.strip().removeprefix("@").lower()
        by_handle = (
            db.query(User)
            .filter(
                User.bluesky_handle == normalised,
                User.deleted_at.is_(None),
                User.is_active.is_(True),
            )
            .first()
        )
        if by_handle is not None:
            if did and by_handle.bluesky_did is None:
                taken = db.query(User.id).filter(User.bluesky_did == did).first()
                if taken is None:
                    by_handle.bluesky_did = did
                    db.flush()
            return by_handle
    return None


class NotYourPost(CodedError):
    """The pasted post is not the caller's own."""

    code = "not_your_post"
    status_code = 400


def _import_pasted_bluesky_post(
    db: Session,
    *,
    owner: User,
    url: str,
    client: httpx.Client | None = None,
) -> Outcome:
    if owner.bluesky_handle is None and owner.bluesky_did is None:
        raise NotYourPost(
            "Link your Bluesky account to your Vidit profile first: the import only reads "
            "posts from the Bluesky account linked to your profile."
        )
    scope = (
        nullcontext(client)
        if client is not None
        else httpx.Client(timeout=20.0, follow_redirects=False)
    )
    with scope as active_client:
        post = read_pasted_bluesky_post(url, client=active_client)
        matched = linked_bluesky_owner(db, did=post.author_did, handle=post.handle)
        if matched is None or matched.id != owner.id:
            linked_display = owner.bluesky_handle or owner.bluesky_did
            raise NotYourPost(
                f"That post is by @{post.handle}. The import only reads posts from "
                f"@{linked_display}, the Bluesky account linked to your Vidit profile."
            )
        acquired = acquire_from_bluesky_post(post, client=active_client)
        return persist_detections(
            db,
            owner=owner,
            resolution=acquired.resolve(),
            origin=ORIGIN_BLUESKY_BOT,
            fetch_media=lambda parsed: fetch_cdn_media(parsed, client=active_client),
        )


def import_pasted_post(
    db: Session,
    *,
    owner: User,
    url: str,
    client: httpx.Client | None = None,
) -> Outcome:
    """Acquire the X or Bluesky post at ``url``, then resolve and persist (the paste entry).

    Own posts only: the author must resolve to ``owner`` through :func:`linked_owner` or
    :func:`linked_bluesky_owner`, else :class:`NotYourPost`. The post is read alone and its
    author checked before the rest of the acquisition (parents leg, chase), so a linked account
    pasting a stranger's post cannot drive upstream reads of third-party posts.
    """
    if is_bluesky_post_url(url):
        return _import_pasted_bluesky_post(db, owner=owner, url=url, client=client)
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
            origin=ORIGIN_X_BOT,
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
            origin=ORIGIN_X_ARCHIVE,
            fetch_media=archive_media_fetcher(archive_dir, client=client),
            on_progress=on_progress,
        )
