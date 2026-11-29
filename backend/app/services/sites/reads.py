"""Site queries, map reads, zone snapshots, suggestions, and version readers."""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

import orjson
from geoalchemy2 import Geography
from geoalchemy2.functions import ST_X, ST_Y
from geoalchemy2.shape import from_shape
from shapely.geometry import Polygon
from shapely.validation import explain_validity
from sqlalchemy import (
    ColumnElement,
    Date,
    Subquery,
    case,
    cast,
    func,
    null,
    or_,
    select,
    true,
)
from sqlalchemy.orm import Session, aliased, joinedload

from app.models.event import Event
from app.models.media import Media
from app.models.site import EventSiteLink, Site, SiteContour, SiteVersion
from app.models.source import Source, SourceLink
from app.models.user import User
from app.schemas.event import CoordsRead
from app.schemas.media import MediaRead
from app.schemas.site import (
    MAX_ZONE_AREA_KM2,
    MAX_ZONE_LNG_SPAN_DEG,
    LatestLinkEffect,
    SiteContourRead,
    SiteItem,
    SiteLastSourceRead,
    SiteLinkedEventRead,
    SiteList,
    SiteOverlapRead,
    SiteRead,
    SiteSnapshot,
    SiteSourceRead,
    SiteSuggestionRead,
    SiteVersionRead,
    ZonePolygon,
)
from app.schemas.source import ImageryProviderRead, ImageryProviderRef
from app.schemas.user import AuthorRef
from app.services import versions
from app.services.event_filters import site_linkable_events
from app.services.events.coordinates import validate_coordinates
from app.services.events.errors import InvalidCoordinatesError
from app.services.events.queries import SOURCE_RELATIONS
from app.services.events.sources import build_source_read
from app.services.evidence_intake import StoredObject, media_objects
from app.services.imagery import image_provider
from app.services.thumbnails import thumbnail_loads, thumbnail_media

from .errors import (
    InvalidZoneError,
    SiteNotFoundError,
    SiteVersionNotFoundError,
    ZoneTooLargeError,
    ZoneTooWideError,
)

# Sites one map read returns; past it the oldest sites are absent from the response.
MAP_SITES_LIMIT = 1000
# A site's sources as its page lists them: oldest capture first.
SITE_SOURCE_ORDER = (Source.captured_at, Source.created_at, Source.id)
OVERLAPS_LIMIT = 20
SUGGESTIONS_LIMIT = 20
# Generated into the frontend's ``lib/api-constants.ts``.
DEFAULT_MARGIN_M = 10_000
MAX_MARGIN_M = 10_000


def visible_sites() -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    """Not withheld, and owned by a non-deleted account, like ``case_reads.visible_cases``."""
    return Site.hidden_at.is_(None), Site.owner.has(User.deleted_at.is_(None))


def live_sources() -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    return Source.site_id.is_not(None), Source.removed_at.is_(None)


def live_contours() -> ColumnElement[bool]:
    return SiteContour.superseded_at.is_(None)


def captured_date(column: Any = Source.captured_at) -> ColumnElement[date]:
    # The UTC day, whatever the session time zone.
    return cast(func.timezone("UTC", column), Date)


def _actor(user: User | None) -> AuthorRef | None:
    return AuthorRef.model_validate(user) if user is not None and user.deleted_at is None else None


def zone_shape(db: Session, zone: ZonePolygon) -> Any:
    """The stored geometry for a zone after vertex, validity, longitude span, and area checks."""
    try:
        for ring in zone.coordinates:
            for lng, lat in ring:
                validate_coordinates(lat, lng)
    except InvalidCoordinatesError as exc:
        raise InvalidZoneError(str(exc)) from exc
    polygon = Polygon(zone.coordinates[0], zone.coordinates[1:])
    # Mirrored by the frontend's lib/siteZone.zoneSelfIntersects; change both.
    if not polygon.is_valid:
        raise InvalidZoneError(f"The zone is not a valid polygon: {explain_validity(polygon)}")
    if polygon.area == 0:
        raise InvalidZoneError("The zone has no area")
    min_lng, _, max_lng, _ = polygon.bounds
    if max_lng - min_lng >= MAX_ZONE_LNG_SPAN_DEG:
        raise ZoneTooWideError(
            f"The zone must span less than {MAX_ZONE_LNG_SPAN_DEG} degrees of longitude"
        )
    geometry = from_shape(polygon, srid=4326)
    area_m2 = db.scalar(select(func.ST_Area(cast(geometry, Geography)))) or 0
    if area_m2 > MAX_ZONE_AREA_KM2 * 1_000_000:
        raise ZoneTooLargeError(f"The zone must cover at most {MAX_ZONE_AREA_KM2:,} km²")
    return geometry


