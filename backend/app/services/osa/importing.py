"""OSA 0.5.0 document and ``.osa.zip`` import into Vidit."""

from __future__ import annotations

import copy
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from html import escape as html_escape
from typing import Any, Protocol

from geoalchemy2.shape import from_shape
from shapely.geometry import Point
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.cache import invalidate_points
from app.config import settings
from app.core.urls import safe_link_href
from app.database import integrity_error_constraint
from app.models.case import Case, CaseEvent, CaseSource
from app.models.conflict import Conflict
from app.models.event import (
    ORIGIN_AZIMUT,
    ORIGIN_OSA,
    STATUS_CLOSED,
    STATUS_DRAFT,
    STATUS_GEOLOCATED,
    Event,
    EventOrigin,
)
from app.models.media import Media
from app.models.source import (
    MAX_CLIPS_PER_SOURCE,
    SOURCE_TITLE_MAX_LENGTH,
    EventSource,
    PostedAtPrecision,
    Source,
    SourceLink,
    SourceRole,
)
from app.models.tag import NAME_MAX_LENGTH as TAG_NAME_MAX_LENGTH
from app.models.tag import Tag
from app.models.user import User
from app.schemas import blank_is_none
from app.schemas.osa import (
    OsaImportCounts,
    OsaImportResult,
    OsaSourceImportCounts,
    as_utc,
    extract_occurred_date_time,
    instant_from_time_value,
)
from app.services import versions
from app.services.cases import sync_case_sources
from app.services.events.lifecycle import credit_geolocator
from app.services.events.queries import CREDIT_LOAD, SOURCE_LOAD, SOURCE_RELATIONS
from app.services.events.sources import (
    keep_cited_version,
    keep_withheld,
    publish_floor_missing,
    read_content,
    set_graphic,
)
from app.services.evidence_intake import (
    StoredObject,
    media_objects,
    prune_unreferenced_proof_media,
    sweep_unreferenced,
)
from app.services.evidence_processing import EvidenceProcessingError
from app.services.row_locks import lock_row
from app.services.sanitize import html_text
from app.services.source_match import match_owner_source
from app.services.storage import (
    ALLOWED_IMAGE_TYPES,
    ALLOWED_VIDEO_TYPES,
    PreparedMedia,
    UploadResult,
    content_sha256,
    prepare_media,
    safe_original_filename,
    sweep_keys,
    upload_prepared_source,
    upload_proof_bytes,
    upload_source_bytes,
    validate_bytes,
)

from .errors import OsaConflictNotFoundError, OsaImportConflictError
from .extensions import build_osa_extensions, extract_extensions
from .markdown import osa_markdown_to_html
from .package import ParsedOsaInput


