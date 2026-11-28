"""Version history of an event: snapshot, read, redact, media floor.

Media rows are not versioned, so the shared intake asks :func:`referenced_media_urls` before
dropping a proof-media row: a row some snapshot displayed stays, object included. A source
file goes with its row; the snapshot carries the source's whole render shape and only the
stored object is held alive (:func:`referenced_source_media`).
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, cast

from geoalchemy2.shape import to_shape
from shapely.geometry import Point, mapping
from sqlalchemy import exists
from sqlalchemy.orm import Session, joinedload

from app.errors import CodedError
from app.models.conflict import Conflict
from app.models.event import Event, EventProofPoint, EventTime, EventVersion, VersionZero
from app.models.media import Media
from app.models.site import SiteVersion
from app.models.source import EventSource
from app.models.tag import Tag
from app.models.user import User
from app.schemas.media import MediaRead
from app.schemas.osa import coords_as_lists
from app.services import notifications
from app.services.sanitize import extract_image_srcs

# Version ceiling per event: a script re-posting the same edit would otherwise
# grow snapshot rows and pinned proof images without bound. Exempt: a save whose
# only change is archived copies (see :func:`file_version`).
MAX_VERSIONS_PER_EVENT = 100

# Below ``pagination.MAX_PAGE_SIZE`` on purpose: a page of 100 would serve every
# history whole and the cursor walk would never run.
HISTORY_PAGE_SIZE = 50

# Fields the no-change check reads, as :func:`build_snapshot` stores them. Two of
# its keys are absent on purpose: ``proof_media`` derives from the proof body, and
# ``sources`` name stored files and archive stamps an incoming write cannot state
# (callers compare them through ``services/events/sources.comparable``).
COMPARED_FIELDS: tuple[str, ...] = (
    "title",
    "coords",
    "location_confidence",
    "location_radius_m",
    "location_footprint",
    "occurred_date",
    "occurred_time",
    "times",
    "proof_points",
    "topics",
    "license",
    "origin",
    "withdrawn",
    "osa_id",
    "tags",
    "conflicts",
    "proof",
)


class VersionLimitError(CodedError):
    """Never raised for a save whose only change is archived copies."""

    code = "version_limit"
    status_code = 409


def point_shape(value: Any) -> dict[str, float] | None:
    """Same nesting as ``schemas/event.CoordsRead``."""
    if value is None:
        return None
    point = cast(Point, to_shape(value))
    return {"lat": point.y, "lng": point.x}


def footprint_geojson(value: Any) -> dict[str, Any] | None:
    """Serialise a stored PostGIS Polygon or MultiPolygon as a plain GeoJSON dict."""
    if value is None:
        return None
    raw = mapping(to_shape(value))
    return {"type": raw["type"], "coordinates": coords_as_lists(raw["coordinates"])}


def time_entries(times: Iterable[EventTime]) -> list[dict[str, Any]]:
    """Dated statements as a snapshot stores them."""
    return [
        {
            "value": entry.value,
            "role": entry.role,
            "source_id": str(entry.source_id) if entry.source_id is not None else None,
            "confidence": entry.confidence,
        }
        for entry in times
    ]


def proof_point_entries(points: Iterable[EventProofPoint]) -> list[dict[str, Any]]:
    """Proof points as a snapshot stores them."""
    entries: list[dict[str, Any]] = []
    for entry in points:
        shape = point_shape(entry.coords)
        assert shape is not None
        entries.append(
            {
                "lat": shape["lat"],
                "lng": shape["lng"],
                "role": entry.role,
                "label": entry.label,
                "source_id": str(entry.source_id) if entry.source_id is not None else None,
                "confidence": entry.confidence,
            }
        )
    return entries


def tag_entries(tags: Iterable[Tag]) -> list[dict[str, str]]:
    """Tags as a snapshot stores them. The name stays readable after a rename or delete."""
    return [{"id": str(t.id), "name": t.name} for t in tags]


def conflict_entries(conflicts: Iterable[Conflict]) -> list[dict[str, str]]:
    """Conflicts as a snapshot stores them (see :func:`tag_entries`)."""
    return [{"id": str(c.id), "name": c.name} for c in conflicts]


def media_entry(media: Media) -> dict[str, Any]:
    """One media row as a snapshot stores it, serialised through ``MediaRead``.

    Stores the whole row, not a reference: a dropped source's row is deleted.
    ``mode="json"`` makes the UUID a string for JSONB.
    """
    return MediaRead.model_validate(media).model_dump(mode="json")


def source_entry(link: EventSource) -> dict[str, Any]:
    """One source as a snapshot stores it: the shape ``schemas/source.SourceRead`` serves,
    minus the id (a source is re-filed by its content, not its row)."""
    source = link.source
    publisher = (
        {
            "name": source.publisher_name,
            "platform": source.publisher_platform,
            "url": source.publisher_url,
        }
        if source.publisher_name is not None
        else None
    )
    origin = (
        {"tool": source.origin_tool, "url": source.origin_url}
        if source.origin_tool is not None
        else None
    )
    return {
        "osa_id": str(source.osa_id) if source.osa_id is not None else None,
        "title": source.title,
        "role": link.role,
        "capture_device": source.capture_device,
        "captured_at": source.captured_at.isoformat() if source.captured_at else None,
        "capture_position": point_shape(source.capture_position),
        "is_graphic": source.is_graphic,
        "publisher": publisher,
        "license": source.license,
        "origin": origin,
        "links": [
            {
                "url": source_link.url,
                "posted_at": source_link.posted_at.isoformat() if source_link.posted_at else None,
                "posted_at_precision": source_link.posted_at_precision,
                "snapshot_url": source_link.snapshot_url,
                "archive_provider": source_link.archive_provider,
                "archived_at": (
                    source_link.archived_at.isoformat() if source_link.archived_at else None
                ),
            }
            for source_link in source.links
        ],
        "tags": tag_entries(source.tags),
        "media": media_entry(source.media) if source.media is not None else None,
    }


def build_snapshot(geo: Event) -> dict[str, Any]:
    """The event's current editable state, as the JSON one version stores.

    Exactly the field set :func:`services.events.save_version` writes, so snapshots plus the
    live row are a complete history. ``proof_media`` lists only images THIS version's proof
    body references, otherwise it would misreport the version and pin images forever.
    """
    displayed = set(extract_image_srcs(geo.proof))
    origin = (
        {"tool": geo.origin_tool, "url": geo.origin_url} if geo.origin_tool is not None else None
    )
    withdrawn = (
        {
            "at": geo.withdrawn_at.astimezone(UTC).isoformat(),
            "reason": geo.withdrawn_reason,
        }
        if geo.withdrawn_at is not None
        else None
    )
    return {
        "title": geo.title,
        "coords": point_shape(geo.coords),
        "location_confidence": geo.location_confidence,
        "location_radius_m": geo.location_radius_m,
        "location_footprint": footprint_geojson(geo.location_footprint),
        "occurred_date": geo.occurred_date.isoformat() if geo.occurred_date is not None else None,
        "occurred_time": geo.occurred_time.isoformat() if geo.occurred_time is not None else None,
        "times": time_entries(geo.times),
        "proof_points": proof_point_entries(geo.proof_points),
        "topics": list(geo.topics),
        "license": geo.license,
        "origin": origin,
        "withdrawn": withdrawn,
        "osa_id": str(geo.osa_id) if geo.osa_id is not None else None,
        "sources": [source_entry(link) for link in geo.event_sources],
        "tags": tag_entries(geo.tags),
        "conflicts": conflict_entries(geo.conflicts),
        "proof": geo.proof,
        "proof_media": [media_entry(m) for m in geo.media if m.storage_url in displayed],
    }


def _ids(entries: Any) -> list[str]:
    """The ids of a snapshot's ``tags`` / ``conflicts`` fragment, sorted."""
    return sorted(str(entry["id"]) for entry in entries)