def _geojson(raw: str) -> ZonePolygon:
    return ZonePolygon.model_validate(orjson.loads(raw))


def zones_at(as_of: date | None) -> Subquery:
    """One row per site: the live contour valid on ``as_of``, or the current one when ``None``."""
    query = (
        select(
            SiteContour.id.label("contour_id"),
            SiteContour.site_id.label("site_id"),
            SiteContour.zone.label("zone"),
        )
        .join(Source, Source.id == SiteContour.source_id)
        .where(live_contours())
        .distinct(SiteContour.site_id)
    )
    if as_of is not None:
        query = query.where(captured_date() <= as_of)
    return query.order_by(
        SiteContour.site_id, Source.captured_at.desc(), SiteContour.created_at.desc()
    ).subquery("zone_at")


def _latest_link_at(as_of: date | None) -> Any:
    """Per site, the link to a dated linkable event with latest ``occurred_date`` <= ``as_of``."""
    query = (
        select(
            EventSiteLink.effect.label("effect"),
            Event.occurred_date.label("occurred_date"),
            Event.id.label("event_id"),
        )
        .join(Event, Event.id == EventSiteLink.event_id)
        .where(
            EventSiteLink.site_id == Site.id,
            site_linkable_events(),
            Event.occurred_date.is_not(None),
        )
    )
    if as_of is not None:
        query = query.where(Event.occurred_date <= as_of)
    return (
        query.order_by(Event.occurred_date.desc(), EventSiteLink.linked_at.desc(), Event.id.desc())
        .limit(1)
        .lateral("latest_link")
    )


def link_urls(db: Session, source_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[str]]:
    urls: dict[uuid.UUID, list[str]] = defaultdict(list)
    if not source_ids:
        return urls
    for source_id, url in (
        db.query(SourceLink.source_id, SourceLink.url)
        .filter(SourceLink.source_id.in_(source_ids))
        .order_by(
            SourceLink.source_id,
            SourceLink.posted_at.asc().nulls_last(),
            SourceLink.created_at,
            SourceLink.id,
        )
    ):
        urls[source_id].append(url)
    return urls


def last_sources(
    db: Session, site_ids: Sequence[uuid.UUID], as_of: date | None
) -> dict[uuid.UUID, SiteLastSourceRead]:
    """Per site, the live source with the latest capture on or before ``as_of`` and its provider."""
    if not site_ids:
        return {}
    query = (
        db.query(Source.id, Source.site_id, Source.captured_at)
        .filter(Source.site_id.in_(site_ids), *live_sources())
        .distinct(Source.site_id)
    )
    if as_of is not None:
        query = query.filter(captured_date() <= as_of)
    rows = query.order_by(Source.site_id, Source.captured_at.desc(), Source.created_at.desc()).all()
    urls = link_urls(db, [row.id for row in rows])
    last: dict[uuid.UUID, SiteLastSourceRead] = {}
    for row in rows:
        provider = image_provider(urls[row.id])
        last[row.site_id] = SiteLastSourceRead(
            id=row.id,
            captured_at=row.captured_at,
            provider=ImageryProviderRef.model_validate(provider) if provider else None,
        )
    return last


def site_images(db: Session, site_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, Media]:
    """Per site, the image of its first live non-graphic source in site page source order."""
    if not site_ids:
        return {}
    rows = (
        db.query(Source.site_id, Media)
        .join(Media, Media.source_id == Source.id)
        .filter(
            Source.site_id.in_(site_ids),
            *live_sources(),
            Source.is_graphic.is_(False),
            Media.kind == "image",
        )
        .distinct(Source.site_id)
        .order_by(Source.site_id, *SITE_SOURCE_ORDER)
        .all()
    )
    return {site_id: media for site_id, media in rows}


def media_read(media: Media | None) -> MediaRead | None:
    return None if media is None else MediaRead.model_validate(media)