def _parse_instant(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def _parse_posted_at(value: str) -> tuple[datetime, PostedAtPrecision]:
    if len(value) == 10:
        parsed_day = date.fromisoformat(value)
        return datetime(parsed_day.year, parsed_day.month, parsed_day.day, tzinfo=UTC), "day"
    return _parse_instant(value), "instant"


def _trimmed(value: str | None, max_len: int | None = None) -> str | None:
    cleaned = blank_is_none(value)
    if cleaned is None:
        return None
    return cleaned[:max_len] if max_len is not None else cleaned


def _passive_media_fields(media_doc: Mapping[str, Any]) -> dict[str, Any]:
    passive: dict[str, Any] = {}
    if isinstance(credit := media_doc.get("credit"), str) and credit.strip():
        passive["credit"] = credit.strip()
    if isinstance(lic := media_doc.get("license"), str) and lic.strip():
        passive["license"] = lic.strip()
    passive.update(extract_extensions(media_doc))
    return passive


def _build_source_passive(src_doc: Mapping[str, Any]) -> dict[str, Any]:
    passive: dict[str, Any] = {}
    if isinstance(publisher := src_doc.get("publisher"), Mapping):
        passive["publisher"] = copy.deepcopy(dict(publisher))
    if isinstance(lic := src_doc.get("license"), str) and lic.strip():
        passive["license"] = lic.strip()
    if isinstance(origin := src_doc.get("origin"), Mapping):
        passive["origin"] = copy.deepcopy(dict(origin))
    media_doc = src_doc.get("media")
    if isinstance(media_doc, Mapping):
        media_passive = _passive_media_fields(media_doc)
        if media_passive:
            passive["media"] = media_passive
    return passive


def _osa_event_origin(document: Mapping[str, Any], ev_doc: Mapping[str, Any]) -> EventOrigin:
    ev_origin = ev_doc.get("origin")
    tool: Any = ev_origin.get("tool") if isinstance(ev_origin, Mapping) else None
    if not isinstance(tool, str) or not tool.strip():
        producer = document.get("producer")
        tool = producer.get("tool") if isinstance(producer, Mapping) else None
    if isinstance(tool, str) and "azimut" in tool.lower():
        return ORIGIN_AZIMUT
    return ORIGIN_OSA


def _build_event_passive(
    ev_doc: Mapping[str, Any],
    *,
    proof_media_passive: Mapping[str, dict[str, Any]],
) -> dict[str, Any]:
    passive: dict[str, Any] = {}

    loc = ev_doc.get("location")
    if isinstance(loc, Mapping):
        loc_passive: dict[str, Any] = {}
        for key in ("confidence", "radius_m", "footprint"):
            if key in loc and loc[key] is not None:
                loc_passive[key] = copy.deepcopy(loc[key])
        loc_passive.update(extract_extensions(loc))
        if loc_passive:
            passive["location"] = loc_passive

    if ev_doc.get("time"):
        passive["time"] = copy.deepcopy(list(ev_doc["time"]))

    proof_doc = ev_doc.get("proof") or {}
    if proof_doc.get("points"):
        passive["proof_points"] = copy.deepcopy(list(proof_doc["points"]))
    if proof_media_passive:
        passive["proof_media"] = copy.deepcopy(dict(proof_media_passive))

    passive["authors"] = copy.deepcopy(list(ev_doc["authors"]))
    if ev_doc.get("topics"):
        passive["topics"] = list(ev_doc["topics"])
    if isinstance(lic := ev_doc.get("license"), str) and lic.strip():
        passive["license"] = lic.strip()
    if isinstance(origin := ev_doc.get("origin"), Mapping):
        passive["origin"] = copy.deepcopy(dict(origin))

    return passive


def _build_case_passive(case_doc: Mapping[str, Any]) -> dict[str, Any]:
    passive: dict[str, Any] = {}
    if case_doc.get("authors"):
        passive["authors"] = copy.deepcopy(list(case_doc["authors"]))
    if case_doc.get("topics"):
        passive["topics"] = list(case_doc["topics"])
    if case_doc.get("tags"):
        passive["tags"] = list(case_doc["tags"])
    if isinstance(lic := case_doc.get("license"), str) and lic.strip():
        passive["license"] = lic.strip()
    if isinstance(origin := case_doc.get("origin"), Mapping):
        passive["origin"] = copy.deepcopy(dict(origin))
    event_refs: dict[str, dict[str, Any]] = {}
    for ref in case_doc.get("events", []):
        if isinstance(ref, Mapping) and isinstance(ref.get("id"), str):
            ref_exts = extract_extensions(ref)
            if ref_exts:
                event_refs[ref["id"]] = ref_exts
    if event_refs:
        passive["event_refs"] = event_refs
    return passive


def _event_source_refs(ev_doc: Mapping[str, Any]) -> set[str]:
    refs = {ref["id"] for ref in ev_doc.get("sources", [])}
    for time_doc in ev_doc.get("time", []):
        if "source" in time_doc:
            refs.add(time_doc["source"])
    for pt_doc in ev_doc.get("proof", {}).get("points", []):
        if "source" in pt_doc:
            refs.add(pt_doc["source"])
    return refs


def _get_or_create_tags(db: Session, names: Sequence[str], *, cache: dict[str, Tag]) -> list[Tag]:
    cleaned_names = list(
        dict.fromkeys(
            trimmed for raw in names if (trimmed := _trimmed(raw, TAG_NAME_MAX_LENGTH)) is not None
        )
    )
    if not cleaned_names:
        return []
    missing = [name for name in cleaned_names if name not in cache]
    if missing:
        for row in db.query(Tag).filter(Tag.name.in_(missing)).all():
            cache[row.name] = row
        for name in missing:
            if name in cache:
                continue
            tag = Tag(name=name)
            try:
                with db.begin_nested():
                    db.add(tag)
                    db.flush()
                cache[name] = tag
            except IntegrityError:
                existing = db.query(Tag).filter(Tag.name == name).first()
                if existing is not None:
                    cache[name] = existing
    return sorted((cache[name] for name in cleaned_names if name in cache), key=lambda t: t.name)


class _HasOsaIds(Protocol):
    id: uuid.UUID
    osa_id: uuid.UUID | None


def _index_by_osa_or_id[T: _HasOsaIds](
    rows: Sequence[T], target_uuids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, T]:
    by_osa: dict[uuid.UUID, T] = {}
    by_id: dict[uuid.UUID, T] = {}
    for row in rows:
        if row.osa_id is not None:
            by_osa[row.osa_id] = row
        by_id[row.id] = row
    matched: dict[uuid.UUID, T] = {}
    for target in target_uuids:
        found = by_osa.get(target) or by_id.get(target)
        if found is not None:
            matched[target] = found
    return matched


def _lock_reusable_sources(
    db: Session, *, source_uuids: Sequence[uuid.UUID], owner_id: uuid.UUID
) -> dict[uuid.UUID, Source]:
    """Lock the live non-site heads ``owner_id`` owns that ``source_uuids`` name, by ``osa_id``,
    by id, or by the id of one of their superseded versions."""
    ids = list(dict.fromkeys(source_uuids))
    if not ids:
        return {}
    head_of_version: dict[uuid.UUID, uuid.UUID] = {
        version_id: head_id
        for version_id, head_id in db.execute(
            select(Source.id, Source.head_id).where(Source.id.in_(ids), Source.head_id.is_not(None))
        ).tuples()
        if head_id is not None
    }
    rows = (
        lock_row(
            db,
            Source,
            or_(Source.osa_id.in_(ids), Source.id.in_([*ids, *head_of_version.values()])),
            Source.site_id.is_(None),
            Source.head_id.is_(None),
            Source.deleted_at.is_(None),
            Source.owner_id == owner_id,
        )
        .options(*SOURCE_RELATIONS)
        .order_by(Source.id)
        .all()
    )
    matched = _index_by_osa_or_id(rows, ids)
    heads = {row.id: row for row in rows}
    for version_id, head_id in head_of_version.items():
        if version_id not in matched and head_id in heads:
            matched[version_id] = heads[head_id]
    return matched


def _lock_existing_events(
    db: Session, *, event_uuids: Sequence[uuid.UUID], owner_id: uuid.UUID
) -> dict[uuid.UUID, Event]:
    """Lock all events owned by ``owner_id`` matching ``event_uuids`` in id order."""
    ids = list(dict.fromkeys(event_uuids))
    if not ids:
        return {}
    rows = (
        lock_row(
            db,
            Event,
            Event.owner_id == owner_id,
            or_(Event.osa_id.in_(ids), Event.id.in_(ids)),
        )
        .options(
            selectinload(Event.media),
            selectinload(Event.tags),
            selectinload(Event.conflicts),
            CREDIT_LOAD,
            SOURCE_LOAD,
        )
        .order_by(Event.id)
        .all()
    )
    return _index_by_osa_or_id(rows, ids)


def _lock_existing_cases(
    db: Session, *, case_uuids: Sequence[uuid.UUID], owner_id: uuid.UUID
) -> dict[uuid.UUID, Case]:
    """Lock all cases owned by ``owner_id`` matching ``case_uuids`` in id order."""
    ids = list(dict.fromkeys(case_uuids))
    if not ids:
        return {}
    rows = (
        lock_row(
            db,
            Case,
            Case.owner_id == owner_id,
            or_(Case.osa_id.in_(ids), Case.id.in_(ids)),
        )
        .options(
            selectinload(Case.items),
            selectinload(Case.case_sources)
            .joinedload(CaseSource.source)
            .options(selectinload(Source.media)),
        )
        .order_by(Case.id)
        .all()
    )
    return _index_by_osa_or_id(rows, ids)


def _track_uploaded_keys(uploaded_keys: list[str], result: UploadResult) -> None:
    uploaded_keys.append(result.key)
    uploaded_keys.extend(result.derivative_keys)


def _prepare_package_source_media(
    media_doc: Mapping[str, Any],
    *,
    package_files: Mapping[str, bytes],
    warnings: list[str],
    context_label: str,
) -> tuple[PreparedMedia, str, str | None] | None:
    """Validate and strip one bundled OSA source media file without uploading yet."""
    sha256 = str(media_doc["sha256"]).lower()
    raw = package_files.get(sha256)
    if raw is None:
        return None
    mime = str(media_doc["mime"]).lower()
    if mime in ALLOWED_IMAGE_TYPES:
        kind = "image"
    elif mime in ALLOWED_VIDEO_TYPES:
        kind = "video"
    else:
        warnings.append(f"{context_label}: skipped unsupported source media type {mime}.")
        return None
    try:
        validate_bytes(raw, mime)
        prepared = prepare_media(raw, mime)
    except (ValueError, EvidenceProcessingError) as exc:
        warnings.append(f"{context_label}: could not store bundled file {sha256[:12]} ({exc}).")
        return None
    cleaned_sha = content_sha256(prepared.cleaned)
    declared_original = media_doc.get("original_sha256")
    if isinstance(declared_original, str) and declared_original:
        original_sha256: str | None = declared_original.lower()
    elif cleaned_sha != sha256:
        original_sha256 = sha256
    else:
        original_sha256 = None
    return prepared, kind, original_sha256


def _store_package_media(
    media_doc: Mapping[str, Any],
    *,
    package_files: Mapping[str, bytes],
    role: str,
    user_id: uuid.UUID,
    uploaded_keys: list[str],
    warnings: list[str],
    context_label: str,
) -> tuple[UploadResult, str, str | None] | None:
    """Validate, strip, and upload one bundled OSA media file."""
    sha256 = str(media_doc["sha256"]).lower()
    raw = package_files.get(sha256)
    if raw is None:
        return None
    mime = str(media_doc["mime"]).lower()
    if role == "proof":
        if mime not in ALLOWED_IMAGE_TYPES:
            warnings.append(f"{context_label}: skipped unsupported proof media type {mime}.")
            return None
        kind = "image"
    elif mime in ALLOWED_IMAGE_TYPES:
        kind = "image"
    elif mime in ALLOWED_VIDEO_TYPES:
        kind = "video"
    else:
        warnings.append(f"{context_label}: skipped unsupported source media type {mime}.")
        return None

    try:
        if role == "proof":
            result = upload_proof_bytes(raw, mime, user_id)
        else:
            result = upload_source_bytes(raw, mime)
    except (ValueError, EvidenceProcessingError) as exc:
        warnings.append(f"{context_label}: could not store bundled file {sha256[:12]} ({exc}).")
        return None

    _track_uploaded_keys(uploaded_keys, result)
    declared_original = media_doc.get("original_sha256")
    if isinstance(declared_original, str) and declared_original:
        original_sha256: str | None = declared_original.lower()
    elif result.sha256 != sha256:
        original_sha256 = sha256
    else:
        original_sha256 = None
    return result, kind, original_sha256


def _media_matches_digest(media: Media | None, media_doc: Mapping[str, Any]) -> bool:
    if media is None:
        return False
    digests = {str(media_doc["sha256"]).lower()}
    if isinstance(media_doc.get("original_sha256"), str):
        digests.add(media_doc["original_sha256"].lower())
    stored = {media.sha256.lower()}
    if media.original_sha256:
        stored.add(media.original_sha256.lower())
    return bool(digests & stored)


def _build_source_links(links_doc: Sequence[Mapping[str, Any]]) -> list[SourceLink]:
    rows: list[SourceLink] = []
    seen_urls: set[str] = set()
    for link in links_doc:
        url = str(link["url"]).strip()
        if not url or url in seen_urls or safe_link_href(url) is None:
            continue
        seen_urls.add(url)
        posted_at: datetime | None = None
        precision: PostedAtPrecision = "instant"
        if link.get("posted_at"):
            posted_at, precision = _parse_posted_at(str(link["posted_at"]))
        snapshot_url: str | None = None
        archive_provider = None
        archived_at: datetime | None = None
        archive = link.get("archive")
        if isinstance(archive, Mapping) and safe_link_href(str(archive["url"])) is not None:
            snapshot_url = str(archive["url"]).strip()
            archive_provider = archive["provider"]
            if archive.get("archived_at"):
                archived_at = _parse_instant(str(archive["archived_at"]))
        rows.append(
            SourceLink(
                url=url,
                posted_at=posted_at,
                posted_at_precision=precision,
                snapshot_url=snapshot_url,
                archive_provider=archive_provider,
                archived_at=archived_at,
            )
        )
    return rows


def _resolve_conflicts_for_topics(
    topics: Sequence[str],
    *,
    by_qid: Mapping[str, Conflict],
    extra_conflict: Conflict | None,
) -> list[Conflict]:
    resolved: dict[uuid.UUID, Conflict] = {}
    for qid in topics:
        conflict = by_qid.get(qid)
        if conflict is not None:
            resolved[conflict.id] = conflict
    if extra_conflict is not None:
        resolved[extra_conflict.id] = extra_conflict
    return sorted(resolved.values(), key=lambda c: c.name)


def import_osa_payload(
    db: Session,
    *,
    parsed: ParsedOsaInput,
    current_user: User,
    conflict_id: uuid.UUID | None = None,
    force_draft: bool = False,
    reuse_source_id: uuid.UUID | None = None,
    origin: EventOrigin | None = None,
) -> OsaImportResult:
    """Import a validated OSA 0.5.0 document (and optional package media) for ``current_user``.

    ``origin`` sets the origin of every event the import creates; without it, the document's
    producer decides.
    """
    document = parsed.document
    package_files = parsed.files
    warnings: list[str] = []
    uploaded_keys: list[str] = []

    extra_conflict: Conflict | None = None
    if conflict_id is not None:
        extra_conflict = db.get(Conflict, conflict_id)
        if extra_conflict is None:
            raise OsaConflictNotFoundError(f"Conflict {conflict_id} not found")

    all_topics = {qid for record in document.get("events", []) for qid in record.get("topics", [])}
    conflicts_by_qid = (
        {
            row.wikidata_id: row
            for row in db.query(Conflict).filter(Conflict.wikidata_id.in_(all_topics)).all()
            if row.wikidata_id is not None
        }
        if all_topics
        else {}
    )

    # Lock existing Case -> Event -> Source rows before planning/mutating so concurrent
    # imports and case/event edits serialize without AB-BA deadlocks, and skipped records
    # (including withheld, closed, or soft-deleted collisions) never mutate or duplicate.
    raw_cases = document.get("cases", [])
    raw_events = document.get("events", [])
    raw_sources = document.get("sources", [])
    existing_cases = _lock_existing_cases(
        db,
        case_uuids=[uuid.UUID(case_doc["id"]) for case_doc in raw_cases],
        owner_id=current_user.id,
    )
    existing_events = _lock_existing_events(
        db,
        event_uuids=[uuid.UUID(ev_doc["id"]) for ev_doc in raw_events],
        owner_id=current_user.id,
    )
    existing_sources = _lock_reusable_sources(
        db,
        source_uuids=[uuid.UUID(src_doc["id"]) for src_doc in raw_sources],
        owner_id=current_user.id,
    )
    # The entry that writes each reused head: the one naming the head itself rather than one of
    # its superseded versions, else the first.
    writers: dict[uuid.UUID, str] = {}
    for src_doc in raw_sources:
        src_uuid = uuid.UUID(src_doc["id"])
        head = existing_sources.get(src_uuid)
        if head is not None and (head.id not in writers or src_uuid in (head.id, head.osa_id)):
            writers[head.id] = src_doc["id"]

    event_plans: list[tuple[dict[str, Any], Event | None, bool]] = []
    active_source_ids: set[str] = set()
    skipped_source_ids: set[str] = set()
    for ev_doc in raw_events:
        event_uuid = uuid.UUID(ev_doc["id"])
        incoming_updated_at = _parse_instant(ev_doc["updated_at"])
        existing = existing_events.get(event_uuid)
        skip = False
        if existing is not None:
            existing_updated_at = as_utc(existing.updated_at or existing.created_at)
            if (
                existing.deleted_at is not None
                or existing.hidden_at is not None
                or existing.status == STATUS_CLOSED
                or incoming_updated_at <= existing_updated_at
            ):
                skip = True
        event_plans.append((ev_doc, existing, skip))
        refs = _event_source_refs(ev_doc)
        (skipped_source_ids if skip else active_source_ids).update(refs)

    case_plans: list[tuple[dict[str, Any], Case | None, bool]] = []
    for case_doc in raw_cases:
        case_uuid = uuid.UUID(case_doc["id"])
        incoming_updated_at = _parse_instant(case_doc["updated_at"])
        existing_case = existing_cases.get(case_uuid)
        skip_case = False
        if existing_case is not None:
            existing_updated_at = as_utc(existing_case.updated_at or existing_case.created_at)
            if (
                existing_case.deleted_at is not None
                or existing_case.hidden_at is not None
                or incoming_updated_at <= existing_updated_at
            ):
                skip_case = True
        case_plans.append((case_doc, existing_case, skip_case))
        refs = {ref["id"] for ref in case_doc.get("sources", [])}
        (skipped_source_ids if skip_case else active_source_ids).update(refs)

    skipped_only_source_ids = skipped_source_ids - active_source_ids

    # The events this import rewrites, as they stand before it changes a source: the version
    # each one files holds this state, and each moves to the new content of the sources it cites.
    rewritten_events = [
        existing for _ev_doc, existing, skip in event_plans if existing is not None and not skip
    ]
    snapshots = {event.id: versions.build_snapshot(event) for event in rewritten_events}

    # A source's capture position and capture time are the camera point and the observed
    # instant of the last rewritten event citing it.
    capture_positions: dict[str, Any] = {}
    captured_ats: dict[str, datetime | None] = {}
    for ev_doc, _existing, skip in event_plans:
        if skip:
            continue
        cameras: dict[str, Any] = {}
        for pt_doc in (ev_doc.get("proof") or {}).get("points", []):
            src_ref = pt_doc.get("source")
            if pt_doc.get("role") == "camera" and isinstance(src_ref, str):
                cameras.setdefault(
                    src_ref,
                    from_shape(Point(float(pt_doc["lng"]), float(pt_doc["lat"])), srid=4326),
                )
        observed: dict[str, datetime] = {}
        for time_doc in ev_doc.get("time", []):
            src_ref = time_doc.get("source")
            instant = instant_from_time_value(str(time_doc["value"]))
            if time_doc.get("role") == "observed" and isinstance(src_ref, str) and instant:
                observed.setdefault(src_ref, instant)
        for ref in ev_doc.get("sources", []):
            capture_positions[ref["id"]] = cameras.get(ref["id"])
            captured_ats[ref["id"]] = observed.get(ref["id"])

    event_counts = OsaImportCounts()
    case_counts = OsaImportCounts()
    sources_created = 0
    sources_reused = 0
    created_event_ids: list[uuid.UUID] = []
    draft_event_ids: list[uuid.UUID] = []
    created_case_ids: list[uuid.UUID] = []
    created_source_ids: list[uuid.UUID] = []
    tag_cache: dict[str, Tag] = {}
    source_map: dict[str, Source] = {}
    newly_created_sources: dict[uuid.UUID, Source] = {}
    unreferenced_source_ids: set[uuid.UUID] = set()
    geolocated_cited_source_ids: set[uuid.UUID] = set()
    draft_cited_source_ids: set[uuid.UUID] = set()
    case_cited_source_ids: set[uuid.UUID] = set()
    event_map: dict[str, Event] = {}
    dropped_objects: list[StoredObject] = []

    reused_source: Source | None = None
    if reuse_source_id is not None:
        candidate = (
            db.query(Source)
            .options(*SOURCE_RELATIONS)
            .filter(
                Source.id == reuse_source_id,
                Source.head_id.is_(None),
                Source.deleted_at.is_(None),
            )
            .first()
        )
        if candidate is not None and (
            candidate.hidden_at is None
            or candidate.owner_id == current_user.id
            or current_user.is_admin
        ):
            reused_source = candidate

    try:
        # 1. Sources
        for src_doc in raw_sources:
            src_id_str = src_doc["id"]
            src_uuid = uuid.UUID(src_id_str)
            if reused_source is not None and (
                src_uuid == reused_source.id
                or (reused_source.osa_id is not None and src_uuid == reused_source.osa_id)
            ):
                sources_reused += 1
                source_map[src_id_str] = reused_source
                continue
            existing_src = existing_sources.get(src_uuid)
            if src_id_str in skipped_only_source_ids or (
                existing_src is not None and writers[existing_src.id] != src_id_str
            ):
                if existing_src is not None:
                    sources_reused += 1
                    source_map[src_id_str] = existing_src
                continue

            is_unreferenced = (
                src_id_str not in active_source_ids and src_id_str not in skipped_source_ids
            )
            before = None
            prepared_new_media: tuple[PreparedMedia, str, str | None] | None = None
            if existing_src is not None:
                source = existing_src
                before = read_content(source)
                sources_reused += 1
            else:
                media_doc = src_doc.get("media")
                has_media = isinstance(media_doc, Mapping)
                candidate_hashes: list[str] = []
                candidate_urls: list[str] = []
                if has_media:
                    candidate_hashes.append(str(media_doc["sha256"]).lower())
                    declared_orig = media_doc.get("original_sha256")
                    if isinstance(declared_orig, str) and declared_orig:
                        candidate_hashes.append(declared_orig.lower())
                else:
                    candidate_urls = [
                        url
                        for link in src_doc.get("links", [])
                        if isinstance(link, Mapping)
                        and (url := str(link.get("url", "")).strip())
                        and safe_link_href(url) is not None
                    ]
                fallback_src = match_owner_source(
                    db,
                    owner_id=current_user.id,
                    sha256s=candidate_hashes,
                    urls=candidate_urls,
                    has_media=has_media,
                    load_relations=SOURCE_RELATIONS,
                )
                if fallback_src is None and has_media:
                    assert isinstance(media_doc, Mapping)
                    prepared_new_media = _prepare_package_source_media(
                        media_doc,
                        package_files=package_files,
                        warnings=warnings,
                        context_label=f"Source {src_id_str}",
                    )
                    if prepared_new_media is not None:
                        cleaned_sha = content_sha256(prepared_new_media[0].cleaned)
                        if cleaned_sha not in candidate_hashes:
                            fallback_src = match_owner_source(
                                db,
                                owner_id=current_user.id,
                                sha256s=[cleaned_sha],
                                has_media=True,
                                load_relations=SOURCE_RELATIONS,
                            )
                if fallback_src is not None:
                    sources_reused += 1
                    source_map[src_id_str] = fallback_src
                    if is_unreferenced:
                        unreferenced_source_ids.add(fallback_src.id)
                        created_source_ids.append(fallback_src.id)
                        if fallback_src.version_no == 0:
                            fallback_src.version_no = 1
                    continue
                source = Source(
                    osa_id=src_uuid,
                    owner_id=current_user.id,
                )
                db.add(source)
                sources_created += 1

            source.title = _trimmed(src_doc.get("title"), SOURCE_TITLE_MAX_LENGTH) or ""
            source.capture_device = src_doc.get("capture_device")
            if src_doc.get("graphic", False) and not source.is_graphic:
                if before is None:
                    source.is_graphic = True
                else:
                    set_graphic(db, source, True)
            if src_id_str in capture_positions:
                source.capture_position = capture_positions[src_id_str]
                source.captured_at = captured_ats[src_id_str]
            source.osa_extensions = build_osa_extensions(
                extract_extensions(src_doc),
                _build_source_passive(src_doc),
            )
            source.tags = _get_or_create_tags(db, src_doc.get("tags", []), cache=tag_cache)

            with db.no_autoflush:
                source.links.clear()
            db.flush()
            source.links = _build_source_links(src_doc.get("links", []))

            media_doc = src_doc.get("media")
            if isinstance(media_doc, Mapping):
                if _media_matches_digest(source.media, media_doc):
                    assert source.media is not None
                    if "filename" in media_doc:
                        source.media.original_filename = safe_original_filename(
                            media_doc.get("filename")
                        )
                elif prepared_new_media is not None:
                    prepared, kind, original_sha256 = prepared_new_media
                    result = upload_prepared_source(prepared)
                    _track_uploaded_keys(uploaded_keys, result)
                    source.media = Media(
                        storage_url=result.url,
                        kind=kind,
                        sha256=result.sha256,
                        original_sha256=original_sha256,
                        mime=result.mime or str(media_doc["mime"]).lower(),
                        original_filename=safe_original_filename(media_doc.get("filename")),
                    )
                elif (
                    existing_src is not None
                    and (
                        stored := _store_package_media(
                            media_doc,
                            package_files=package_files,
                            role="source",
                            user_id=current_user.id,
                            uploaded_keys=uploaded_keys,
                            warnings=warnings,
                            context_label=f"Source {src_id_str}",
                        )
                    )
                    is not None
                ):
                    result, kind, original_sha256 = stored
                    if source.media is not None:
                        dropped_objects.extend(media_objects([source.media]))
                    with db.no_autoflush:
                        source.media = None
                    db.flush()
                    source.media = Media(
                        storage_url=result.url,
                        kind=kind,
                        sha256=result.sha256,
                        original_sha256=original_sha256,
                        mime=result.mime or str(media_doc["mime"]).lower(),
                        original_filename=safe_original_filename(media_doc.get("filename")),
                    )
                else:
                    warnings.append(
                        f"Source {src_id_str} references media "
                        f"{str(media_doc['sha256'])[:12]} not included in the import."
                    )

            db.flush()
            if before is not None:
                keep_cited_version(
                    db,
                    source,
                    before,
                    actor_id=current_user.id,
                    moving_event_ids=snapshots.keys(),
                )
            else:
                newly_created_sources[source.id] = source
            source_map[src_id_str] = source
            if is_unreferenced:
                unreferenced_source_ids.add(source.id)
                created_source_ids.append(source.id)
                if source.version_no == 0:
                    source.version_no = 1

        # 2. Events
        now = datetime.now(UTC)
        for ev_doc, existing, skip in event_plans:
            ev_id_str = ev_doc["id"]
            if skip and existing is not None:
                event_counts.skipped += 1
                if (
                    existing.deleted_at is None
                    and existing.hidden_at is None
                    and existing.status != STATUS_CLOSED
                ):
                    event_map[ev_id_str] = existing
                continue

            event_uuid = uuid.UUID(ev_id_str)
            incoming_updated_at = _parse_instant(ev_doc["updated_at"])
            loc = ev_doc["location"]
            coords_wkb = from_shape(Point(float(loc["lng"]), float(loc["lat"])), srid=4326)
            topics = list(ev_doc.get("topics", []))
            tags = _get_or_create_tags(db, ev_doc.get("tags", []), cache=tag_cache)
            conflicts = _resolve_conflicts_for_topics(
                topics, by_qid=conflicts_by_qid, extra_conflict=extra_conflict
            )

            proof_doc = ev_doc.get("proof") or {}
            proof_html = osa_markdown_to_html(proof_doc.get("text"), allow_images=False)
            new_proof_media_rows: list[Media] = []
            proof_img_srcs: list[str] = []
            proof_media_passive: dict[str, dict[str, Any]] = {}

            existing_media_list = list(existing.media) if existing is not None else []
            proof_media_docs = list(proof_doc.get("media", []))
            if len(proof_media_docs) > settings.max_proof_images_per_event:
                warnings.append(
                    f"Event {ev_id_str} carries {len(proof_media_docs)} proof images; "
                    f"kept the first {settings.max_proof_images_per_event}."
                )
                proof_media_docs = proof_media_docs[: settings.max_proof_images_per_event]

            for m_doc in proof_media_docs:
                m_passive = _passive_media_fields(m_doc)
                declared_sha = str(m_doc["sha256"]).lower()
                stored = _store_package_media(
                    m_doc,
                    package_files=package_files,
                    role="proof",
                    user_id=current_user.id,
                    uploaded_keys=uploaded_keys,
                    warnings=warnings,
                    context_label=f"Event {ev_id_str}",
                )
                if stored is not None:
                    result, _kind, original_sha256 = stored
                    proof_img_srcs.append(result.url)
                    if m_passive:
                        proof_media_passive[result.sha256.lower()] = m_passive
                    new_proof_media_rows.append(
                        Media(
                            storage_url=result.url,
                            kind="image",
                            sha256=result.sha256,
                            original_sha256=original_sha256,
                            mime=result.mime or str(m_doc["mime"]).lower(),
                            original_filename=safe_original_filename(m_doc.get("filename")),
                        )
                    )
                else:
                    matched_existing = next(
                        (m for m in existing_media_list if _media_matches_digest(m, m_doc)),
                        None,
                    )
                    if matched_existing is not None:
                        if m_passive:
                            proof_media_passive[matched_existing.sha256.lower()] = m_passive
                        proof_img_srcs.append(matched_existing.storage_url)
                    else:
                        if m_passive:
                            proof_media_passive[declared_sha] = m_passive
                        warnings.append(
                            f"Event {ev_id_str} references proof image "
                            f"{declared_sha[:12]} not included in the import."
                        )

            if proof_img_srcs:
                img_tags = "".join(
                    f'<img src="{html_escape(src, quote=True)}">' for src in proof_img_srcs
                )
                proof_html = f"{proof_html}{img_tags}"

            times_doc = list(ev_doc.get("time", []))
            first_occurred = next(
                (t for t in times_doc if t.get("role", "occurred") == "occurred"),
                None,
            )
            occurred_date, occurred_time = (
                extract_occurred_date_time(str(first_occurred["value"]))
                if first_occurred is not None
                else (None, None)
            )

            cited_refs = list(ev_doc.get("sources", []))
            cited_floor = [
                (
                    ref.get("role"),
                    ref["id"] in source_map and source_map[ref["id"]].media is not None,
                )
                for ref in cited_refs
            ]
            effective_conflicts = (
                conflicts if (conflicts or existing is None) else list(existing.conflicts)
            )
            missing_publish = publish_floor_missing(
                conflicts=effective_conflicts,
                sources=cited_floor,
                proof_html=proof_html,
            )

            newly_published = False
            if existing is not None:
                if existing.status == STATUS_GEOLOCATED:
                    versions.file_version(
                        db,
                        geo=existing,
                        edited_by=current_user,
                        note="OSA import",
                        snapshot=snapshots[existing.id],
                        enforce_ceiling=True,
                    )
                elif existing.status == STATUS_DRAFT:
                    if not missing_publish:
                        versions.file_version(
                            db,
                            geo=existing,
                            edited_by=current_user,
                            note="OSA import",
                            snapshot=snapshots[existing.id],
                            enforce_ceiling=True,
                        )
                        existing.status = STATUS_GEOLOCATED
                        existing.geolocated_at = existing.geolocated_at or now
                        newly_published = True
                    else:
                        warnings.append(
                            f"Event {ev_id_str} imported as {existing.status} "
                            f"(missing {', '.join(missing_publish)})."
                        )
                geo = existing
                event_counts.updated += 1
            else:
                event_origin = origin or _osa_event_origin(document, ev_doc)
                if not force_draft and not missing_publish:
                    geo = Event(
                        owner_id=current_user.id,
                        status=STATUS_GEOLOCATED,
                        origin=event_origin,
                        version_no=1,
                        geolocated_at=now,
                    )
                    newly_published = True
                else:
                    geo = Event(
                        owner_id=current_user.id,
                        status=STATUS_DRAFT,
                        origin=event_origin,
                        version_no=0,
                        drafted_at=now,
                    )
                    if missing_publish:
                        warnings.append(
                            f"Event {ev_id_str} imported as {STATUS_DRAFT} "
                            f"(missing {', '.join(missing_publish)})."
                        )
                db.add(geo)
                event_counts.created += 1

            with db.no_autoflush:
                geo.osa_id = event_uuid
                geo.title = _trimmed(ev_doc["title"], 255) or "Untitled event"
                geo.coords = coords_wkb
                geo.occurred_date = occurred_date
                geo.occurred_time = occurred_time
                geo.proof = proof_html
                geo.osa_extensions = build_osa_extensions(
                    extract_extensions(ev_doc),
                    _build_event_passive(ev_doc, proof_media_passive=proof_media_passive),
                )
                geo.tags = tags
                if conflicts or existing is None:
                    geo.conflicts = conflicts
                geo.updated_at = incoming_updated_at

            db.flush()
            if newly_published:
                credit_geolocator(db, geo, current_user)

            with db.no_autoflush:
                for media_row in new_proof_media_rows:
                    geo.media.append(media_row)
            db.flush()
            if existing is not None:
                dropped_objects.extend(prune_unreferenced_proof_media(db, geo))
                db.flush()

            # Sync EventSource links
            cited: dict[uuid.UUID, tuple[SourceRole | None, list[dict[str, float]] | None]] = {}
            for ref in cited_refs:
                if ref["id"] not in source_map:
                    continue
                raw_clips = ref.get("clips")
                clips: list[dict[str, float]] | None = None
                if isinstance(raw_clips, list) and raw_clips:
                    if len(raw_clips) > MAX_CLIPS_PER_SOURCE:
                        warnings.append(
                            f"Event {ev_id_str} cited source {ref['id']} has more than "
                            f"{MAX_CLIPS_PER_SOURCE} clips; extra clips were dropped."
                        )
                    clips = [
                        {
                            "start_s": round(float(c["start_s"]), 3),
                            "end_s": round(float(c["end_s"]), 3),
                        }
                        for c in raw_clips[:MAX_CLIPS_PER_SOURCE]
                        if isinstance(c, Mapping)
                    ] or None
                cited.setdefault(source_map[ref["id"]].id, (ref.get("role"), clips))
            citations = keep_withheld(
                geo.event_sources,
                [(sid, role, clips) for sid, (role, clips) in cited.items()],
                viewer=current_user,
                posted_id=lambda item: item[0],
                keep=lambda es: (es.source_id, es.role, es.clips),
            )
            with db.no_autoflush:
                for es in list(geo.event_sources):
                    geo.event_sources.remove(es)
            db.flush()

            for position, (source_id, role, clips) in enumerate(citations):
                db.add(
                    EventSource(
                        event_id=geo.id,
                        source_id=source_id,
                        role=role,
                        clips=clips,
                        position=position,
                    )
                )
                if geo.status == STATUS_GEOLOCATED:
                    geolocated_cited_source_ids.add(source_id)
                elif geo.status == STATUS_DRAFT:
                    draft_cited_source_ids.add(source_id)

            geo.updated_at = incoming_updated_at
            db.flush()
            event_map[ev_id_str] = geo
            if geo.status == STATUS_GEOLOCATED:
                created_event_ids.append(geo.id)
            else:
                draft_event_ids.append(geo.id)

        # 3. Cases
        for case_doc, existing_case, skip_case in case_plans:
            if skip_case:
                case_counts.skipped += 1
                continue

            case_uuid = uuid.UUID(case_doc["id"])
            incoming_updated_at = _parse_instant(case_doc["updated_at"])
            desc_html = osa_markdown_to_html(case_doc.get("description"), allow_images=False)
            desc_text = html_text(desc_html)

            if existing_case is not None:
                case = existing_case
                case_counts.updated += 1
            else:
                case = Case(owner_id=current_user.id, osa_id=case_uuid, description_text="")
                if case_doc.get("created_at"):
                    case.created_at = _parse_instant(str(case_doc["created_at"]))
                db.add(case)
                case_counts.created += 1

            with db.no_autoflush:
                case.osa_id = case_uuid
                case.title = _trimmed(case_doc["title"], 255) or "Untitled case"
                case.description = desc_html
                case.description_text = desc_text
                case.osa_extensions = build_osa_extensions(
                    extract_extensions(case_doc),
                    _build_case_passive(case_doc),
                )
                case.updated_at = incoming_updated_at

            db.flush()

            # Sync CaseEvent memberships
            desired_event_ids: list[uuid.UUID] = []
            seen_case_events: set[uuid.UUID] = set()
            for ref in case_doc.get("events", []):
                ev = event_map.get(ref["id"])
                if ev is None or ev.id in seen_case_events:
                    continue
                seen_case_events.add(ev.id)
                desired_event_ids.append(ev.id)
            with db.no_autoflush:
                existing_case_event_ids = {item.event_id for item in case.items}
                for item in list(case.items):
                    if item.event_id not in seen_case_events:
                        case.items.remove(item)
                for event_id in desired_event_ids:
                    if event_id not in existing_case_event_ids:
                        db.add(CaseEvent(case_id=case.id, event_id=event_id))
            db.flush()

            # Sync CaseSource memberships preserving per-ref osa_extensions
            ordered_case_source_ids: list[uuid.UUID] = []
            exts_by_source_id: dict[uuid.UUID, dict[str, Any]] = {}
            for ref in case_doc.get("sources", []):
                src = source_map.get(ref["id"])
                if src is None or src.id in exts_by_source_id:
                    continue
                ordered_case_source_ids.append(src.id)
                exts_by_source_id[src.id] = extract_extensions(ref)
            sync_case_sources(
                db,
                case=case,
                source_ids=ordered_case_source_ids,
                viewer=current_user,
                extensions_by_source_id=exts_by_source_id,
            )
            case_cited_source_ids.update(ordered_case_source_ids)

            case.updated_at = incoming_updated_at
            db.flush()
            created_case_ids.append(case.id)

        # New sources attached only to draft events start at v0; existing owned v0 sources cited
        # by a geolocated event in this import advance to v1.
        for src_id, src in newly_created_sources.items():
            if (
                src_id in draft_cited_source_ids
                and src_id not in geolocated_cited_source_ids
                and src_id not in case_cited_source_ids
                and src_id not in unreferenced_source_ids
            ):
                src.version_no = 0
        for src in source_map.values():
            if (
                src.id in geolocated_cited_source_ids
                and src.owner_id == current_user.id
                and src.head_id is None
                and src.version_no == 0
            ):
                src.version_no = 1

        db.commit()
    except IntegrityError as exc:
        db.rollback()
        sweep_keys(uploaded_keys, context="osa import rollback")
        constraint = integrity_error_constraint(
            exc, ("uq_events_owner_osa_id", "uq_cases_owner_osa_id")
        )
        if constraint is not None:
            raise OsaImportConflictError(
                "Concurrent OSA import conflicted on an existing record; retry the import."
            ) from exc
        raise
    except Exception:
        db.rollback()
        sweep_keys(uploaded_keys, context="osa import rollback")
        raise

    if dropped_objects:
        sweep_unreferenced(db, dropped_objects, context="osa import")

    if event_counts.created or event_counts.updated:
        invalidate_points()

    return OsaImportResult(
        events=event_counts,
        cases=case_counts,
        sources=OsaSourceImportCounts(created=sources_created, reused=sources_reused),
        warnings=warnings,
        created_event_ids=created_event_ids,
        draft_event_ids=draft_event_ids,
        created_case_ids=created_case_ids,
        created_source_ids=created_source_ids,
    )