def matches_current(current: Mapping[str, Any], proposed: Mapping[str, Any]) -> bool:
    """True when every versioned field of ``proposed`` equals the stored one's.

    Tags and conflicts compare as sets of ids, so ordering or a rename is not a change. Run it
    under the caller's lock before anything is staged, so a refused write files nothing.
    """
    for field in COMPARED_FIELDS:
        if field in ("tags", "conflicts"):
            if _ids(current[field]) != _ids(proposed[field]):
                return False
        elif current[field] != proposed[field]:
            return False
    return True


def file_version(
    db: Session,
    *,
    geo: Event,
    edited_by: User,
    note: str | None,
    snapshot: dict[str, Any] | None = None,
    enforce_ceiling: bool = True,
) -> EventVersion:
    """File the state the row carries and move it to the next version.

    ``enforce_ceiling=False`` is for a save whose only change is archived copies: otherwise a
    source that dies at the ceiling would be unarchivable.

    Staged, not committed. Call it before mutating any field, since the snapshot reads the
    live row.
    """
    if enforce_ceiling and geo.version_no >= MAX_VERSIONS_PER_EVENT:
        raise VersionLimitError(
            f"This event has reached {MAX_VERSIONS_PER_EVENT} versions and can no longer be edited."
        )
    row = EventVersion(
        event_id=geo.id,
        version_no=geo.version_no,
        edited_by_id=edited_by.id,
        note=note,
        snapshot=build_snapshot(geo) if snapshot is None else snapshot,
    )
    db.add(row)
    notifications.notify_re_approve_requested(
        db, event=geo, editor_id=edited_by.id, superseded_version=geo.version_no
    )
    geo.version_no = geo.version_no + 1
    return row