def _site_states(
    db: Session,
    *,
    as_of: date | None,
    criteria: Sequence[ColumnElement[bool]],
    limit: int,
    bounds: tuple[float, float, float, float] | None = None,
) -> list[tuple[Site, dict[str, Any]]]:
    zone = zones_at(as_of)
    latest = _latest_link_at(as_of)
    in_box: list[ColumnElement[bool]] = []
    if bounds is not None:
        south, west, north, east = bounds
        envelope = func.ST_MakeEnvelope(west, south, east, north, 4326)
        in_box.append(func.ST_Intersects(zone.c.zone, envelope))
    centroid = func.ST_Centroid(zone.c.zone)
    rows = (
        db.query(
            Site,
            func.ST_AsGeoJSON(zone.c.zone),
            ST_Y(centroid),
            ST_X(centroid),
            zone.c.contour_id,
            latest.c.effect,
            latest.c.occurred_date,
            latest.c.event_id,
        )
        .join(zone, zone.c.site_id == Site.id)
        .outerjoin(latest, true())
        .filter(*criteria, *in_box)
        .order_by(Site.created_at.desc(), Site.id.desc())
        .limit(limit)
        .all()
    )
    site_ids = [row[0].id for row in rows]
    last_sources_by_site = last_sources(db, site_ids, as_of)
    images = site_images(db, site_ids)
    states: list[tuple[Site, dict[str, Any]]] = []
    for site, zone_json, lat, lng, contour_id, link_effect, link_date, link_event_id in rows:
        states.append(
            (
                site,
                {
                    "id": site.id,
                    "name": site.name,
                    "kind": site.kind,
                    "zone": _geojson(zone_json),
                    "centroid": CoordsRead(lat=lat, lng=lng),
                    "contour_id": contour_id,
                    "last_source": last_sources_by_site.get(site.id),
                    "media": media_read(images.get(site.id)),
                    "latest_link_effect": None
                    if link_event_id is None
                    else LatestLinkEffect(
                        effect=link_effect, occurred_date=link_date, event_id=link_event_id
                    ),
                },
            )
        )
    return states


def list_sites(
    db: Session, *, bounds: tuple[float, float, float, float], as_of: date
) -> list[SiteList]:
    states = _site_states(
        db, as_of=as_of, criteria=visible_sites(), limit=MAP_SITES_LIMIT, bounds=bounds
    )
    return [SiteList(**state, owner_id=site.owner_id) for site, state in states]


def resolve_site(db: Session, *, site_id: uuid.UUID, viewer: User | None) -> Site:
    """An admin also reads a withheld site."""
    query = db.query(Site).options(joinedload(Site.owner)).filter(Site.id == site_id)
    if viewer is None or not viewer.is_admin:
        query = query.filter(*visible_sites())
    site = query.first()
    if site is None:
        raise SiteNotFoundError("Site not found")
    return site


def source_read(source: Source) -> SiteSourceRead:
    provider = image_provider([link.url for link in source.links])
    return SiteSourceRead(
        **build_source_read(source).model_dump(),
        provider=ImageryProviderRead.model_validate(provider) if provider else None,
        author=_actor(source.author),
        note=source.note,
        created_at=source.created_at,
    )


def site_sources(db: Session, *criteria: ColumnElement[bool]) -> list[SiteSourceRead]:
    rows = (
        db.query(Source)
        .options(*SOURCE_RELATIONS, joinedload(Source.author))
        .filter(Source.site_id.is_not(None), *criteria)
        .order_by(*SITE_SOURCE_ORDER)
        .all()
    )
    return [source_read(row) for row in rows]


def _contours(db: Session, *criteria: ColumnElement[bool]) -> list[SiteContourRead]:
    rows = (
        db.query(SiteContour, func.ST_AsGeoJSON(SiteContour.zone), Source.captured_at)
        .join(Source, Source.id == SiteContour.source_id)
        .options(joinedload(SiteContour.author))
        .filter(*criteria)
        .order_by(Source.captured_at, SiteContour.created_at, SiteContour.id)
        .all()
    )
    return [
        SiteContourRead(
            id=contour.id,
            zone=_geojson(zone_json),
            source_id=contour.source_id,
            captured_at=captured_at,
            author=_actor(contour.author),
            created_at=contour.created_at,
        )
        for contour, zone_json, captured_at in rows
    ]


