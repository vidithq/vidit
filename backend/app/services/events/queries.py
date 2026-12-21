"""Event read queries, loader bundles, cache keys, and wire-model serializers."""

from __future__ import annotations

import gzip
import hashlib
import re
import uuid
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Any

import orjson
from geoalchemy2 import Geography
from geoalchemy2.functions import ST_X, ST_Y
from sqlalchemy import ColumnElement, cast, func, not_, or_, select, tuple_
from sqlalchemy.orm import Session, joinedload, selectinload

from app.cache import PointSnapshot, point_snapshots, points_cache
from app.core.urls import normalised_host
from app.errors import EventNotFoundError
from app.models.event import (
    STATUS_DRAFT,
    STATUS_GEOLOCATED,
    Event,
    EventGeolocator,
    EventVersion,
)
from app.models.media import Media
from app.models.source import EventSource, Source, SourceLink
from app.models.user import User
from app.schemas.event import (
    EventList,
    EventListSort,
    EventRead,
    EventSnapshotRead,
    EventSnapshotSourceRead,
    EventVersionRead,
    FeedItemRead,
    PaginatedEventDetails,
    PossibleDuplicateRead,
)
from app.schemas.source import CoordsRead
from app.services.event_filters import (
    EventFilters,
    bbox_predicate,
    located_events,
    parse_bbox,
    snap_bbox,
    visible_events,
)
from app.services.geolocator_credit import has_pending_invite, live_geolocators
from app.services.pagination import (
    decode_cursor,
    decode_dated_cursor,
    encode_cursor,
    encode_dated_cursor,
    keyset_after,
)
from app.services.thumbnails import thumbnail_loads, thumbnail_media
from app.services.versions import has_version_zero, point_shape

from .readiness import DraftReadiness, draft_ready_predicate
from .sources import (
    SOURCE_RELATIONS as SOURCE_RELATIONS,
)
from .sources import build_source_read, shown_event_sources

# Every relationship ``build_source_read`` reads, for a query that serves sources.
SOURCE_LOAD = (
    selectinload(Event.event_sources).joinedload(EventSource.source).options(*SOURCE_RELATIONS)
)

# Every relationship ``build_event_read`` and ``build_event_list`` read for the credit line.
CREDIT_LOAD = selectinload(Event.geolocators).joinedload(EventGeolocator.user)

# Every relationship ``build_event_list`` reads. Safe under ``LIMIT``: the one ``joinedload`` is
# the many-to-one owner.
CARD_LOADS = (
    joinedload(Event.owner),
    selectinload(Event.tags),
    selectinload(Event.conflicts),
    *thumbnail_loads(),
    CREDIT_LOAD,
)

# Every relationship ``build_event_read`` reads: the event page and the detection queue.
DETAIL_LOADS = (
    joinedload(Event.owner),
    *thumbnail_loads(),
    selectinload(Event.tags),
    selectinload(Event.conflicts),
    CREDIT_LOAD,
    SOURCE_LOAD,
    selectinload(Event.detection),
)

# ``sort=occurred`` puts an undated event last with a non-NULL stand-in for keyset comparison.
_OCCURRED_KEY = func.coalesce(Event.occurred_date, date.min).label("occurred_key")

# Hostname safety pattern for duplicate-probe ILIKE matching (see :func:`_extract_host`).
_HOST_SAFE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*(\.[a-z0-9-]+)+$")
_POSSIBLE_DUPLICATES_LIMIT = 10
_POSSIBLE_DUPLICATES_RADIUS_M = 500.0


def _or_404(geo: Event | None) -> Event:
    if geo is None:
        raise EventNotFoundError("Event not found")
    return geo


def reload_event_detail(db: Session, event_id: uuid.UUID) -> Event:
    """Reload one event with every relationship ``build_event_read`` accesses."""
    return db.query(Event).options(*DETAIL_LOADS).filter(Event.id == event_id).one()


def readable_events(current_user: User | None) -> tuple[ColumnElement[bool], ...]:
    """The rows ``GET /{id}`` serves: a withheld (``hidden_at``) row only to an admin."""
    if current_user is not None and current_user.is_admin:
        return (Event.deleted_at.is_(None),)
    return visible_events()


def resolve_live_event(db: Session, event_id: uuid.UUID) -> Event:
    """Fetch a live event by id, or 404."""
    return _or_404(db.query(Event).filter(Event.id == event_id, *visible_events()).first())


def resolve_readable_event(db: Session, event_id: uuid.UUID, current_user: User | None) -> Event:
    """The event a history or approvals read may serve, with the visibility of ``GET /{id}``."""
    return _or_404(
        db.query(Event).filter(Event.id == event_id, *readable_events(current_user)).first()
    )


