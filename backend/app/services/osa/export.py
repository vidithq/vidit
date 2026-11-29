"""OSA 0.4.0 document and ``.osa.zip`` export for events, cases, sources, and filtered queries."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import logging
import mimetypes
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote

import osa
from botocore.exceptions import ClientError
from sqlalchemy import and_, or_
from sqlalchemy.orm import Query as SAQuery
from sqlalchemy.orm import Session, joinedload, selectinload

from app.config import settings
from app.models.case import Case, CaseEvent, CaseSource
from app.models.conflict import Conflict
from app.models.event import STATUS_GEOLOCATED, Event
from app.models.media import Media
from app.models.site import Site
from app.models.source import EventSource, Source
from app.models.tag import Tag
from app.models.user import User
from app.routers.events._common import DETAIL_LOADS, readable_events
from app.schemas.osa import (
    OSA_EXT_KEY_PATTERN,
    OSA_LICENSE_PATTERN,
    OSA_MIME_PATTERN,
    OSA_SHA256_PATTERN,
    OSA_TOOL_RE,
    OSA_TOPIC_RE,
    OSA_URL_PATTERN,
    as_utc,
    time_value_from_occurred,
)
from app.services import cases as cases_service
from app.services import search as search_service
from app.services import sites as sites_service
from app.services import versions
from app.services.event_filters import (
    EventFilters,
    bbox_predicate,
    collectable_events,
    credited_to,
    parse_bbox,
    validate_status_filter,
    visible_events,
)
from app.services.sanitize import extract_image_srcs, safe_link_href
from app.services.source_archive import provider_of as snapshot_provider
from app.services.storage import content_type_of_key, get_storage, read_stored_bytes

from .errors import EventNotExportableError, NoExportableEventsError, SourceNotExportableError
from .markdown import html_to_osa_markdown
from .package import build_osa_zip

logger = logging.getLogger(__name__)

OsaExportFormat = Literal["json", "zip"]

OSA_DOCUMENT_SCHEMA = f"{osa.SCHEMA_ROOT}document.schema.json"
PRODUCER_TOOL = "vidit"
MAX_EXPORT_EVENTS_JSON = 500
MAX_EXPORT_EVENTS_ZIP = 100


def _producer_version() -> str:
    try:
        version = importlib.metadata.version("vidit-backend")
        if version:
            return version
    except importlib.metadata.PackageNotFoundError:
        pass
    return "0.1.0"


PRODUCER_VERSION = _producer_version()


@dataclass(frozen=True)
class ExportPayload:
    """Serialized HTTP export payload ready for a FastAPI ``Response``."""

    content: bytes
    media_type: str
    filename: str


def format_instant(value: datetime) -> str:
    """Format a datetime as an OSA 0.4.0 UTC RFC 3339 instant ending in ``Z``."""
    return as_utc(value).astimezone(UTC).isoformat().replace("+00:00", "Z")


def _valid_osa_url(value: str | None) -> str | None:
    cleaned = (value or "").strip()
    if not cleaned:
        return None
    if not OSA_URL_PATTERN.fullmatch(cleaned) or safe_link_href(cleaned) is None:
        return None
    return cleaned


def _valid_osa_license(value: str | None) -> str | None:
    cleaned = (value or "").strip()
    return cleaned if cleaned and OSA_LICENSE_PATTERN.fullmatch(cleaned) else None


def _export_tags(tags: Sequence[Tag]) -> list[str]:
    return list(dict.fromkeys(t.name.strip() for t in tags if t.name.strip()))


def _export_topics(topics: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(t for t in topics if OSA_TOPIC_RE.fullmatch(t)))


def _public_frontend_base() -> str | None:
    base = (settings.frontend_url or "").strip().rstrip("/")
    return _valid_osa_url(base)


def _merge_extensions(
    extensions: Mapping[str, Any] | None, target: dict[str, Any]
) -> dict[str, Any]:
    if not isinstance(extensions, Mapping):
        return target
    for key, value in extensions.items():
        if isinstance(key, str) and OSA_EXT_KEY_PATTERN.match(key) and key not in target:
            target[key] = value
    return target


def _export_id(record_id: uuid.UUID, osa_id: uuid.UUID | None) -> str:
    return str(osa_id or record_id).lower()


def _author_entry(user: User, *, frontend_base: str | None) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": user.username}
    if frontend_base is not None:
        profile_url = _valid_osa_url(f"{frontend_base}/profile/{quote(user.username, safe='')}")
        if profile_url is not None:
            entry["url"] = profile_url
    return entry


def _media_mime(media: Media) -> str:
    for candidate in (
        media.mime,
        content_type_of_key(media.storage_url),
        mimetypes.guess_type(media.original_filename or media.storage_url)[0],
    ):
        if candidate and OSA_MIME_PATTERN.fullmatch(candidate):
            return candidate
    return "image/jpeg" if media.kind == "image" else "video/mp4"


def _serialize_media(
    media: Media,
    *,
    media_index: dict[str, tuple[Media, str]],
) -> dict[str, Any] | None:
    sha256 = (media.sha256 or "").strip().lower()
    if not OSA_SHA256_PATTERN.fullmatch(sha256):
        return None
    mime = _media_mime(media)
    entry: dict[str, Any] = {"sha256": sha256, "mime": mime}
    if media.original_sha256:
        orig = media.original_sha256.strip().lower()
        if OSA_SHA256_PATTERN.fullmatch(orig):
            entry["original_sha256"] = orig
    if media.original_filename and media.original_filename.strip():
        entry["filename"] = media.original_filename.strip()
    media_url = _valid_osa_url(media.storage_url)
    if media_url is not None:
        entry["url"] = media_url
    if media.credit and media.credit.strip():
        entry["credit"] = media.credit.strip()
    if lic := _valid_osa_license(media.license):
        entry["license"] = lic
    media_index.setdefault(sha256, (media, mime))
    return entry


def _serialize_origin(tool: str | None, url: str | None) -> dict[str, Any] | None:
    if not tool or not OSA_TOOL_RE.fullmatch(tool):
        return None
    entry: dict[str, Any] = {"tool": tool}
    valid_url = _valid_osa_url(url)
    if valid_url is not None:
        entry["url"] = valid_url
    return entry


def _serialize_withdrawn(at: datetime | None, reason: str | None) -> dict[str, Any] | None:
    if at is None or not reason or not reason.strip():
        return None
    return {"at": format_instant(at), "reason": reason.strip()}


def _serialize_source(
    source: Source,
    *,
    media_index: dict[str, tuple[Media, str]],
) -> dict[str, Any] | None:
    links: list[dict[str, Any]] = []
    for link in source.links:
        link_url = _valid_osa_url(link.url)
        if link_url is None:
            continue
        link_entry: dict[str, Any] = {"url": link_url}
        if link.posted_at is not None:
            if link.posted_at_precision == "day":
                link_entry["posted_at"] = as_utc(link.posted_at).astimezone(UTC).date().isoformat()
            else:
                link_entry["posted_at"] = format_instant(link.posted_at)
        snapshot_url = _valid_osa_url(link.snapshot_url)
        if snapshot_url is not None:
            provider = link.archive_provider or snapshot_provider(snapshot_url) or "other"
            archive_entry: dict[str, Any] = {"url": snapshot_url, "provider": provider}
            if link.archived_at is not None:
                archive_entry["archived_at"] = format_instant(link.archived_at)
            link_entry["archive"] = archive_entry
        links.append(link_entry)

    media_obj = (
        _serialize_media(source.media, media_index=media_index)
        if source.media is not None
        else None
    )
    if not links and media_obj is None:
        return None

    entry: dict[str, Any] = {"id": _export_id(source.id, source.osa_id)}
    if links:
        entry["links"] = links
    if media_obj is not None:
        entry["media"] = media_obj
    entry["graphic"] = bool(source.is_graphic)
    if source.capture_device is not None:
        entry["capture_device"] = source.capture_device
    if source.publisher_name and source.publisher_name.strip():
        publisher: dict[str, Any] = {"name": source.publisher_name.strip()}
        if source.publisher_platform and source.publisher_platform.strip():
            publisher["platform"] = source.publisher_platform.strip()
        pub_url = _valid_osa_url(source.publisher_url)
        if pub_url is not None:
            publisher["url"] = pub_url
        entry["publisher"] = publisher
    if source.title and source.title.strip():
        entry["title"] = source.title.strip()[:255]
    if tag_names := _export_tags(source.tags):
        entry["tags"] = tag_names
    if lic := _valid_osa_license(source.license):
        entry["license"] = lic
    origin = _serialize_origin(source.origin_tool, source.origin_url)
    if origin is not None:
        entry["origin"] = origin
    return _merge_extensions(source.osa_extensions, entry)


def _event_authors(event: Event, *, frontend_base: str | None) -> list[dict[str, Any]]:
    authors: list[dict[str, Any]] = []
    seen_ids: set[uuid.UUID] = set()
    if event.owner is not None:
        seen_ids.add(event.owner.id)
        authors.append(_author_entry(event.owner, frontend_base=frontend_base))
    for geolocator in event.geolocators:
        user = geolocator.user
        if user is None or user.deleted_at is not None or user.id in seen_ids:
            continue
        seen_ids.add(user.id)
        authors.append(_author_entry(user, frontend_base=frontend_base))
    return authors


def _event_proof_media(
    event: Event, *, media_index: dict[str, tuple[Media, str]]
) -> list[dict[str, Any]]:
    displayed = extract_image_srcs(event.proof or "")
    by_url = {m.storage_url: m for m in event.media}
    if displayed:
        ordered = [by_url[src] for src in displayed if src in by_url]
    else:
        ordered = sorted(event.media, key=lambda m: (m.created_at, m.id))
    entries: list[dict[str, Any]] = []
    for media in ordered:
        serialized = _serialize_media(media, media_index=media_index)
        if serialized is not None:
            entries.append(serialized)
    return entries


def _serialize_event(
    event: Event,
    *,
    frontend_base: str | None,
    media_index: dict[str, tuple[Media, str]],
    sources_by_export_id: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    coords = versions.point_shape(event.coords)
    if coords is None:
        return None

    cited_sources: list[dict[str, Any]] = []
    source_id_to_export: dict[uuid.UUID, str] = {}
    seen_cited: set[str] = set()
    local_sources: dict[str, dict[str, Any]] = {}

    for es in event.event_sources:
        src = es.source
        src_doc = _serialize_source(src, media_index=media_index)
        if src_doc is None:
            continue
        src_export_id = src_doc["id"]
        source_id_to_export[src.id] = src_export_id
        local_sources.setdefault(src_export_id, src_doc)
        if src_export_id in seen_cited:
            continue
        seen_cited.add(src_export_id)
        ref: dict[str, Any] = {"id": src_export_id}
        if es.role is not None:
            ref["role"] = es.role
        cited_sources.append(ref)

    if not cited_sources:
        return None

    authors = _event_authors(event, frontend_base=frontend_base)
    if not authors:
        return None

    for src_export_id, src_doc in local_sources.items():
        sources_by_export_id.setdefault(src_export_id, src_doc)

    location: dict[str, Any] = {"lat": coords["lat"], "lng": coords["lng"]}
    if event.location_confidence is not None:
        location["confidence"] = event.location_confidence
    if event.location_radius_m is not None and event.location_radius_m > 0:
        location["radius_m"] = event.location_radius_m
    footprint = versions.footprint_geojson(event.location_footprint)
    if footprint is not None:
        location["footprint"] = footprint

    times: list[dict[str, Any]] = []
    if event.times:
        for et in sorted(event.times, key=lambda item: item.position):
            if not osa.is_time_value(et.value):
                continue
            time_entry: dict[str, Any] = {"value": et.value, "role": et.role}
            if et.source_id is not None:
                mapped = source_id_to_export.get(et.source_id)
                if mapped is None:
                    if et.role == "observed":
                        continue
                else:
                    time_entry["source"] = mapped
            elif et.role == "observed":
                continue
            if et.confidence is not None:
                time_entry["confidence"] = et.confidence
            times.append(_merge_extensions(et.osa_extensions, time_entry))
    elif event.occurred_date is not None:
        synthesized = time_value_from_occurred(event.occurred_date, event.occurred_time)
        if synthesized is not None:
            times.append({"value": synthesized, "role": "occurred"})

    proof: dict[str, Any] = {}
    proof_text = html_to_osa_markdown(event.proof)
    if proof_text:
        proof["text"] = proof_text
    proof_media = _event_proof_media(event, media_index=media_index)
    if proof_media:
        proof["media"] = proof_media
    proof_points: list[dict[str, Any]] = []
    for pt in sorted(event.proof_points, key=lambda item: item.position):
        pt_coords = versions.point_shape(pt.coords)
        if pt_coords is None:
            continue
        point_entry: dict[str, Any] = {
            "lat": pt_coords["lat"],
            "lng": pt_coords["lng"],
            "role": pt.role,
        }
        if pt.label and pt.label.strip():
            point_entry["label"] = pt.label.strip()
        if pt.source_id is not None:
            mapped = source_id_to_export.get(pt.source_id)
            if mapped is None:
                if pt.role == "camera":
                    continue
            else:
                point_entry["source"] = mapped
        elif pt.role == "camera":
            continue
        if pt.confidence is not None:
            point_entry["confidence"] = pt.confidence
        proof_points.append(_merge_extensions(pt.osa_extensions, point_entry))
    if proof_points:
        proof["points"] = proof_points

    entry: dict[str, Any] = {
        "id": _export_id(event.id, event.osa_id),
        "title": event.title.strip()[:255],
        "location": location,
        "sources": cited_sources,
        "authors": authors,
        "updated_at": format_instant(event.updated_at or event.created_at),
    }
    if times:
        entry["time"] = times
    withdrawn = _serialize_withdrawn(event.withdrawn_at, event.withdrawn_reason)
    if withdrawn is not None:
        entry["withdrawn"] = withdrawn
    if proof:
        entry["proof"] = proof
    if topics := _export_topics(event.topics):
        entry["topics"] = topics
    if tags := _export_tags(event.tags):
        entry["tags"] = tags
    if lic := _valid_osa_license(event.license):
        entry["license"] = lic
    origin = _serialize_origin(event.origin_tool, event.origin_url)
    if origin is not None:
        entry["origin"] = origin
    return _merge_extensions(event.osa_extensions, entry)


def build_osa_document(
    *,
    events: Sequence[Event] = (),
    cases: Sequence[tuple[Case, Sequence[Event]]] = (),
    sources: Sequence[Source] = (),
    created_at: datetime | None = None,
) -> tuple[dict[str, Any], dict[str, tuple[Media, str]]]:
    """Assemble and validate an OSA 0.4.0 document from loaded ORM records."""
    frontend_base = _public_frontend_base()
    media_index: dict[str, tuple[Media, str]] = {}
    sources_by_id: dict[str, dict[str, Any]] = {}
    events_by_id: dict[str, dict[str, Any]] = {}
    exported_cases: list[dict[str, Any]] = []

    def _add_event(event: Event) -> str | None:
        event_export_id = _export_id(event.id, event.osa_id)
        if event_export_id in events_by_id:
            return event_export_id
        serialized = _serialize_event(
            event,
            frontend_base=frontend_base,
            media_index=media_index,
            sources_by_export_id=sources_by_id,
        )
        if serialized is None:
            return None
        events_by_id[serialized["id"]] = serialized
        return serialized["id"]

    for event in events:
        _add_event(event)

    for source in sources:
        src_doc = _serialize_source(source, media_index=media_index)
        if src_doc is not None:
            sources_by_id.setdefault(src_doc["id"], src_doc)

    for case, case_events in cases:
        case_event_refs: list[dict[str, Any]] = []
        seen_case_events: set[str] = set()
        for event in case_events:
            exported_event_id = _add_event(event)
            if exported_event_id is not None and exported_event_id not in seen_case_events:
                seen_case_events.add(exported_event_id)
                case_event_refs.append({"id": exported_event_id})

        case_source_refs: list[dict[str, Any]] = []
        seen_case_sources: set[str] = set()
        for cs in sorted(case.case_sources, key=lambda item: (item.position, item.source_id)):
            src_doc = _serialize_source(cs.source, media_index=media_index)
            if src_doc is None:
                continue
            src_export_id = src_doc["id"]
            sources_by_id.setdefault(src_export_id, src_doc)
            if src_export_id in seen_case_sources:
                continue
            seen_case_sources.add(src_export_id)
            case_source_refs.append(_merge_extensions(cs.osa_extensions, {"id": src_export_id}))

        case_entry: dict[str, Any] = {
            "id": _export_id(case.id, case.osa_id),
            "title": case.title.strip()[:255],
            "updated_at": format_instant(case.updated_at or case.created_at),
        }
        description_md = html_to_osa_markdown(case.description)
        if description_md:
            case_entry["description"] = description_md
        if case_event_refs:
            case_entry["events"] = case_event_refs
        if case_source_refs:
            case_entry["sources"] = case_source_refs
        if case.owner is not None:
            case_entry["authors"] = [_author_entry(case.owner, frontend_base=frontend_base)]
        if case.created_at is not None:
            case_entry["created_at"] = format_instant(case.created_at)
        if topics := _export_topics(case.topics):
            case_entry["topics"] = topics
        if tags := _export_tags(case.tags):
            case_entry["tags"] = tags
        if lic := _valid_osa_license(case.license):
            case_entry["license"] = lic
        origin = _serialize_origin(case.origin_tool, case.origin_url)
        if origin is not None:
            case_entry["origin"] = origin
        withdrawn = _serialize_withdrawn(case.withdrawn_at, case.withdrawn_reason)
        if withdrawn is not None:
            case_entry["withdrawn"] = withdrawn
        exported_cases.append(_merge_extensions(case.osa_extensions, case_entry))

    document: dict[str, Any] = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": PRODUCER_TOOL, "version": PRODUCER_VERSION},
        "created_at": format_instant(created_at or datetime.now(UTC)),
        "events": list(events_by_id.values()),
        "sources": list(sources_by_id.values()),
    }
    if exported_cases:
        document["cases"] = exported_cases

    osa.validate(document)
    return document, media_index


def collect_media_bytes(
    media_index: Mapping[str, tuple[Media, str]],
) -> dict[str, tuple[bytes, str]]:
    """Load stored bytes for exported media objects whose digest matches their stored file."""
    storage = get_storage()
    loaded: dict[str, tuple[bytes, str]] = {}
    for sha256, (media, mime) in media_index.items():
        key = storage.key_from_url(media.storage_url)
        if key is None:
            continue
        try:
            data = read_stored_bytes(key)
        except (FileNotFoundError, OSError, ClientError) as exc:
            logger.warning("Skipping missing stored media %s during OSA zip export: %s", key, exc)
            continue
        if hashlib.sha256(data).hexdigest() != sha256:
            logger.warning("Skipping media %s during OSA zip export: sha256 mismatch", key)
            continue
        loaded[sha256] = (data, mime)
    return loaded


def _encode_export(
    document: Mapping[str, Any],
    media_index: Mapping[str, tuple[Media, str]],
    *,
    fmt: OsaExportFormat,
    stem: str,
) -> ExportPayload:
    if fmt == "zip":
        data = build_osa_zip(document, collect_media_bytes(media_index))
        return ExportPayload(
            content=data,
            media_type="application/zip",
            filename=f"{stem}.osa.zip",
        )
    data = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return ExportPayload(
        content=data,
        media_type="application/json",
        filename=f"{stem}.osa.json",
    )


def _can_export_event(event: Event, viewer: User | None) -> bool:
    if event.deleted_at is not None:
        return False
    is_admin = viewer is not None and viewer.is_admin
    if event.hidden_at is not None and not is_admin:
        return False
    is_owner = viewer is not None and (
        event.owner_id == viewer.id or any(g.user_id == viewer.id for g in event.geolocators)
    )
    if event.withdrawn_at is not None and not (is_owner or is_admin):
        return False
    return event.status == STATUS_GEOLOCATED or is_owner or is_admin


def _can_export_source(db: Session, source: Source, viewer: User | None) -> bool:
    if viewer is not None and viewer.is_admin:
        return True

    event_public = and_(
        *visible_events(),
        Event.status == STATUS_GEOLOCATED,
        Event.withdrawn_at.is_(None),
    )
    event_cond = (
        or_(event_public, and_(*visible_events(), credited_to([viewer.id])))
        if viewer is not None
        else event_public
    )
    if (
        db.query(EventSource.event_id)
        .join(Event, Event.id == EventSource.event_id)
        .filter(EventSource.source_id == source.id, event_cond)
        .first()
        is not None
    ):
        return True

    case_public = and_(*cases_service.visible_cases())
    case_cond = (
        or_(
            case_public,
            and_(
                Case.hidden_at.is_(None),
                Case.deleted_at.is_(None),
                Case.owner_id == viewer.id,
            ),
        )
        if viewer is not None
        else case_public
    )
    if (
        db.query(CaseSource.case_id)
        .join(Case, Case.id == CaseSource.case_id)
        .filter(CaseSource.source_id == source.id, case_cond)
        .first()
        is not None
    ):
        return True

    if source.site_id is not None:
        site_q = db.query(Site.id).filter(Site.id == source.site_id)
        site_owner = (
            and_(Site.hidden_at.is_(None), Site.owner_id == viewer.id)
            if viewer is not None
            else None
        )
        if source.removed_at is None:
            site_public = and_(*sites_service.visible_sites())
            site_q = site_q.filter(
                or_(site_public, site_owner) if site_owner is not None else site_public
            )
        elif site_owner is not None:
            site_q = site_q.filter(site_owner)
        else:
            return False
        return site_q.first() is not None

    return False


def export_source_osa(
    db: Session,
    *,
    source_id: uuid.UUID,
    viewer: User | None,
    fmt: OsaExportFormat,
) -> ExportPayload | None:
    """Export one source as OSA 0.4.0 JSON or ZIP. Returns ``None`` when not found or hidden."""
    source = (
        db.query(Source)
        .options(selectinload(Source.links), selectinload(Source.tags), selectinload(Source.media))
        .filter(Source.id == source_id)
        .first()
    )
    if source is None or not _can_export_source(db, source, viewer):
        return None
    if not source.links and source.media is None:
        raise SourceNotExportableError(
            "Source cannot be exported to OSA without at least one link or media file."
        )
    try:
        document, media_index = build_osa_document(sources=[source])
    except osa.ValidationError as exc:
        raise SourceNotExportableError(
            "Source cannot be exported to OSA without at least one valid link or media file."
        ) from exc
    return _encode_export(document, media_index, fmt=fmt, stem=f"source-{source.id}")


def export_single_event(
    db: Session,
    *,
    event_id: uuid.UUID,
    viewer: User | None,
    fmt: OsaExportFormat,
) -> ExportPayload | None:
    """Export one event as OSA 0.4.0 JSON or ZIP. Returns ``None`` when not found or hidden."""
    event = (
        db.query(Event)
        .options(*DETAIL_LOADS)
        .filter(Event.id == event_id, *readable_events(viewer))
        .first()
    )
    if event is None or not _can_export_event(event, viewer):
        return None
    if event.coords is None or not event.event_sources:
        raise EventNotExportableError(
            "Event cannot be exported to OSA without coordinates and at least one source."
        )
    try:
        document, media_index = build_osa_document(events=[event])
    except osa.ValidationError as exc:
        raise EventNotExportableError(
            "Event cannot be exported to OSA without coordinates and at least one valid source."
        ) from exc
    return _encode_export(document, media_index, fmt=fmt, stem=f"event-{event.id}")


def export_single_case(
    db: Session,
    *,
    case_id: uuid.UUID,
    viewer: User | None,
    fmt: OsaExportFormat,
) -> ExportPayload:
    """Export one case, its exportable events, and its collected sources as OSA 0.4.0."""
    resolved = cases_service.resolve_case(db, case_id=case_id, viewer=viewer)
    case = (
        db.query(Case)
        .options(
            joinedload(Case.owner),
            selectinload(Case.tags),
            selectinload(Case.case_sources)
            .joinedload(CaseSource.source)
            .options(
                selectinload(Source.links),
                selectinload(Source.tags),
                selectinload(Source.media),
            ),
        )
        .filter(Case.id == resolved.id)
        .one()
    )
    is_owner_or_admin = viewer is not None and (viewer.is_admin or case.owner_id == viewer.id)
    event_query = (
        db.query(Event)
        .join(CaseEvent, CaseEvent.event_id == Event.id)
        .options(*DETAIL_LOADS)
        .filter(CaseEvent.case_id == case.id, collectable_events())
    )
    if not is_owner_or_admin:
        event_query = event_query.filter(
            Event.status == STATUS_GEOLOCATED,
            Event.withdrawn_at.is_(None),
        )
    case_events = event_query.order_by(*cases_service.chronological_key()).all()
    document, media_index = build_osa_document(cases=[(case, case_events)])
    return _encode_export(document, media_index, fmt=fmt, stem=f"case-{case.id}")


def _filter_viewer_exportable(query: SAQuery[Event], viewer: User | None) -> SAQuery[Event]:
    if viewer is None:
        return query.filter(Event.status == STATUS_GEOLOCATED, Event.withdrawn_at.is_(None))
    if viewer.is_admin:
        return query
    return query.filter(
        or_(
            (Event.status == STATUS_GEOLOCATED) & Event.withdrawn_at.is_(None),
            credited_to([viewer.id]),
        )
    )


def export_filtered_events(
    db: Session,
    *,
    filters: EventFilters,
    status: list[str] | None,
    bbox: str | None,
    ids: list[uuid.UUID] | None,
    q: str | None,
    conflict_id: list[uuid.UUID] | None,
    viewer: User | None,
    fmt: OsaExportFormat,
) -> ExportPayload:
    """Export a filtered or id-selected set of events as OSA 0.4.0 JSON or ZIP."""
    validate_status_filter(status)
    cap = MAX_EXPORT_EVENTS_ZIP if fmt == "zip" else MAX_EXPORT_EVENTS_JSON

    query = db.query(Event)
    if ids:
        unique_ids = list(dict.fromkeys(ids))[:cap]
        query = query.filter(Event.id.in_(unique_ids), *readable_events(viewer))
    else:
        applied = EventFilters(
            status=status,
            conflict=filters.conflict,
            capture_device=filters.capture_device,
            role=filters.role,
            tag=filters.tag,
            occurred_date_from=filters.occurred_date_from,
            occurred_date_to=filters.occurred_date_to,
            submitted_from=filters.submitted_from,
            submitted_to=filters.submitted_to,
            author=filters.author,
            media=filters.media,
            approved=filters.approved,
            approved_by=filters.approved_by,
            approved_by_org=filters.approved_by_org,
            has_coords=filters.has_coords,
        )
        query = applied.apply(query, view="located")
    query = _filter_viewer_exportable(query, viewer)

    if bbox:
        query = query.filter(bbox_predicate(parse_bbox(bbox)))
    if conflict_id:
        query = query.filter(Event.conflicts.any(Conflict.id.in_(conflict_id)))
    if q and q.strip():
        parsed = search_service._parse(db, q.strip())[0]
        if parsed.typed:
            query = query.filter(search_service._event_match(q.strip(), parsed.typed))
        else:
            raise NoExportableEventsError("No exportable events match the query.")

    # Only pull events that can produce an OSA 0.4.0 event (coordinates + at least one source).
    query = query.filter(
        *visible_events()
        if viewer is None or not viewer.is_admin
        else (Event.deleted_at.is_(None),),
        Event.coords.isnot(None),
        Event.event_sources.any(),
    )
    events = (
        query.options(*DETAIL_LOADS)
        .order_by(Event.created_at.desc(), Event.id.desc())
        .limit(cap)
        .all()
    )
    if not events:
        raise NoExportableEventsError("No exportable events match the requested filters.")
    try:
        document, media_index = build_osa_document(events=events)
    except osa.ValidationError as exc:
        raise NoExportableEventsError("No exportable events match the requested filters.") from exc
    return _encode_export(document, media_index, fmt=fmt, stem="vidit-events")
