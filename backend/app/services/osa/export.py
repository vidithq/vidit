"""OSA 0.5.0 document and ``.osa.zip`` export for events, cases, sources, and filtered queries."""

from __future__ import annotations

import copy
import importlib.metadata
import json
import logging
import math
import mimetypes
import uuid
from collections.abc import Callable, Collection, Generator, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import quote

import osa
from botocore.exceptions import ClientError
from sqlalchemy import or_
from sqlalchemy.orm import Query as SAQuery
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.core.urls import safe_link_href
from app.models.case import Case, CaseEvent
from app.models.conflict import Conflict
from app.models.event import LAT_MAX, LAT_MIN, LNG_MAX, LNG_MIN, STATUS_GEOLOCATED, Event
from app.models.media import Media
from app.models.source import Source
from app.models.tag import Tag
from app.models.user import User
from app.schemas.osa import (
    OSA_CONFIDENCES,
    OSA_LICENSE_PATTERN,
    OSA_MIME_PATTERN,
    OSA_SHA256_PATTERN,
    OSA_TOOL_RE,
    OSA_TOPIC_RE,
    OSA_URL_PATTERN,
    PROOF_POINT_ROLES,
    TIME_ROLES,
    as_utc,
    extract_occurred_date_time,
    instant_from_time_value,
    time_value_from_occurred,
)
from app.services import cases as cases_service
from app.services import search as search_service
from app.services import versions
from app.services.event_filters import (
    EventFilters,
    bbox_predicate,
    case_eligible_events,
    credited_to,
    parse_bbox,
    visible_events,
)
from app.services.events.queries import DETAIL_LOADS, readable_events
from app.services.events.sources import shown_event_sources
from app.services.sanitize import extract_image_srcs
from app.services.storage import Storage, content_type_of_key, get_storage

from .errors import (
    EventNotExportableError,
    NoExportableEventsError,
    OsaExportTooLargeError,
    SourceNotExportableError,
)
from .extensions import (
    EXTENSION_SCHEMA_URL,
    PRODUCER_TOOL,
    VERSION_NO_FIELD,
    merge_extensions,
    split_osa_extensions,
)
from .markdown import html_to_osa_markdown
from .package import (
    EXPORT_TOO_LARGE_MESSAGE,
    MAX_OSA_EXPORT_MEDIA_BYTES,
    MediaStreamError,
    iter_osa_zip,
)

logger = logging.getLogger(__name__)

OsaExportFormat = Literal["json", "zip"]

OSA_DOCUMENT_SCHEMA = f"{osa.SCHEMA_ROOT}document.schema.json"
MAX_EXPORT_EVENTS_JSON = 500
MAX_EXPORT_EVENTS_ZIP = 100
_SIZE_CHECK_WORKERS = 8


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
    """Export payload: JSON ``content`` in full, or ZIP ``chunks`` to stream."""

    media_type: str
    filename: str
    content: bytes | None = None
    chunks: Generator[bytes, None, None] | None = None


def format_instant(value: datetime) -> str:
    """Format a datetime as an OSA 0.5.0 UTC RFC 3339 instant ending in ``Z``."""
    return as_utc(value).astimezone(UTC).isoformat().replace("+00:00", "Z")


def _valid_osa_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not OSA_URL_PATTERN.fullmatch(cleaned) or safe_link_href(cleaned) is None:
        return None
    return cleaned