def _card_fields(geo: Event) -> dict[str, Any]:
    return {
        "id": geo.id,
        "title": geo.title,
        "coords": point_shape(geo.coords),
        "occurred_date": geo.occurred_date,
        "is_graphic": geo.is_graphic,
        "status": geo.status,
        "owner": geo.owner,
        "geolocators": live_geolocators(geo),
        "tags": geo.tags,
        "conflicts": geo.conflicts,
    }


def build_event_list(geo: Event) -> EventList:
    """The caller eager-loads ``CREDIT_LOAD``."""
    return EventList(**_card_fields(geo), media=thumbnail_media(geo))


def build_feed_item(geo: Event, at: datetime) -> FeedItemRead:
    return FeedItemRead(
        **_card_fields(geo), media=thumbnail_media(geo, prefer_image=True), feed_at=at
    )


def build_version_read(row: EventVersion) -> EventVersionRead:
    """A soft-deleted editor is dropped, as :func:`build_event_read` does."""
    editor = row.edited_by
    return EventVersionRead(
        id=row.id,
        version_no=row.version_no,
        edited_by=editor if editor is not None and editor.deleted_at is None else None,
        note=row.note,
        created_at=row.created_at,
        snapshot=EventSnapshotRead.model_validate(row.snapshot or {}),
        redacted=row.redacted_at is not None,
    )


def build_version_reads(
    db: Session, rows: list[EventVersion], *, viewer: User | None
) -> list[EventVersionRead]:
    """:func:`build_version_read` for ``viewer``: a reader who is not an admin reads no snapshot
    entry of a withheld source. An entry names the head of its source by ``source_id``; an entry
    filed without one, or whose head was since deleted or merged, is matched by the file and the
    links of each withheld source."""
    reads = [build_version_read(row) for row in rows]
    if viewer is not None and viewer.is_admin:
        return reads
    named: list[list[tuple[EventSnapshotSourceRead, uuid.UUID | None]]] = []
    for row, read in zip(rows, reads, strict=True):
        raw = (row.snapshot or {}).get("sources") or []
        named.append(
            [
                (entry, uuid.UUID(stored["source_id"]) if stored.get("source_id") else None)
                for entry, stored in zip(read.snapshot.sources, raw, strict=True)
            ]
        )
    pairs = [pair for entries in named for pair in entries]
    hidden_by_id = dict(
        db.execute(
            select(Source.id, Source.hidden_at.is_not(None)).where(
                Source.id.in_({source_id for _, source_id in pairs if source_id is not None})
            )
        )
        .tuples()
        .all()
    )
    named = [
        [(entry, source_id if source_id in hidden_by_id else None) for entry, source_id in entries]
        for entries in named
    ]
    unnamed = [entry for entries in named for entry, source_id in entries if source_id is None]
    files = {entry.media.storage_url for entry in unnamed if entry.media is not None}
    urls = {link.url for entry in unnamed for link in entry.links}
    withheld_files = set(
        db.scalars(
            select(Media.storage_url)
            .join(Source, Source.id == Media.source_id)
            .where(Media.storage_url.in_(files), Source.hidden_at.is_not(None))
        )
    )
    withheld_urls = set(
        db.scalars(
            select(SourceLink.url)
            .join(Source, Source.id == SourceLink.source_id)
            .where(SourceLink.url.in_(urls), Source.hidden_at.is_not(None))
        )
    )

    def withheld(entry: EventSnapshotSourceRead, source_id: uuid.UUID | None) -> bool:
        if source_id is not None:
            return hidden_by_id[source_id]
        return (entry.media is not None and entry.media.storage_url in withheld_files) or any(
            link.url in withheld_urls for link in entry.links
        )

    for read, entries in zip(reads, named, strict=True):
        read.snapshot.sources = [
            entry for entry, source_id in entries if not withheld(entry, source_id)
        ]
    return reads


def build_event_read(geo: Event, *, viewer: User | None) -> EventRead:
    """The detail read ``viewer`` gets: a withheld source only for an admin."""
    return EventRead(
        **_card_fields(geo),
        sources=[
            build_source_read(es.source, role=es.role) for es in shown_event_sources(geo, viewer)
        ],
        proof=geo.proof,
        occurred_time=geo.occurred_time,
        created_at=geo.created_at,
        geolocated_at=geo.geolocated_at,
        closed_at=geo.closed_at,
        hidden_at=geo.hidden_at,
        version_no=geo.version_no,
        close_reason=geo.close_reason,
        origin=geo.origin,
        origin_url=geo.detection.from_url if geo.detection is not None else None,
        thumbnail=thumbnail_media(geo),
    )


def serialize_event(db: Session, geo: Event, *, viewer: User | None) -> EventRead:
    read = build_event_read(geo, viewer=viewer)
    read.has_version_zero = has_version_zero(db, geo)
    return read