def _media_entries(fragment: Any) -> list[dict[str, Any]]:
    """One snapshot's media list, defensively.

    A redacted snapshot is ``{}`` and older versions may lack the key, so
    anything but a list of objects reads as no entries. A text round-trip is
    decoded so the media floor never reads "nothing referenced" and deletes a
    file a version still renders.
    """
    if isinstance(fragment, str):
        fragment = json.loads(fragment)
    if not isinstance(fragment, list):
        return []
    return [entry for entry in fragment if isinstance(entry, dict)]


def _source_files(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [source["media"] for source in sources if isinstance(source.get("media"), dict)]


def storage_urls(entries: Iterable[Mapping[str, Any]]) -> set[str]:
    """The ``storage_url`` of each snapshot media entry that carries one."""
    return {url for entry in entries if isinstance(url := entry.get("storage_url"), str)}


def source_media_of(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The files of one already-read snapshot's sources."""
    return _source_files(_media_entries(snapshot.get("sources")))


def _fragments(db: Session, event_id: uuid.UUID, key: str) -> list[dict[str, Any]]:
    """That fragment of every readable snapshot of one event, flattened.

    Redacted versions are skipped: nothing renders them, so a file only they
    named is free to delete.
    """
    entries: list[dict[str, Any]] = []
    for (fragment,) in (
        db.query(EventVersion.snapshot[key])
        .filter(EventVersion.event_id == event_id)
        .filter(EventVersion.redacted_at.is_(None))
    ):
        entries.extend(_media_entries(fragment))
    return entries


def referenced_media_urls(db: Session, event_id: uuid.UUID) -> set[str]:
    """Every proof-image URL this event's readable snapshots display."""
    return storage_urls(_fragments(db, event_id, "proof_media"))


def referenced_source_media(db: Session, event_id: uuid.UUID) -> list[dict[str, Any]]:
    """Every source file this event's readable snapshots render.

    Returns entries, not URLs: a dropped source deletes the row, so the storage key
    (derivatives included) resolves from the snapshot alone. Sweeps ask here first.
    """
    return _source_files(_fragments(db, event_id, "sources"))


def version_zero(db: Session, geo: Event) -> VersionZero | None:
    """What the event's version 0 is, or ``None`` when its history has none.

    An unpublished row is version 0 itself. A published row has one when it was published
    from a request or a detection; a row created published, or published before the publish
    filed version 0, starts at version 1.
    """
    if (
        geo.version_no > 0
        and not db.query(
            exists().where(EventVersion.event_id == geo.id, EventVersion.version_no == 0)
        ).scalar()
    ):
        return None
    return "request" if geo.requested_at is not None else "detection"


def _parent_column(model: type[EventVersion | SiteVersion]) -> Any:
    return EventVersion.event_id if model is EventVersion else SiteVersion.site_id


def count_versions(
    db: Session, model: type[EventVersion | SiteVersion], parent_id: uuid.UUID
) -> int:
    """How many superseded versions the event or site carries, redacted rows included."""
    return db.query(model).filter(_parent_column(model) == parent_id).count()


def list_versions[V: (EventVersion, SiteVersion)](
    db: Session, model: type[V], parent_id: uuid.UUID, *, limit: int, cursor: int | None = None
) -> list[V]:
    """One page of the event's or site's superseded versions, newest first, over-fetched by one
    row.

    ``version_no`` is unique per parent and taken under the row lock, so the cursor needs no
    tiebreaker and avoids ``created_at`` clock skew between instances.
    """
    query = (
        db.query(model)
        .options(joinedload(model.edited_by))
        .filter(_parent_column(model) == parent_id)
    )
    if cursor is not None:
        query = query.filter(model.version_no < cursor)
    return query.order_by(model.version_no.desc()).limit(limit + 1).all()


def get_version[V: (EventVersion, SiteVersion)](
    db: Session, model: type[V], parent_id: uuid.UUID, version_no: int
) -> V | None:
    return (
        db.query(model)
        .options(joinedload(model.edited_by))
        .filter(_parent_column(model) == parent_id, model.version_no == version_no)
        .first()
    )


def redact_version(db: Session, *, version: EventVersion, actor_id: uuid.UUID) -> bool:
    """Blank one filed version's content, keeping its number and its byline.

    Staged, not committed: the caller owns the transaction and the sweep of images only this
    version displayed. Returns ``False`` if already redacted.
    """
    if version.redacted_at is not None:
        return False
    version.redacted_at = datetime.now(UTC)
    version.redacted_by_id = actor_id
    version.snapshot = {}
    version.note = None
    return True
