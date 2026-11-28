"""OSA 0.3.0 document and ``.osa.zip`` import into Vidit."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from html import escape as html_escape
from typing import Any

from geoalchemy2.shape import from_shape
from pydantic import TypeAdapter, ValidationError
from shapely.geometry import Point
from sqlalchemy import exists, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.cache import points_cache
from app.config import settings
from app.models.case import (
    CASE_LICENSE_MAX_LENGTH,
    Case,
    CaseEvent,
    CaseSource,
)
from app.models.conflict import Conflict
from app.models.event import (
    EVENT_LICENSE_MAX_LENGTH,
    STATUS_DETECTED,
    STATUS_GEOLOCATED,
    Event,
    EventProofPoint,
    EventTime,
)
from app.models.media import MEDIA_LICENSE_MAX_LENGTH, Media
from app.models.source import (
    EVIDENCE_ROLES,
    SOURCE_LICENSE_MAX_LENGTH,
    SOURCE_PUBLISHER_NAME_MAX_LENGTH,
    SOURCE_PUBLISHER_PLATFORM_MAX_LENGTH,
    SOURCE_TITLE_MAX_LENGTH,
    EventSource,
    PostedAtPrecision,
    Source,
    SourceLink,
)
from app.models.tag import NAME_MAX_LENGTH as TAG_NAME_MAX_LENGTH
from app.models.tag import Tag
from app.models.user import User
from app.routers.events._common import DETAIL_LOADS
from app.schemas.media import MEDIA_CREDIT_MAX_LENGTH
from app.schemas.osa import (
    LocationFootprint,
    OsaImportCounts,
    OsaImportResult,
    OsaSourceImportCounts,
    as_utc,
    extract_occurred_date_time,
)
from app.services import versions
from app.services.events.coordinates import footprint_shape
from app.services.events.errors import InvalidFootprintError
from app.services.events.rules import _credit_geolocator
from app.services.events.sources import delete_orphan_sources
from app.services.evidence_processing import EvidenceProcessingError
from app.services.sanitize import extract_image_srcs, html_text, safe_link_href
from app.services.storage import (
    ALLOWED_IMAGE_TYPES,
    ALLOWED_VIDEO_TYPES,
    UploadResult,
    get_storage,
    safe_original_filename,
    safe_storage_extension,
    sweep_keys,
    upload_bytes_with_optional_strip,
    upload_source_bytes,
)

from .errors import InvalidOsaDocumentError, OsaConflictNotFoundError
from .markdown import osa_markdown_to_html
from .package import ParsedOsaInput

_FOOTPRINT_ADAPTER: TypeAdapter[LocationFootprint] = TypeAdapter(LocationFootprint)


def extract_extensions(obj: Mapping[str, Any]) -> dict[str, Any]:
    """Return every OSA extension field (``prefix:key``) carried by ``obj``."""
    return {key: value for key, value in obj.items() if ":" in key}


def _parse_instant(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def _parse_posted_at(value: str) -> tuple[datetime, PostedAtPrecision]:
    if len(value) == 10:
        parsed_day = date.fromisoformat(value)
        return datetime(parsed_day.year, parsed_day.month, parsed_day.day, tzinfo=UTC), "day"
    return _parse_instant(value), "instant"


def _trimmed(value: str | None, max_len: int | None = None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return cleaned[:max_len] if max_len is not None else cleaned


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


def _find_reusable_source(
    db: Session, *, source_uuid: uuid.UUID, owner_id: uuid.UUID
) -> Source | None:
    """Return an existing source owned exclusively by ``owner_id`` matching ``source_uuid``."""
    owned_via_event = exists().where(
        EventSource.source_id == Source.id,
        EventSource.event_id == Event.id,
        Event.owner_id == owner_id,
    )
    owned_via_case = exists().where(
        CaseSource.source_id == Source.id,
        CaseSource.case_id == Case.id,
        Case.owner_id == owner_id,
    )
    other_event = exists().where(
        EventSource.source_id == Source.id,
        EventSource.event_id == Event.id,
        Event.owner_id != owner_id,
    )
    other_case = exists().where(
        CaseSource.source_id == Source.id,
        CaseSource.case_id == Case.id,
        Case.owner_id != owner_id,
    )
    return (
        db.query(Source)
        .options(selectinload(Source.links), selectinload(Source.tags), selectinload(Source.media))
        .filter(
            or_(Source.osa_id == source_uuid, Source.id == source_uuid),
            Source.site_id.is_(None),
            or_(owned_via_event, owned_via_case),
            ~other_event,
            ~other_case,
        )
        .first()
    )


def _find_existing_event(
    db: Session, *, event_uuid: uuid.UUID, owner_id: uuid.UUID
) -> Event | None:
    return (
        db.query(Event)
        .options(*DETAIL_LOADS)
        .filter(
            Event.owner_id == owner_id,
            Event.deleted_at.is_(None),
            or_(Event.osa_id == event_uuid, Event.id == event_uuid),
        )
        .first()
    )


def _find_existing_case(db: Session, *, case_uuid: uuid.UUID, owner_id: uuid.UUID) -> Case | None:
    return (
        db.query(Case)
        .options(
            joinedload(Case.owner),
            selectinload(Case.items),
            selectinload(Case.tags),
            selectinload(Case.conflicts),
            selectinload(Case.case_sources)
            .joinedload(CaseSource.source)
            .options(selectinload(Source.media)),
        )
        .filter(
            Case.owner_id == owner_id,
            Case.deleted_at.is_(None),
            or_(Case.osa_id == case_uuid, Case.id == case_uuid),
        )
        .first()
    )


def _track_uploaded_keys(uploaded_keys: list[str], result: UploadResult) -> None:
    key = get_storage().key_from_url(result.url)
    if key is not None:
        uploaded_keys.append(key)
    uploaded_keys.extend(result.derivative_keys)


async def _store_package_media(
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
            key = f"proof/{user_id}/{uuid.uuid4()}{safe_storage_extension(mime)}"
            result = await upload_bytes_with_optional_strip(
                raw, mime, key, produce_derivatives=False, strip=True
            )
        else:
            result = await upload_source_bytes(raw, mime)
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


def _parse_footprint(raw: Any, event_index: int) -> Any:
    if raw is None:
        return None
    try:
        parsed = _FOOTPRINT_ADAPTER.validate_python(raw)
        return footprint_shape(parsed)
    except (ValidationError, InvalidFootprintError) as exc:
        raise InvalidOsaDocumentError(
            f"Invalid location footprint on event {event_index}: {exc}",
            errors=[
                {
                    "code": "invalid_footprint",
                    "path": ["events", str(event_index), "location", "footprint"],
                    "message": str(exc),
                }
            ],
        ) from exc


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


async def import_osa_payload(
    db: Session,
    *,
    parsed: ParsedOsaInput,
    current_user: User,
    conflict_id: uuid.UUID | None = None,
) -> OsaImportResult:
    """Import a validated OSA 0.3.0 document (and optional package media) for ``current_user``."""
    document = parsed.document
    package_files = parsed.files
    warnings: list[str] = []
    uploaded_keys: list[str] = []

    extra_conflict: Conflict | None = None
    if conflict_id is not None:
        extra_conflict = db.get(Conflict, conflict_id)
        if extra_conflict is None:
            raise OsaConflictNotFoundError(f"Conflict {conflict_id} not found")

    all_topics = {
        qid
        for record in [*document.get("events", []), *document.get("cases", [])]
        for qid in record.get("topics", [])
    }
    conflicts_by_qid = (
        {
            row.wikidata_id: row
            for row in db.query(Conflict).filter(Conflict.wikidata_id.in_(all_topics)).all()
            if row.wikidata_id is not None
        }
        if all_topics
        else {}
    )

    # Decide create vs update vs skip up front so a skipped record never mutates its sources.
    event_plans: list[tuple[int, dict[str, Any], Event | None, bool]] = []
    active_source_ids: set[str] = set()
    for index, ev_doc in enumerate(document.get("events", [])):
        event_uuid = uuid.UUID(ev_doc["id"])
        incoming_updated_at = _parse_instant(ev_doc["updated_at"])
        existing = _find_existing_event(db, event_uuid=event_uuid, owner_id=current_user.id)
        skip = False
        if existing is not None:
            existing_updated_at = as_utc(existing.updated_at or existing.created_at)
            if incoming_updated_at <= existing_updated_at:
                skip = True
        event_plans.append((index, ev_doc, existing, skip))
        if not skip:
            for ref in ev_doc.get("sources", []):
                active_source_ids.add(ref["id"])
            for time_doc in ev_doc.get("time", []):
                if "source" in time_doc:
                    active_source_ids.add(time_doc["source"])
            for pt_doc in ev_doc.get("proof", {}).get("points", []):
                if "source" in pt_doc:
                    active_source_ids.add(pt_doc["source"])

    case_plans: list[tuple[dict[str, Any], Case | None, bool]] = []
    for case_doc in document.get("cases", []):
        case_uuid = uuid.UUID(case_doc["id"])
        incoming_updated_at = _parse_instant(case_doc["updated_at"])
        existing_case = _find_existing_case(db, case_uuid=case_uuid, owner_id=current_user.id)
        skip_case = False
        if existing_case is not None:
            existing_updated_at = as_utc(existing_case.updated_at or existing_case.created_at)
            if incoming_updated_at <= existing_updated_at:
                skip_case = True
        case_plans.append((case_doc, existing_case, skip_case))
        if not skip_case:
            for ref in case_doc.get("sources", []):
                active_source_ids.add(ref["id"])

    event_counts = OsaImportCounts()
    case_counts = OsaImportCounts()
    sources_created = 0
    sources_reused = 0
    tag_cache: dict[str, Tag] = {}
    source_map: dict[str, Source] = {}
    event_map: dict[str, Event] = {}

    try:
        # 1. Sources
        for src_doc in document.get("sources", []):
            src_id_str = src_doc["id"]
            src_uuid = uuid.UUID(src_id_str)
            existing_src = _find_reusable_source(db, source_uuid=src_uuid, owner_id=current_user.id)
            if src_id_str not in active_source_ids:
                if existing_src is not None:
                    sources_reused += 1
                    source_map[src_id_str] = existing_src
                continue

            if existing_src is not None:
                source = existing_src
                sources_reused += 1
            else:
                source = Source(osa_id=src_uuid)
                db.add(source)
                sources_created += 1

            source.osa_id = src_uuid
            source.title = _trimmed(src_doc.get("title"), SOURCE_TITLE_MAX_LENGTH) or ""
            source.capture_device = src_doc.get("capture_device")
            source.is_graphic = source.is_graphic or bool(src_doc.get("graphic", False))
            publisher = src_doc.get("publisher")
            if isinstance(publisher, Mapping):
                source.publisher_name = _trimmed(
                    publisher.get("name"), SOURCE_PUBLISHER_NAME_MAX_LENGTH
                )
                source.publisher_platform = _trimmed(
                    publisher.get("platform"), SOURCE_PUBLISHER_PLATFORM_MAX_LENGTH
                )
                source.publisher_url = _trimmed(publisher.get("url"))
            else:
                source.publisher_name = None
                source.publisher_platform = None
                source.publisher_url = None
            source.license = _trimmed(src_doc.get("license"), SOURCE_LICENSE_MAX_LENGTH)
            origin = src_doc.get("origin")
            if isinstance(origin, Mapping):
                source.origin_tool = str(origin["tool"])
                source.origin_url = _trimmed(origin.get("url"))
            else:
                source.origin_tool = None
                source.origin_url = None
            source.osa_extensions = extract_extensions(src_doc)
            source.tags = _get_or_create_tags(db, src_doc.get("tags", []), cache=tag_cache)

            with db.no_autoflush:
                source.links.clear()
            db.flush()
            source.links = _build_source_links(src_doc.get("links", []))

            media_doc = src_doc.get("media")
            if isinstance(media_doc, Mapping):
                stored = await _store_package_media(
                    media_doc,
                    package_files=package_files,
                    role="source",
                    user_id=current_user.id,
                    uploaded_keys=uploaded_keys,
                    warnings=warnings,
                    context_label=f"Source {src_id_str}",
                )
                if stored is not None:
                    result, kind, original_sha256 = stored
                    with db.no_autoflush:
                        source.media = None
                    db.flush()
                    source.media = Media(
                        storage_url=result.url,
                        kind=kind,
                        sha256=result.sha256,
                        original_sha256=original_sha256,
                        mime=result.mime or str(media_doc["mime"]).lower(),
                        credit=_trimmed(media_doc.get("credit"), MEDIA_CREDIT_MAX_LENGTH),
                        license=_trimmed(media_doc.get("license"), MEDIA_LICENSE_MAX_LENGTH),
                        original_filename=safe_original_filename(media_doc.get("filename")),
                    )
                elif _media_matches_digest(source.media, media_doc):
                    assert source.media is not None
                    if "credit" in media_doc:
                        source.media.credit = _trimmed(
                            media_doc.get("credit"), MEDIA_CREDIT_MAX_LENGTH
                        )
                    if "license" in media_doc:
                        source.media.license = _trimmed(
                            media_doc.get("license"), MEDIA_LICENSE_MAX_LENGTH
                        )
                    if "filename" in media_doc:
                        source.media.original_filename = safe_original_filename(
                            media_doc.get("filename")
                        )
                else:
                    warnings.append(
                        f"Source {src_id_str} references media "
                        f"{str(media_doc['sha256'])[:12]} not included in the import."
                    )

            db.flush()
            source_map[src_id_str] = source

        # 2. Events
        now = datetime.now(UTC)
        for index, ev_doc, existing, skip in event_plans:
            ev_id_str = ev_doc["id"]
            if skip and existing is not None:
                event_counts.skipped += 1
                event_map[ev_id_str] = existing
                continue

            event_uuid = uuid.UUID(ev_id_str)
            incoming_updated_at = _parse_instant(ev_doc["updated_at"])
            loc = ev_doc["location"]
            coords_wkb = from_shape(Point(float(loc["lng"]), float(loc["lat"])), srid=4326)
            footprint_wkb = _parse_footprint(loc.get("footprint"), index)
            topics = list(ev_doc.get("topics", []))
            tags = _get_or_create_tags(db, ev_doc.get("tags", []), cache=tag_cache)
            conflicts = _resolve_conflicts_for_topics(
                topics, by_qid=conflicts_by_qid, extra_conflict=extra_conflict
            )

            proof_doc = ev_doc.get("proof") or {}
            proof_html = osa_markdown_to_html(proof_doc.get("text"), allow_images=False)
            new_proof_media_rows: list[Media] = []
            proof_img_srcs: list[str] = []

            existing_media_list = list(existing.media) if existing is not None else []
            proof_media_docs = list(proof_doc.get("media", []))
            if len(proof_media_docs) > settings.max_proof_images_per_event:
                warnings.append(
                    f"Event {ev_id_str} carries {len(proof_media_docs)} proof images; "
                    f"kept the first {settings.max_proof_images_per_event}."
                )
                proof_media_docs = proof_media_docs[: settings.max_proof_images_per_event]

            for m_doc in proof_media_docs:
                stored = await _store_package_media(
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
                    new_proof_media_rows.append(
                        Media(
                            storage_url=result.url,
                            kind="image",
                            sha256=result.sha256,
                            original_sha256=original_sha256,
                            mime=result.mime or str(m_doc["mime"]).lower(),
                            credit=_trimmed(m_doc.get("credit"), MEDIA_CREDIT_MAX_LENGTH),
                            license=_trimmed(m_doc.get("license"), MEDIA_LICENSE_MAX_LENGTH),
                            original_filename=safe_original_filename(m_doc.get("filename")),
                        )
                    )
                else:
                    matched_existing = next(
                        (m for m in existing_media_list if _media_matches_digest(m, m_doc)),
                        None,
                    )
                    if matched_existing is not None:
                        if "credit" in m_doc:
                            matched_existing.credit = _trimmed(
                                m_doc.get("credit"), MEDIA_CREDIT_MAX_LENGTH
                            )
                        if "license" in m_doc:
                            matched_existing.license = _trimmed(
                                m_doc.get("license"), MEDIA_LICENSE_MAX_LENGTH
                            )
                        proof_img_srcs.append(matched_existing.storage_url)
                    else:
                        warnings.append(
                            f"Event {ev_id_str} references proof image "
                            f"{str(m_doc['sha256'])[:12]} not included in the import."
                        )

            if proof_img_srcs:
                img_tags = "".join(
                    f'<img src="{html_escape(src, quote=True)}">' for src in proof_img_srcs
                )
                proof_html = f"{proof_html}{img_tags}"

            origin = ev_doc.get("origin")
            origin_tool = str(origin["tool"]) if isinstance(origin, Mapping) else None
            origin_url = _trimmed(origin.get("url")) if isinstance(origin, Mapping) else None

            withdrawn = ev_doc.get("withdrawn")
            withdrawn_at = (
                _parse_instant(str(withdrawn["at"])) if isinstance(withdrawn, Mapping) else None
            )
            withdrawn_reason = (
                (_trimmed(str(withdrawn["reason"])) or "Withdrawn")
                if isinstance(withdrawn, Mapping)
                else None
            )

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
            has_evidence_file = any(
                ref.get("role") in EVIDENCE_ROLES
                and ref["id"] in source_map
                and source_map[ref["id"]].media is not None
                for ref in cited_refs
            )
            has_proof_image = bool(extract_image_srcs(proof_html))

            if existing is not None:
                if existing.status == STATUS_GEOLOCATED:
                    versions.file_version(
                        db,
                        geo=existing,
                        edited_by=current_user,
                        note="OSA import",
                        enforce_ceiling=True,
                    )
                geo = existing
                event_counts.updated += 1
            else:
                missing_publish: list[str] = []
                if not conflicts:
                    missing_publish.append("conflict")
                if not has_evidence_file:
                    missing_publish.append("direct or indirect source file")
                if not has_proof_image:
                    missing_publish.append("proof image")

                if not missing_publish:
                    geo = Event(
                        owner_id=current_user.id,
                        status=STATUS_GEOLOCATED,
                        version_no=1,
                        geolocated_at=now,
                    )
                else:
                    geo = Event(
                        owner_id=current_user.id,
                        status=STATUS_DETECTED,
                        version_no=0,
                        detected_at=now,
                    )
                    warnings.append(
                        f"Event {ev_id_str} imported as detected "
                        f"(missing {', '.join(missing_publish)})."
                    )
                db.add(geo)
                event_counts.created += 1

            with db.no_autoflush:
                geo.osa_id = event_uuid
                geo.title = _trimmed(ev_doc["title"], 255) or "Untitled event"
                geo.coords = coords_wkb
                geo.location_confidence = loc.get("confidence")
                geo.location_radius_m = loc.get("radius_m")
                geo.location_footprint = footprint_wkb
                geo.occurred_date = occurred_date
                geo.occurred_time = occurred_time
                geo.proof = proof_html
                geo.topics = topics
                geo.license = _trimmed(ev_doc.get("license"), EVENT_LICENSE_MAX_LENGTH)
                geo.origin_tool = origin_tool
                geo.origin_url = origin_url
                geo.withdrawn_at = withdrawn_at
                geo.withdrawn_reason = withdrawn_reason
                geo.osa_extensions = extract_extensions(ev_doc)
                geo.tags = tags
                if conflicts or existing is None:
                    geo.conflicts = conflicts
                geo.updated_at = incoming_updated_at

            db.flush()
            if existing is None and geo.status == STATUS_GEOLOCATED:
                _credit_geolocator(db, geo, current_user)

            for media_row in new_proof_media_rows:
                media_row.event_id = geo.id
                db.add(media_row)

            # Sync EventSource links
            dropped_source_ids: list[uuid.UUID] = []
            with db.no_autoflush:
                desired_source_ids = {
                    source_map[ref["id"]].id for ref in cited_refs if ref["id"] in source_map
                }
                for es in list(geo.event_sources):
                    if es.source_id not in desired_source_ids:
                        dropped_source_ids.append(es.source_id)
                    geo.event_sources.remove(es)
            db.flush()
            delete_orphan_sources(db, dropped_source_ids)

            seen_event_sources: set[uuid.UUID] = set()
            for position, ref in enumerate(cited_refs):
                src = source_map.get(ref["id"])
                if src is None or src.id in seen_event_sources:
                    continue
                seen_event_sources.add(src.id)
                db.add(
                    EventSource(
                        event_id=geo.id,
                        source_id=src.id,
                        role=ref.get("role"),
                        position=position,
                    )
                )

            # Sync EventTime rows
            with db.no_autoflush:
                geo.times.clear()
            db.flush()
            for position, time_doc in enumerate(times_doc):
                src_ref = time_doc.get("source")
                src_obj = source_map.get(src_ref) if isinstance(src_ref, str) else None
                role = time_doc.get("role", "occurred")
                if role == "observed" and src_obj is None:
                    continue
                geo.times.append(
                    EventTime(
                        event_id=geo.id,
                        value=str(time_doc["value"]),
                        role=role,
                        source_id=src_obj.id if src_obj is not None else None,
                        confidence=time_doc.get("confidence"),
                        position=position,
                        osa_extensions=extract_extensions(time_doc),
                    )
                )

            # Sync EventProofPoint rows and source.capture_position
            with db.no_autoflush:
                geo.proof_points.clear()
            db.flush()
            camera_by_source_id: dict[uuid.UUID, Any] = {}
            for position, pt_doc in enumerate(proof_doc.get("points", [])):
                src_ref = pt_doc.get("source")
                src_obj = source_map.get(src_ref) if isinstance(src_ref, str) else None
                role = pt_doc["role"]
                if role == "camera" and src_obj is None:
                    continue
                pt_wkb = from_shape(Point(float(pt_doc["lng"]), float(pt_doc["lat"])), srid=4326)
                if role == "camera" and src_obj is not None:
                    camera_by_source_id.setdefault(src_obj.id, pt_wkb)
                geo.proof_points.append(
                    EventProofPoint(
                        event_id=geo.id,
                        coords=pt_wkb,
                        role=role,
                        label=_trimmed(pt_doc.get("label")),
                        source_id=src_obj.id if src_obj is not None else None,
                        confidence=pt_doc.get("confidence"),
                        position=position,
                        osa_extensions=extract_extensions(pt_doc),
                    )
                )
            for ref in cited_refs:
                src = source_map.get(ref["id"])
                if src is not None:
                    src.capture_position = camera_by_source_id.get(src.id)

            geo.updated_at = incoming_updated_at
            db.flush()
            event_map[ev_id_str] = geo

        # 3. Cases
        for case_doc, existing_case, skip_case in case_plans:
            if skip_case:
                case_counts.skipped += 1
                continue

            case_uuid = uuid.UUID(case_doc["id"])
            incoming_updated_at = _parse_instant(case_doc["updated_at"])
            desc_html = osa_markdown_to_html(case_doc.get("description"), allow_images=False)
            desc_text = html_text(desc_html)
            topics = list(case_doc.get("topics", []))
            tags = _get_or_create_tags(db, case_doc.get("tags", []), cache=tag_cache)
            conflicts = _resolve_conflicts_for_topics(
                topics, by_qid=conflicts_by_qid, extra_conflict=None
            )

            origin = case_doc.get("origin")
            origin_tool = str(origin["tool"]) if isinstance(origin, Mapping) else None
            origin_url = _trimmed(origin.get("url")) if isinstance(origin, Mapping) else None

            withdrawn = case_doc.get("withdrawn")
            withdrawn_at = (
                _parse_instant(str(withdrawn["at"])) if isinstance(withdrawn, Mapping) else None
            )
            withdrawn_reason = (
                (_trimmed(str(withdrawn["reason"])) or "Withdrawn")
                if isinstance(withdrawn, Mapping)
                else None
            )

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
                case.topics = topics
                case.license = _trimmed(case_doc.get("license"), CASE_LICENSE_MAX_LENGTH)
                case.origin_tool = origin_tool
                case.origin_url = origin_url
                case.withdrawn_at = withdrawn_at
                case.withdrawn_reason = withdrawn_reason
                case.osa_extensions = extract_extensions(case_doc)
                case.tags = tags
                if conflicts or existing_case is None:
                    case.conflicts = conflicts
                case.updated_at = incoming_updated_at

            db.flush()

            # Sync CaseEvent memberships
            with db.no_autoflush:
                case.items.clear()
            db.flush()
            seen_case_events: set[uuid.UUID] = set()
            for ref in case_doc.get("events", []):
                ev = event_map.get(ref["id"])
                if ev is None or ev.id in seen_case_events:
                    continue
                seen_case_events.add(ev.id)
                db.add(CaseEvent(case_id=case.id, event_id=ev.id))

            # Sync CaseSource memberships preserving per-ref osa_extensions
            dropped_case_source_ids: list[uuid.UUID] = []
            with db.no_autoflush:
                desired_case_source_ids = {
                    source_map[ref["id"]].id
                    for ref in case_doc.get("sources", [])
                    if ref["id"] in source_map
                }
                for cs in list(case.case_sources):
                    if cs.source_id not in desired_case_source_ids:
                        dropped_case_source_ids.append(cs.source_id)
                    case.case_sources.remove(cs)
            db.flush()
            delete_orphan_sources(db, dropped_case_source_ids)

            seen_case_sources: set[uuid.UUID] = set()
            for position, ref in enumerate(case_doc.get("sources", [])):
                src = source_map.get(ref["id"])
                if src is None or src.id in seen_case_sources:
                    continue
                seen_case_sources.add(src.id)
                db.add(
                    CaseSource(
                        case_id=case.id,
                        source_id=src.id,
                        position=position,
                        osa_extensions=extract_extensions(ref),
                    )
                )

            case.updated_at = incoming_updated_at
            db.flush()

        db.commit()
    except Exception:
        db.rollback()
        sweep_keys(uploaded_keys, context="osa import rollback")
        raise

    if event_counts.created or event_counts.updated:
        points_cache.invalidate()

    return OsaImportResult(
        events=event_counts,
        cases=case_counts,
        sources=OsaSourceImportCounts(created=sources_created, reused=sources_reused),
        warnings=warnings,
    )