def get_event_detail(db: Session, *, event_id: uuid.UUID, current_user: User | None) -> EventRead:
    geo = _or_404(
        db.query(Event)
        .options(*DETAIL_LOADS)
        .filter(Event.id == event_id, *readable_events(current_user))
        .first()
    )
    read = serialize_event(db, geo, viewer=current_user)
    if current_user is not None:
        read.viewer_invite_pending = has_pending_invite(
            db, event_id=geo.id, user_id=current_user.id
        )
    return read


def _points_cache_key(bbox: tuple[float, float, float, float] | None, filters: EventFilters) -> str:
    """Hash the snapped box (``None`` for the whole world) and the filter set into a
    collision-safe cache key."""
    normalised = asdict(filters)
    for name, value in normalised.items():
        if isinstance(value, list):
            normalised[name] = sorted(value) if value else None
        elif name in ("author", "approved_by") and value:
            normalised[name] = value.lower()
    payload = orjson.dumps([bbox, normalised], option=orjson.OPT_SORT_KEYS)
    return f"points:{hashlib.sha256(payload).hexdigest()}"


def _point_rows(db: Session, filters: EventFilters) -> Any:
    """The map's events under ``filters``, one row of point fields each."""
    q = db.query(
        Event.id,
        ST_Y(Event.coords).label("lat"),
        ST_X(Event.coords).label("lng"),
        Event.occurred_date,
        Event.created_at,
        Event.status,
    )
    return filters.apply(q, catalog=True).filter(*located_events())


def _occurred_date(row: Any) -> str | None:
    return row.occurred_date.isoformat() if row.occurred_date else None


def _added_date(row: Any) -> str:
    created_at = row.created_at
    if created_at.tzinfo is not None:
        created_at = created_at.astimezone(UTC)
    return created_at.date().isoformat()


def _draft_flag(row: Any) -> int:
    return 1 if row.status == STATUS_DRAFT else 0


def get_points(db: Session, *, bbox: str, filters: EventFilters) -> tuple[bytes, str]:
    """Return compact JSON map points inside ``bbox`` and cache status (``HIT`` / ``MISS``)."""
    bounds = snap_bbox(parse_bbox(bbox))
    cache_key = _points_cache_key(bounds, filters)

    cached_bytes = points_cache.get(cache_key)
    if cached_bytes is not None:
        return cached_bytes, "HIT"

    result = [
        [str(r.id), float(r.lat), float(r.lng), _occurred_date(r), _added_date(r), _draft_flag(r)]
        for r in _point_rows(db, filters).filter(bbox_predicate(bounds))
    ]

    json_bytes = orjson.dumps(result)
    points_cache.set(cache_key, json_bytes)
    return json_bytes, "MISS"


# Decimal places of a snapshot coordinate: 0.1 m, below what a pin on the map can show.
_SNAPSHOT_COORD_DECIMALS = 6


def _build_point_snapshot(db: Session, filters: EventFilters) -> PointSnapshot:
    # A total order, so an unchanged catalog builds the same bytes and keeps its version.
    rows = _point_rows(db, filters).order_by(Event.created_at, Event.id).all()
    columns = {
        "lat": [round(float(r.lat), _SNAPSHOT_COORD_DECIMALS) for r in rows],
        "lng": [round(float(r.lng), _SNAPSHOT_COORD_DECIMALS) for r in rows],
        "occurred_date": [_occurred_date(r) for r in rows],
        "added_date": [_added_date(r) for r in rows],
        "draft": [_draft_flag(r) for r in rows],
    }
    ids = [str(r.id) for r in rows]
    version = hashlib.sha256(orjson.dumps([columns, ids])).hexdigest()[:16]

    def body(content: dict[str, Any]) -> bytes:
        return gzip.compress(orjson.dumps({"version": version, **content}), mtime=0)

    return PointSnapshot(version=version, columns=body(columns), ids=body({"ids": ids}))


def get_point_snapshot(db: Session, *, filters: EventFilters) -> tuple[PointSnapshot, str]:
    """Return every map point under ``filters`` as one snapshot, and its cache status (``HIT`` /
    ``STALE`` / ``MISS``)."""
    return point_snapshots.get_or_build(
        _points_cache_key(None, filters), lambda: _build_point_snapshot(db, filters)
    )