def _valid_osa_license(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if cleaned and OSA_LICENSE_PATTERN.fullmatch(cleaned) else None


def _export_tags(tags: Sequence[Tag]) -> list[str]:
    return list(dict.fromkeys(t.name.strip() for t in tags if t.name.strip()))


def _export_string_tags(raw: Any) -> list[str]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    return list(
        dict.fromkeys(item.strip() for item in raw if isinstance(item, str) and item.strip())
    )


def _export_topics(raw: Any) -> list[str]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return []
    return list(
        dict.fromkeys(
            item for item in raw if isinstance(item, str) and OSA_TOPIC_RE.fullmatch(item)
        )
    )


def _public_frontend_base() -> str | None:
    base = (settings.frontend_url or "").strip().rstrip("/")
    return _valid_osa_url(base)


def _export_id(record_id: uuid.UUID, osa_id: uuid.UUID | None) -> str:
    return str(osa_id or record_id).lower()


def _lineage_id(source: Source) -> str:
    """The OSA id of every version of ``source``: its head's ``osa_id``, else the head's id."""
    head = source.head if source.head_id is not None else source
    return _export_id(head.id, head.osa_id)


class _SourceEntries:
    """The source entries of a document, one per OSA id. An entry an event cites holds the
    latest version the document's events cite; otherwise it holds the first version added."""

    def __init__(self) -> None:
        self.by_id: dict[str, dict[str, Any]] = {}
        self._cited: set[str] = set()

    def cite(self, entry: dict[str, Any]) -> None:
        export_id = entry["id"]
        kept = self.by_id.get(export_id)
        if (
            kept is None
            or export_id not in self._cited
            or entry[VERSION_NO_FIELD] > kept[VERSION_NO_FIELD]
        ):
            self.by_id[export_id] = entry
        self._cited.add(export_id)

    def collect(self, entry: dict[str, Any]) -> None:
        self.by_id.setdefault(entry["id"], entry)


def _author_entry(user: User, *, frontend_base: str | None) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": user.username}
    if frontend_base is not None:
        profile_url = _valid_osa_url(f"{frontend_base}/profile/{quote(user.username, safe='')}")
        if profile_url is not None:
            entry["url"] = profile_url
    return entry


def _serialize_author(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    entry: dict[str, Any] = {"name": name.strip()}
    author_url = _valid_osa_url(raw.get("url"))
    if author_url is not None:
        entry["url"] = author_url
    return merge_extensions(raw, entry)


def _export_authors(
    passive_authors: Any, accounts: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The imported authors, then each account they do not name: by its profile URL, or by its
    name when the imported author carries no URL."""
    authors: list[dict[str, Any]] = []
    if isinstance(passive_authors, Sequence) and not isinstance(passive_authors, (str, bytes)):
        authors = [entry for raw in passive_authors if (entry := _serialize_author(raw))]
    named = {entry.get("url", entry["name"]) for entry in authors}
    authors.extend(
        account
        for account in accounts
        if account.get("url") not in named and account["name"] not in named
    )
    return authors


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
    passive_media: Mapping[str, Any] | None = None,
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
    if isinstance(passive_media, Mapping):
        credit = passive_media.get("credit")
        if isinstance(credit, str) and credit.strip():
            entry["credit"] = credit.strip()
        if lic := _valid_osa_license(passive_media.get("license")):
            entry["license"] = lic
        merge_extensions(passive_media, entry)
    media_index.setdefault(sha256, (media, mime))
    return entry


def _serialize_origin(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    tool = raw.get("tool")
    if not isinstance(tool, str) or not OSA_TOOL_RE.fullmatch(tool):
        return None
    entry: dict[str, Any] = {"tool": tool}
    valid_url = _valid_osa_url(raw.get("url"))
    if valid_url is not None:
        entry["url"] = valid_url
    return merge_extensions(raw, entry)


def _serialize_publisher(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    entry: dict[str, Any] = {"name": name.strip()}
    platform = raw.get("platform")
    if isinstance(platform, str) and platform.strip():
        entry["platform"] = platform.strip()
    pub_url = _valid_osa_url(raw.get("url"))
    if pub_url is not None:
        entry["url"] = pub_url
    return merge_extensions(raw, entry)


def _serialize_source(
    source: Source,
    *,
    media_index: dict[str, tuple[Media, str]],
) -> dict[str, Any] | None:
    passive, third_party = split_osa_extensions(source.osa_extensions)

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
            provider = link.archive_provider or "other"
            archive_entry: dict[str, Any] = {"url": snapshot_url, "provider": provider}
            if link.archived_at is not None:
                archive_entry["archived_at"] = format_instant(link.archived_at)
            link_entry["archive"] = archive_entry
        links.append(link_entry)

    passive_media = passive.get("media") if isinstance(passive.get("media"), Mapping) else None
    media_obj = (
        _serialize_media(source.media, media_index=media_index, passive_media=passive_media)
        if source.media is not None
        else None
    )
    if not links and media_obj is None:
        return None

    entry: dict[str, Any] = {"id": _lineage_id(source)}
    if links:
        entry["links"] = links
    if media_obj is not None:
        entry["media"] = media_obj
    if source.is_graphic:
        entry["graphic"] = True
    if source.capture_device is not None:
        entry["capture_device"] = source.capture_device
    if publisher := _serialize_publisher(passive.get("publisher")):
        entry["publisher"] = publisher
    if source.title and source.title.strip():
        entry["title"] = source.title.strip()[:255]
    if tag_names := _export_tags(source.tags):
        entry["tags"] = tag_names
    if lic := _valid_osa_license(passive.get("license")):
        entry["license"] = lic
    if origin := _serialize_origin(passive.get("origin")):
        entry["origin"] = origin
    entry[VERSION_NO_FIELD] = source.version_no
    return merge_extensions(third_party, entry)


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


def _lookup_proof_media_passive(
    media: Media, passive_proof_media: Mapping[str, Any] | None
) -> Mapping[str, Any] | None:
    if not isinstance(passive_proof_media, Mapping):
        return None
    for digest in (media.sha256, media.original_sha256):
        if not digest:
            continue
        candidate = passive_proof_media.get(digest.strip().lower())
        if isinstance(candidate, Mapping):
            return candidate
    return None


def _event_proof_media(
    event: Event,
    *,
    media_index: dict[str, tuple[Media, str]],
    passive_proof_media: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    displayed = extract_image_srcs(event.proof or "")
    by_url = {m.storage_url: m for m in event.media}
    if displayed:
        ordered = [by_url[src] for src in displayed if src in by_url]
    else:
        ordered = sorted(event.media, key=lambda m: (m.created_at, m.id))
    entries: list[dict[str, Any]] = []
    for media in ordered:
        serialized = _serialize_media(
            media,
            media_index=media_index,
            passive_media=_lookup_proof_media_passive(media, passive_proof_media),
        )
        if serialized is not None:
            entries.append(serialized)
    return entries


def _reconcile_event_times(
    event: Event,
    *,
    passive_times: Any,
    source_ref_map: Mapping[str, str],
    source_by_export_id: Mapping[str, Source],
) -> list[dict[str, Any]]:
    times: list[dict[str, Any]] = []
    captured = {
        export_id: format_instant(src.captured_at)
        for export_id, src in source_by_export_id.items()
        if src.captured_at is not None
    }
    if isinstance(passive_times, Sequence) and not isinstance(passive_times, (str, bytes)):
        for raw in passive_times:
            if not isinstance(raw, Mapping):
                continue
            value = raw.get("value")
            if not isinstance(value, str) or not osa.is_time_value(value):
                continue
            role = raw.get("role", "occurred")
            if not isinstance(role, str) or role not in TIME_ROLES:
                continue
            time_entry: dict[str, Any] = {"value": value, "role": role}
            raw_source = raw.get("source")
            if isinstance(raw_source, str):
                mapped = source_ref_map.get(raw_source.strip().lower())
                if mapped is None:
                    if role == "observed":
                        continue
                else:
                    time_entry["source"] = mapped
                    if (
                        role == "observed"
                        and mapped in captured
                        and instant_from_time_value(value) is not None
                    ):
                        time_entry["value"] = captured.pop(mapped)
            elif role == "observed":
                continue
            confidence = raw.get("confidence")
            if isinstance(confidence, str) and confidence in OSA_CONFIDENCES:
                time_entry["confidence"] = confidence
            times.append(merge_extensions(raw, time_entry))

    synthesized = time_value_from_occurred(event.occurred_date, event.occurred_time)
    first_occ_idx = next(
        (idx for idx, entry in enumerate(times) if entry.get("role", "occurred") == "occurred"),
        None,
    )
    if first_occ_idx is not None:
        proj_date, proj_time = extract_occurred_date_time(times[first_occ_idx]["value"])
        if (proj_date, proj_time) != (event.occurred_date, event.occurred_time):
            if synthesized is not None:
                times[first_occ_idx]["value"] = synthesized
            else:
                times.pop(first_occ_idx)
    elif synthesized is not None:
        times.insert(0, {"value": synthesized, "role": "occurred"})
    times.extend(
        {"value": value, "role": "observed", "source": export_id}
        for export_id, value in captured.items()
    )
    return times


def _valid_coord(value: Any, *, lo: float, hi: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if not math.isfinite(val) or not (lo <= val <= hi):
        return None
    return val


def _reconcile_proof_points(
    event: Event,
    *,
    passive_points: Any,
    source_id_to_export: Mapping[uuid.UUID, str],
    source_ref_map: Mapping[str, str],
    source_by_export_id: Mapping[str, Source],
) -> list[dict[str, Any]]:
    points: list[dict[str, Any]] = []
    covered_camera_sources: set[str] = set()

    if isinstance(passive_points, Sequence) and not isinstance(passive_points, (str, bytes)):
        for raw in passive_points:
            if not isinstance(raw, Mapping):
                continue
            role = raw.get("role")
            if not isinstance(role, str) or role not in PROOF_POINT_ROLES:
                continue
            lat = _valid_coord(raw.get("lat"), lo=LAT_MIN, hi=LAT_MAX)
            lng = _valid_coord(raw.get("lng"), lo=LNG_MIN, hi=LNG_MAX)
            if lat is None or lng is None:
                continue

            mapped_source: str | None = None
            raw_source = raw.get("source")
            if isinstance(raw_source, str):
                mapped_source = source_ref_map.get(raw_source.strip().lower())

            if role == "camera":
                if mapped_source is None:
                    continue
                src_obj = source_by_export_id.get(mapped_source)
                if src_obj is not None:
                    live_pos = versions.point_shape(getattr(src_obj, "capture_position", None))
                    if live_pos is not None:
                        lat, lng = live_pos["lat"], live_pos["lng"]
                covered_camera_sources.add(mapped_source)

            point_entry: dict[str, Any] = {"lat": lat, "lng": lng, "role": role}
            label = raw.get("label")
            if isinstance(label, str) and label.strip():
                point_entry["label"] = label.strip()
            if mapped_source is not None:
                point_entry["source"] = mapped_source
            confidence = raw.get("confidence")
            if isinstance(confidence, str) and confidence in OSA_CONFIDENCES:
                point_entry["confidence"] = confidence
            points.append(merge_extensions(raw, point_entry))

    for es in event.event_sources:
        src = es.source
        src_export_id = source_id_to_export.get(src.id)
        if src_export_id is None or src_export_id in covered_camera_sources:
            continue
        cap_pos = versions.point_shape(getattr(src, "capture_position", None))
        if cap_pos is not None:
            points.append(
                {
                    "lat": cap_pos["lat"],
                    "lng": cap_pos["lng"],
                    "role": "camera",
                    "source": src_export_id,
                }
            )
            covered_camera_sources.add(src_export_id)

    return points


def _serialize_event(
    event: Event,
    *,
    frontend_base: str | None,
    media_index: dict[str, tuple[Media, str]],
    source_entries: _SourceEntries,
    viewer: User | None,
) -> dict[str, Any] | None:
    coords = versions.point_shape(event.coords)
    if coords is None:
        return None

    passive, third_party = split_osa_extensions(event.osa_extensions)

    cited_sources: list[dict[str, Any]] = []
    source_id_to_export: dict[uuid.UUID, str] = {}
    source_ref_map: dict[str, str] = {}
    source_by_export_id: dict[str, Source] = {}
    seen_cited: set[str] = set()
    local_sources: list[dict[str, Any]] = []
    shown = shown_event_sources(event, viewer)

    for es in shown:
        src = es.source
        src_doc = _serialize_source(src, media_index=media_index)
        if src_doc is None:
            continue
        src_export_id = src_doc["id"]
        source_id_to_export[src.id] = src_export_id
        source_ref_map[src_export_id] = src_export_id
        source_ref_map[str(src.id).lower()] = src_export_id
        if src.head_id is not None:
            source_ref_map[str(src.head_id).lower()] = src_export_id
        if src_export_id in seen_cited:
            continue
        seen_cited.add(src_export_id)
        source_by_export_id[src_export_id] = src
        local_sources.append(src_doc)
        ref: dict[str, Any] = {"id": src_export_id}
        if es.role is not None:
            ref["role"] = es.role
        if es.clips:
            ref["clips"] = [
                {"start_s": float(c["start_s"]), "end_s": float(c["end_s"])} for c in es.clips
            ]
        ref[VERSION_NO_FIELD] = src.version_no
        cited_sources.append(ref)

    if not cited_sources:
        return None

    authors = _export_authors(
        passive.get("authors"), _event_authors(event, frontend_base=frontend_base)
    )
    if not authors:
        return None

    for src_doc in local_sources:
        source_entries.cite(src_doc)

    location: dict[str, Any] = {"lat": coords["lat"], "lng": coords["lng"]}
    loc_passive = passive.get("location")
    if isinstance(loc_passive, Mapping):
        confidence = loc_passive.get("confidence")
        if isinstance(confidence, str) and confidence in OSA_CONFIDENCES:
            location["confidence"] = confidence
        radius = loc_passive.get("radius_m")
        if (
            not isinstance(radius, bool)
            and isinstance(radius, (int, float))
            and math.isfinite(radius)
            and radius > 0
        ):
            location["radius_m"] = radius
        footprint = loc_passive.get("footprint")
        if isinstance(footprint, Mapping) and footprint.get("type") in ("Polygon", "MultiPolygon"):
            location["footprint"] = copy.deepcopy(dict(footprint))
        merge_extensions(loc_passive, location)

    times = _reconcile_event_times(
        event,
        passive_times=passive.get("time"),
        source_ref_map=source_ref_map,
        source_by_export_id=source_by_export_id,
    )

    proof: dict[str, Any] = {}
    proof_text = html_to_osa_markdown(event.proof)
    if proof_text:
        proof["text"] = proof_text
    passive_proof_media = (
        passive.get("proof_media") if isinstance(passive.get("proof_media"), Mapping) else None
    )
    proof_media = _event_proof_media(
        event,
        media_index=media_index,
        passive_proof_media=passive_proof_media,
    )
    if proof_media:
        proof["media"] = proof_media
    proof_points = _reconcile_proof_points(
        event,
        passive_points=passive.get("proof_points"),
        source_id_to_export=source_id_to_export,
        source_ref_map=source_ref_map,
        source_by_export_id=source_by_export_id,
    )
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
    if proof:
        entry["proof"] = proof
    if topics := _export_topics(passive.get("topics")):
        entry["topics"] = topics
    if tags := _export_tags(event.tags):
        entry["tags"] = tags
    if lic := _valid_osa_license(passive.get("license")):
        entry["license"] = lic
    if origin := _serialize_origin(passive.get("origin")):
        entry["origin"] = origin
    return merge_extensions(third_party, entry)


def build_osa_document(
    *,
    events: Sequence[Event] = (),
    cases: Sequence[tuple[Case, Sequence[Event]]] = (),
    sources: Sequence[Source] = (),
    allowed_case_source_ids: Collection[uuid.UUID] | None = None,
    created_at: datetime | None = None,
    viewer: User | None = None,
) -> tuple[dict[str, Any], dict[str, tuple[Media, str]]]:
    """Assemble and validate an OSA 0.5.0 document from loaded ORM records, with the event
    sources ``viewer`` reads (:func:`shown_event_sources`)."""
    frontend_base = _public_frontend_base()
    media_index: dict[str, tuple[Media, str]] = {}
    source_entries = _SourceEntries()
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
            source_entries=source_entries,
            viewer=viewer,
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
            source_entries.collect(src_doc)

    for case, case_events in cases:
        passive, third_party = split_osa_extensions(case.osa_extensions)
        raw_event_refs = passive.get("event_refs")
        event_ref_exts: Mapping[str, Any] = (
            raw_event_refs if isinstance(raw_event_refs, Mapping) else {}
        )

        case_event_refs: list[dict[str, Any]] = []
        seen_case_events: set[str] = set()
        for event in case_events:
            exported_event_id = _add_event(event)
            if exported_event_id is not None and exported_event_id not in seen_case_events:
                seen_case_events.add(exported_event_id)
                ref: dict[str, Any] = {"id": exported_event_id}
                merge_extensions(event_ref_exts.get(exported_event_id), ref)
                case_event_refs.append(ref)

        case_source_refs: list[dict[str, Any]] = []
        seen_case_sources: set[str] = set()
        for cs in sorted(case.case_sources, key=lambda item: (item.position, item.source_id)):
            if allowed_case_source_ids is not None and cs.source_id not in allowed_case_source_ids:
                continue
            src_doc = _serialize_source(cs.source, media_index=media_index)
            if src_doc is None:
                continue
            src_export_id = src_doc["id"]
            source_entries.collect(src_doc)
            if src_export_id in seen_case_sources:
                continue
            seen_case_sources.add(src_export_id)
            case_source_refs.append(merge_extensions(cs.osa_extensions, {"id": src_export_id}))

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
        case_accounts = (
            [_author_entry(case.owner, frontend_base=frontend_base)] if case.owner else []
        )
        if case_authors := _export_authors(passive.get("authors"), case_accounts):
            case_entry["authors"] = case_authors
        if case.created_at is not None:
            case_entry["created_at"] = format_instant(case.created_at)
        if topics := _export_topics(passive.get("topics")):
            case_entry["topics"] = topics
        if tags := _export_string_tags(passive.get("tags")):
            case_entry["tags"] = tags
        if lic := _valid_osa_license(passive.get("license")):
            case_entry["license"] = lic
        if origin := _serialize_origin(passive.get("origin")):
            case_entry["origin"] = origin
        exported_cases.append(merge_extensions(third_party, case_entry))

    document: dict[str, Any] = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": PRODUCER_TOOL, "version": PRODUCER_VERSION},
        "created_at": format_instant(created_at or datetime.now(UTC)),
        "events": list(events_by_id.values()),
        "sources": list(source_entries.by_id.values()),
    }
    if document["sources"]:
        document["extensions"] = [EXTENSION_SCHEMA_URL]
    if exported_cases:
        document["cases"] = exported_cases

    osa.validate(document)
    # A package holds only the files its document names: an entry that a later version
    # replaced leaves its file out.
    named = {
        media["sha256"]
        for media in [source.get("media") for source in document["sources"]]
        + [
            image
            for event in document["events"]
            for image in event.get("proof", {}).get("media", [])
        ]
        if media
    }
    return document, {sha256: item for sha256, item in media_index.items() if sha256 in named}


def _media_stream_for_key(storage: Storage, key: str) -> Callable[[], Iterator[bytes]]:
    def _open() -> Iterator[bytes]:
        try:
            yield from storage.iter_chunks(key)
        except (FileNotFoundError, OSError, ValueError, ClientError) as exc:
            logger.warning("Cannot read stored media %s during OSA zip export: %s", key, exc)
            raise MediaStreamError(str(exc)) from exc

    return _open


def _stored_size(storage: Storage, key: str) -> int | None | Exception:
    try:
        return storage.head_size(key)
    except (OSError, ValueError, ClientError) as exc:
        return exc


def _build_media_streams(
    media_index: Mapping[str, tuple[Media, str]],
) -> dict[str, tuple[Callable[[], Iterator[bytes]], str]]:
    """Resolve every stored blob and enforce the media cap before the response starts."""
    storage = get_storage()
    keyed = [
        (sha256, mime, key)
        for sha256, (media, mime) in media_index.items()
        if (key := storage.key_from_url(media.storage_url)) is not None
    ]
    # Each check is a storage round trip; a few hundred in sequence delay the first byte by tens
    # of seconds. Fewer workers than the S3 client's default pool of 10 connections.
    pool = ThreadPoolExecutor(max_workers=_SIZE_CHECK_WORKERS)
    try:
        sizes = list(pool.map(lambda item: _stored_size(storage, item[2]), keyed))
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    streams: dict[str, tuple[Callable[[], Iterator[bytes]], str]] = {}
    total_bytes = 0
    for (sha256, mime, key), size in zip(keyed, sizes, strict=True):
        if isinstance(size, Exception):
            logger.warning(
                "Skipping unreadable stored media %s during OSA zip export: %s", key, size
            )
            continue
        if size is None:
            logger.warning("Skipping missing stored media %s during OSA zip export", key)
            continue
        total_bytes += size
        streams[sha256] = (_media_stream_for_key(storage, key), mime)
    if total_bytes > MAX_OSA_EXPORT_MEDIA_BYTES:
        raise OsaExportTooLargeError(EXPORT_TOO_LARGE_MESSAGE)
    return streams


def _encode_export(
    document: Mapping[str, Any],
    media_index: Mapping[str, tuple[Media, str]],
    *,
    fmt: OsaExportFormat,
    stem: str,
) -> ExportPayload:
    if fmt == "zip":
        return ExportPayload(
            media_type="application/zip",
            filename=f"{stem}.osa.zip",
            chunks=iter_osa_zip(document, _build_media_streams(media_index)),
        )
    data = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return ExportPayload(
        media_type="application/json",
        filename=f"{stem}.osa.json",
        content=data,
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
    return event.status == STATUS_GEOLOCATED or is_owner or is_admin


def export_source_osa(
    db: Session,
    *,
    source_id: uuid.UUID,
    viewer: User | None,
    fmt: OsaExportFormat,
) -> ExportPayload | None:
    """Export one source as OSA 0.5.0 JSON or ZIP. Returns ``None`` when not found or hidden."""
    source = (
        db.query(Source)
        .options(selectinload(Source.links), selectinload(Source.tags), selectinload(Source.media))
        .filter(Source.id == source_id)
        .first()
    )
    if source is None or not cases_service.source_visible_to(
        db, source, viewer, allow_removed_for_owner=True
    ):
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
    """Export one event as OSA 0.5.0 JSON or ZIP. Returns ``None`` when not found or hidden."""
    event = (
        db.query(Event)
        .options(*DETAIL_LOADS)
        .filter(Event.id == event_id, *readable_events(viewer))
        .first()
    )
    if event is None or not _can_export_event(event, viewer):
        return None
    if event.coords is None or not shown_event_sources(event, viewer):
        raise EventNotExportableError(
            "Event cannot be exported to OSA without coordinates and at least one source."
        )
    try:
        document, media_index = build_osa_document(events=[event], viewer=viewer)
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
    """Export one case, its exportable events, and its collected sources as OSA 0.5.0."""
    case = cases_service.resolve_case(db, case_id=case_id, viewer=viewer)
    is_owner_or_admin = viewer is not None and (viewer.is_admin or case.owner_id == viewer.id)
    event_query = (
        db.query(Event)
        .join(CaseEvent, CaseEvent.event_id == Event.id)
        .options(*DETAIL_LOADS)
        .filter(CaseEvent.case_id == case.id, case_eligible_events())
    )
    if not is_owner_or_admin:
        event_query = event_query.filter(Event.status == STATUS_GEOLOCATED)
    case_events = event_query.order_by(*cases_service.chronological_key()).all()
    visible_case_source_ids = cases_service.visible_source_ids(
        db, [cs.source_id for cs in case.case_sources], viewer
    )
    document, media_index = build_osa_document(
        cases=[(case, case_events)],
        allowed_case_source_ids=visible_case_source_ids,
        viewer=viewer,
    )
    return _encode_export(document, media_index, fmt=fmt, stem=f"case-{case.id}")


def _filter_viewer_exportable(query: SAQuery[Event], viewer: User | None) -> SAQuery[Event]:
    if viewer is None:
        return query.filter(Event.status == STATUS_GEOLOCATED)
    if viewer.is_admin:
        return query
    return query.filter(or_(Event.status == STATUS_GEOLOCATED, credited_to([viewer.id])))


def export_filtered_events(
    db: Session,
    *,
    filters: EventFilters,
    bbox: str | None,
    ids: list[uuid.UUID] | None,
    q: str | None,
    conflict_id: list[uuid.UUID] | None,
    viewer: User | None,
    fmt: OsaExportFormat,
) -> ExportPayload:
    """Export a filtered or id-selected set of events as OSA 0.5.0 JSON or ZIP."""
    cap = MAX_EXPORT_EVENTS_ZIP if fmt == "zip" else MAX_EXPORT_EVENTS_JSON
    cleaned_q = (q or "").strip()

    if ids:
        unique_ids = list(dict.fromkeys(ids))[:cap]
        id_criteria = (Event.id.in_(unique_ids), *readable_events(viewer))
        if cleaned_q:
            query = search_service.matching_events(
                db,
                Event,
                criteria=id_criteria,
                query=cleaned_q,
                catalog=False,
                filters=EventFilters(),
            )
        else:
            query = db.query(Event).filter(*id_criteria)
    elif cleaned_q:
        query = search_service.matching_events(
            db, Event, query=cleaned_q, catalog=True, filters=filters
        )
    else:
        query = filters.apply(db.query(Event), catalog=True)
    query = _filter_viewer_exportable(query, viewer)

    if bbox:
        query = query.filter(bbox_predicate(parse_bbox(bbox)))
    if conflict_id:
        query = query.filter(Event.conflicts.any(Conflict.id.in_(conflict_id)))

    # Only pull events that can produce an OSA 0.5.0 event (coordinates + at least one source).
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
        document, media_index = build_osa_document(events=events, viewer=viewer)
    except osa.ValidationError as exc:
        raise NoExportableEventsError("No exportable events match the requested filters.") from exc
    return _encode_export(document, media_index, fmt=fmt, stem="vidit-events")