def _linked_events(db: Session, site_id: uuid.UUID) -> list[SiteLinkedEventRead]:
    """Visible linked events, each measured against the live contour valid on its date."""
    contour = aliased(SiteContour)
    source = aliased(Source)
    valid = or_(
        Event.occurred_date.is_(None), captured_date(source.captured_at) <= Event.occurred_date
    )
    measured = (
        select(contour.id.label("contour_id"), contour.zone.label("zone"))
        .join(source, source.id == contour.source_id)
        .where(contour.site_id == site_id, contour.superseded_at.is_(None))
        .order_by(
            valid.desc(),
            case((valid, source.captured_at)).desc().nulls_last(),
            case((valid, contour.created_at)).desc().nulls_last(),
            source.captured_at.asc(),
            contour.created_at.asc(),
        )
        .limit(1)
        .lateral("measured")
    )
    rows = (
        db.query(
            Event,
            EventSiteLink.effect,
            EventSiteLink.linked_at,
            ST_Y(Event.coords),
            ST_X(Event.coords),
            measured.c.contour_id,
            func.ST_Covers(measured.c.zone, Event.coords),
            func.ST_Distance(cast(Event.coords, Geography), cast(measured.c.zone, Geography)),
        )
        .select_from(EventSiteLink)
        .join(Event, Event.id == EventSiteLink.event_id)
        .join(measured, true())
        .options(joinedload(Event.owner), *thumbnail_loads())
        .filter(EventSiteLink.site_id == site_id, site_linkable_events())
        .order_by(Event.occurred_date.asc().nulls_last(), Event.created_at.asc())
        .all()
    )
    return [
        SiteLinkedEventRead(
            id=event.id,
            title=event.title,
            occurred_date=event.occurred_date,
            coords=CoordsRead(lat=lat, lng=lng),
            owner=event.owner,
            is_graphic=event.is_graphic,
            media=thumbnail_media(event),
            effect=effect,
            linked_at=linked_at,
            inside_zone=inside,
            distance_m=None if inside else float(distance),
            measured_contour_id=contour_id,
        )
        for event, effect, linked_at, lat, lng, contour_id, inside, distance in rows
    ]


def build_site_read(db: Session, site: Site) -> SiteRead:
    ((_, state),) = _site_states(db, as_of=None, criteria=[Site.id == site.id], limit=1)
    return SiteRead(
        **state,
        owner=site.owner,
        version_no=site.version_no,
        hidden_at=site.hidden_at,
        sources=site_sources(db, Source.site_id == site.id, *live_sources()),
        contours=_contours(db, SiteContour.site_id == site.id, live_contours()),
        linked_events=_linked_events(db, site.id),
        created_at=site.created_at,
        updated_at=site.updated_at,
    )


def find_overlaps(db: Session, zone: ZonePolygon) -> list[SiteOverlapRead]:
    """Visible sites whose current zone shares area with ``zone``, larger share first."""
    geometry = zone_shape(db, zone)
    current = zones_at(None)
    intersection = cast(func.ST_Intersection(current.c.zone, geometry), Geography)
    overlap_area = func.ST_Area(intersection)
    new_area = func.ST_Area(cast(geometry, Geography))
    existing_area = func.ST_Area(cast(current.c.zone, Geography))
    share_of_new_zone = overlap_area / new_area
    rows = (
        db.query(Site, share_of_new_zone, overlap_area / existing_area)
        .join(current, current.c.site_id == Site.id)
        .filter(
            *visible_sites(), func.ST_Intersects(current.c.zone, geometry), share_of_new_zone > 0
        )
        .order_by(func.least(share_of_new_zone, 1.0).desc())
        .limit(OVERLAPS_LIMIT)
        .all()
    )
    return [
        SiteOverlapRead(
            id=site.id,
            name=site.name,
            kind=site.kind,
            share_of_new_zone=min(float(of_new), 1.0),
            share_of_existing_zone=min(float(of_existing), 1.0),
        )
        for site, of_new, of_existing in rows
    ]


def site_item(site: Site, images: dict[uuid.UUID, Media]) -> SiteItem:
    return SiteItem(
        id=site.id, name=site.name, kind=site.kind, media=media_read(images.get(site.id))
    )