def list_events(
    db: Session,
    *,
    filters: EventFilters,
    bbox: str | None,
    sort: EventListSort,
    size: int,
    cursor: str | None,
) -> tuple[list[EventList], str | None]:
    """Return one page of event cards and an optional next-page cursor."""
    if sort == "occurred":
        key_columns: tuple = (_OCCURRED_KEY, Event.created_at, Event.id)
        after: tuple | None = decode_dated_cursor(cursor)
    else:
        key_columns = (Event.created_at, Event.id)
        after = decode_cursor(cursor)
    oldest = sort == "oldest"
    order = [column.asc() if oldest else column.desc() for column in key_columns]

    id_query = filters.apply(db.query(*key_columns), catalog=True)
    if bbox:
        id_query = id_query.filter(bbox_predicate(parse_bbox(bbox)))
    if after is not None:
        id_query = id_query.filter(
            keyset_after(key_columns, after) if oldest else tuple_(*key_columns) < after
        )

    window = id_query.order_by(*order).limit(size + 1).all()
    keys = window[:size]
    if not keys:
        return [], None

    if len(window) > size:
        last = keys[-1]
        next_cursor: str | None = (
            encode_dated_cursor(last.occurred_key, last.created_at, last.id)
            if sort == "occurred"
            else encode_cursor(last.created_at, last.id)
        )
    else:
        next_cursor = None

    ids = [key.id for key in keys]
    rows = db.query(Event).options(*CARD_LOADS).filter(Event.id.in_(ids)).order_by(*order).all()
    return [build_event_list(geo) for geo in rows], next_cursor


def list_drafts(
    db: Session,
    *,
    owner_id: uuid.UUID,
    page: int,
    per_page: int,
    readiness: DraftReadiness,
) -> PaginatedEventDetails:
    """The caller's ``draft`` events awaiting a publish, newest first."""
    drafts = (
        Event.owner_id == owner_id,
        Event.status == STATUS_DRAFT,
        *visible_events(),
    )
    ready = draft_ready_predicate()

    ready_total, incomplete_total = (
        db.query(
            func.count().filter(ready),
            func.count().filter(not_(ready)),
        )
        .select_from(Event)
        .filter(*drafts)
        .one()
    )
    total, page_filters = {
        "all": (ready_total + incomplete_total, drafts),
        "ready": (ready_total, (*drafts, ready)),
        "incomplete": (incomplete_total, (*drafts, not_(ready))),
    }[readiness]

    window = (
        db.query(Event)
        .options(*DETAIL_LOADS)
        .filter(*page_filters)
        .order_by(Event.created_at.desc(), Event.id.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
    )

    items = [build_event_read(geo, viewer=None) for geo in window.all()]
    return PaginatedEventDetails(
        items=items,
        total=total,
        page=page,
        per_page=per_page,
        ready_total=ready_total,
        incomplete_total=incomplete_total,
    )


def _extract_host(source_url: str) -> str | None:
    """Best-effort host extraction tolerating partial URLs for ILIKE matching."""
    host = normalised_host(source_url) or normalised_host(f"http://{source_url}")
    if host is None or not _HOST_SAFE_PATTERN.match(host):
        return None
    return host


def list_possible_duplicates(
    db: Session,
    *,
    lat: float,
    lng: float,
    source_url: str | None,
    occurred_date: str | None,
) -> list[PossibleDuplicateRead]:
    """Soft-warning duplicate probe used by the submit form."""
    host: str | None = _extract_host(source_url) if source_url else None

    parsed_date: date | None = None
    if occurred_date:
        try:
            parsed_date = date.fromisoformat(occurred_date)
        except ValueError:
            parsed_date = None

    if host is None and parsed_date is None:
        return []

    point_geog = cast(
        func.ST_SetSRID(func.ST_MakePoint(lng, lat), 4326),
        Geography,
    )
    geo_geog = cast(Event.coords, Geography)
    distance_m = func.ST_Distance(geo_geog, point_geog).label("distance_m")

    match_clauses: list[ColumnElement[bool]] = []
    if host is not None:
        match_clauses.append(Event.sources.any(Source.links.any(SourceLink.url.ilike(f"%{host}%"))))
    if parsed_date is not None:
        match_clauses.append(Event.occurred_date == parsed_date)

    rows = (
        db.query(
            Event,
            ST_Y(Event.coords).label("lat"),
            ST_X(Event.coords).label("lng"),
            distance_m,
        )
        .options(
            joinedload(Event.owner),
            selectinload(Event.event_sources)
            .joinedload(EventSource.source)
            .selectinload(Source.links),
        )
        .filter(*visible_events())
        .filter(Event.status.in_((STATUS_GEOLOCATED, STATUS_DRAFT)))
        .filter(func.ST_DWithin(geo_geog, point_geog, _POSSIBLE_DUPLICATES_RADIUS_M))
        .filter(or_(*match_clauses))
        .order_by(distance_m.asc())
        .limit(_POSSIBLE_DUPLICATES_LIMIT)
        .all()
    )

    return [
        PossibleDuplicateRead(
            id=geo.id,
            title=geo.title,
            coords=CoordsRead(lat=row_lat, lng=row_lng),
            occurred_date=geo.occurred_date,
            source_urls=[
                link.url for es in shown_event_sources(geo, None) for link in es.source.links
            ],
            distance_m=float(dist),
            owner=geo.owner,
        )
        for geo, row_lat, row_lng, dist in rows
    ]