def suggest_sites(
    db: Session, *, lat: float | None, lng: float | None, margin_m: float, q: str | None
) -> list[SiteSuggestionRead]:
    """Sites a point may link to, nearest first."""
    if (lat is None) != (lng is None):
        raise InvalidCoordinatesError("Send both lat and lng, or neither")
    point: ColumnElement[Any] | None = None
    if lat is not None and lng is not None:
        validate_coordinates(lat, lng)
        point = cast(func.ST_SetSRID(func.ST_MakePoint(lng, lat), 4326), Geography)
    if point is None and not q:
        return []
    current = zones_at(None)
    criteria: list[ColumnElement[bool]] = [*visible_sites()]
    distance: ColumnElement[Any] = null()
    order: list[Any] = [Site.name, Site.id]
    if point is not None:
        zone = cast(current.c.zone, Geography)
        distance = func.ST_Distance(zone, point)
        order.insert(0, distance.asc())
        if not q:
            criteria.append(func.ST_DWithin(zone, point, margin_m))
    if q:
        criteria.append(Site.name.icontains(q, autoescape=True))
    rows = (
        db.query(Site, distance)
        .join(current, current.c.site_id == Site.id)
        .filter(*criteria)
        .order_by(*order)
        .limit(SUGGESTIONS_LIMIT)
        .all()
    )
    images = site_images(db, [site.id for site, _ in rows])
    return [
        SiteSuggestionRead(
            **site_item(site, images).model_dump(),
            distance_m=None if dist is None else float(dist),
        )
        for site, dist in rows
    ]


def get_version(db: Session, *, site_id: uuid.UUID, version_no: int) -> SiteVersion:
    """One superseded version by its number; the live number is not one."""
    row = versions.get_version(db, SiteVersion, site_id, version_no)
    if row is None:
        raise SiteVersionNotFoundError("Version not found")
    return row


def _contour_order(contour: SiteContourRead) -> tuple[datetime, datetime, uuid.UUID]:
    return contour.captured_at, contour.created_at, contour.id


def build_version_reads(db: Session, rows: Sequence[SiteVersion]) -> list[SiteVersionRead]:
    """Build version read models for superseded site snapshots."""
    snapshots = [SiteSnapshot.model_validate(row.snapshot) for row in rows]
    source_ids = {source.id for snapshot in snapshots for source in snapshot.sources}
    contour_ids = {
        source.contour_id
        for snapshot in snapshots
        for source in snapshot.sources
        if source.contour_id
    }
    sources = (
        {read.id: read for read in site_sources(db, Source.id.in_(source_ids))}
        if source_ids
        else {}
    )
    contours = (
        {read.id: read for read in _contours(db, SiteContour.id.in_(contour_ids))}
        if contour_ids
        else {}
    )
    reads: list[SiteVersionRead] = []
    for row, snapshot in zip(rows, snapshots, strict=True):
        version_sources = [sources[source.id] for source in snapshot.sources]
        version_contours = sorted(
            (contours[source.contour_id] for source in snapshot.sources if source.contour_id),
            key=_contour_order,
        )
        current = version_contours[-1]
        centroid = Polygon(current.zone.coordinates[0], current.zone.coordinates[1:]).centroid
        last = max(version_sources, key=lambda source: (source.captured_at, source.created_at))
        assert last.captured_at is not None  # ck_sources_site_capture
        reads.append(
            SiteVersionRead(
                id=row.id,
                version_no=row.version_no,
                edited_by=_actor(row.edited_by),
                created_at=row.created_at,
                note=row.note,
                name=snapshot.name,
                kind=snapshot.kind,
                zone=current.zone,
                centroid=CoordsRead(lat=centroid.y, lng=centroid.x),
                contour_id=current.id,
                last_source=SiteLastSourceRead(
                    id=last.id,
                    captured_at=last.captured_at,
                    provider=ImageryProviderRef(id=last.provider.id, name=last.provider.name)
                    if last.provider
                    else None,
                ),
                sources=version_sources,
                contours=version_contours,
            )
        )
    return reads


def owned_site_objects(db: Session, owner_id: uuid.UUID) -> list[StoredObject]:
    """Every stored file named by sources of ``owner_id``'s sites, for account erasure."""
    rows = (
        db.query(Media)
        .join(Source, Source.id == Media.source_id)
        .join(Site, Site.id == Source.site_id)
        .filter(Site.owner_id == owner_id)
        .all()
    )
    return media_objects(rows)
