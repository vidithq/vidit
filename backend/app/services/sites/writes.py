"""Site writes: create site, file/remove sources, save versioned contour/record edits."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session, joinedload

from app.models.event import Event
from app.models.media import Media
from app.models.site import EventSiteLink, Site, SiteContour, SiteVersion
from app.models.source import EventSource, Source
from app.models.upload import Upload
from app.models.user import User
from app.schemas.site import (
    SiteCreate,
    SiteOverlapRead,
    SiteSnapshot,
    SiteSnapshotSource,
    SiteSourceCreate,
    SiteSourceFiledRead,
    SiteVersionCreate,
)
from app.services import uploads
from app.services.event_filters import site_linkable_events
from app.services.events.errors import (
    NothingChangedError,
    SourceMediaNotFoundError,
    VersionMismatchError,
)
from app.services.events.sources import file_source
from app.services.imagery import LinkCheck, can_reopen, image_provider
from app.services.row_locks import lock_row
from app.services.versions import MAX_VERSIONS_PER_EVENT, VersionLimitError

from .errors import (
    ImageryNotReopenableError,
    NotSiteOwnerError,
    NotSourceAuthorError,
    SiteContourRequiredError,
    SiteNotFoundError,
    SiteSourceNotFoundError,
    SourceCarriesContourError,
)
from .links import links_change, lock_own_events, own_links, set_links
from .reads import (
    SITE_SOURCE_ORDER,
    captured_date,
    find_overlaps,
    link_urls,
    live_contours,
    live_sources,
    site_sources,
    visible_sites,
    zone_shape,
)


def _require_site_owner(site: Site, user: User) -> None:
    if site.owner_id != user.id:
        raise NotSiteOwnerError("Only the site's owner can make this change")


def _lock_visible_site(db: Session, site_id: uuid.UUID) -> Site:
    locked = lock_row(db, Site, Site.id == site_id, *visible_sites()).first()
    if locked is None:
        raise SiteNotFoundError("Site not found")
    return locked


def _snapshot(db: Session, site: Site) -> SiteSnapshot:
    """The live state of ``site``: its record and its live sources, each with its live contour."""
    rows = (
        db.query(Source.id, SiteContour.id)
        .outerjoin(SiteContour, (SiteContour.source_id == Source.id) & live_contours())
        .filter(Source.site_id == site.id, *live_sources())
        .order_by(*SITE_SOURCE_ORDER)
        .all()
    )
    return SiteSnapshot(
        name=site.name,
        kind=site.kind,
        sources=[
            SiteSnapshotSource(id=source_id, contour_id=contour_id)
            for source_id, contour_id in rows
        ],
    )


def _file_version(db: Session, *, site: Site, editor: User, note: str | None = None) -> None:
    """File the live state of ``site`` before any write to the state."""
    if site.version_no >= MAX_VERSIONS_PER_EVENT:
        raise VersionLimitError(
            f"This site has reached {MAX_VERSIONS_PER_EVENT} versions and can no longer be edited."
        )
    db.add(
        SiteVersion(
            site_id=site.id,
            version_no=site.version_no,
            edited_by_id=editor.id,
            note=note,
            snapshot=_snapshot(db, site).model_dump(mode="json"),
        )
    )
    site.version_no += 1


def _event_file(db: Session, media_id: uuid.UUID) -> Media:
    """The file of a non-graphic satellite source of a published, visible event."""
    media = (
        db.query(Media)
        .join(Source, Source.id == Media.source_id)
        .join(EventSource, EventSource.source_id == Source.id)
        .join(Event, Event.id == EventSource.event_id)
        .filter(
            Media.id == media_id,
            Source.capture_device == "satellite",
            Source.is_graphic.is_(False),
            site_linkable_events(),
        )
        .first()
    )
    if media is None:
        raise SourceMediaNotFoundError(f"A source names a file that does not exist: {media_id}")
    return media


def _stage_site_source(
    db: Session,
    *,
    site_id: uuid.UUID,
    author: User,
    body: SiteSourceCreate,
    staged_uploads: dict[uuid.UUID, Upload] | None = None,
) -> Source:
    """Stage one site source, refused when no link reopens it. Flushed, not committed."""
    source = file_source(
        db,
        source=Source(
            site_id=site_id,
            author_id=author.id,
            title=body.title,
            capture_device="satellite",
            captured_at=body.captured_at,
            note=body.note,
        ),
        links=body.links,
        uploader=author,
        upload_id=body.upload_id,
        copy_of=_event_file(db, body.media_id) if body.media_id else None,
        staged_uploads=staged_uploads,
    )
    checks = [LinkCheck(link.url, archived=link.snapshot_url is not None) for link in source.links]
    if not can_reopen(checks):
        raise ImageryNotReopenableError(
            "No link lets a reader reopen this source. Link a permalink from an accepted imagery "
            "provider, or archive the publication that shows the source."
        )
    db.flush()
    return source


def _duplicates(db: Session, source: Source) -> list[uuid.UUID]:
    provider = image_provider([link.url for link in source.links])
    if provider is None or source.captured_at is None:
        return []
    candidates = (
        db.query(Source.id)
        .filter(
            Source.site_id == source.site_id,
            Source.removed_at.is_(None),
            Source.id != source.id,
            captured_date() == source.captured_at.astimezone(UTC).date(),
        )
        .all()
    )
    urls = link_urls(db, [row.id for row in candidates])
    return [
        row.id
        for row in candidates
        if (other := image_provider(urls[row.id])) is not None and other.id == provider.id
    ]


def _live_sources_by_id(db: Session, site_id: uuid.UUID) -> dict[uuid.UUID, Source]:
    return {
        row.id: row for row in db.query(Source).filter(Source.site_id == site_id, *live_sources())
    }


def _live_source(sources: dict[uuid.UUID, Source], source_id: uuid.UUID) -> Source:
    source = sources.get(source_id)
    if source is None:
        raise SiteSourceNotFoundError(f"The source {source_id} is not one of this site's sources")
    return source


def _require_source_author(source: Source, user: User) -> None:
    if source.author_id != user.id:
        raise NotSourceAuthorError("Only the analyst who filed a source removes it")


def _assert_source_detaches_safely(carries_contour: bool, message: str) -> None:
    if carries_contour:
        raise SourceCarriesContourError(message)


def _reload_site(db: Session, site_id: uuid.UUID) -> Site:
    return db.query(Site).options(joinedload(Site.owner)).filter(Site.id == site_id).one()


def create_site(
    db: Session, *, owner: User, body: SiteCreate
) -> tuple[Site, list[SiteOverlapRead]]:
    """Write a site at version 1, its first source, contour, and owner's linked events."""
    overlaps = find_overlaps(db, body.contour)
    lock_own_events(db, user=owner, links=body.event_links)
    site = Site(owner_id=owner.id, name=body.name, kind=body.kind)
    db.add(site)
    db.flush()
    site_id = site.id
    source = _stage_site_source(db, site_id=site_id, author=owner, body=body.source)
    db.add(
        SiteContour(
            site_id=site_id,
            source_id=source.id,
            author_id=owner.id,
            zone=zone_shape(db, body.contour),
        )
    )
    set_links(db, site_id=site_id, current={}, links=body.event_links)
    db.commit()
    return _reload_site(db, site_id), overlaps


def file_site_source(
    db: Session, *, site_id: uuid.UUID, author: User, body: SiteSourceCreate
) -> SiteSourceFiledRead:
    """File one source on ``site_id``, filing a version. Any signed-in analyst may."""
    locked = _lock_visible_site(db, site_id)
    _file_version(db, site=locked, editor=author)
    source = _stage_site_source(db, site_id=locked.id, author=author, body=body)
    source_id = source.id
    duplicates = _duplicates(db, source)
    db.commit()
    (read,) = site_sources(db, Source.id == source_id)
    return SiteSourceFiledRead(**read.model_dump(), duplicate_source_ids=duplicates)


def remove_site_source(
    db: Session, *, site_id: uuid.UUID, user: User, source_id: uuid.UUID
) -> None:
    """Remove the caller's source from ``site_id``'s live state, filing a version."""
    locked = _lock_visible_site(db, site_id)
    sources = _live_sources_by_id(db, locked.id)
    source = _live_source(sources, source_id)
    _require_source_author(source, user)
    carries_contour = (
        db.query(SiteContour.id).filter(SiteContour.source_id == source.id, live_contours()).first()
        is not None
    )
    _assert_source_detaches_safely(
        carries_contour,
        "This source carries a contour: the site's owner redraws it on another source first",
    )
    _file_version(db, site=locked, editor=user)
    source.removed_at = datetime.now(UTC)
    db.commit()


def publish_version(
    db: Session, *, site_id: uuid.UUID, user: User, body: SiteVersionCreate
) -> Site:
    """Apply the owner's edit in one transaction: record, sources, contours, and event links."""
    locked = _lock_visible_site(db, site_id)
    _require_site_owner(locked, user)
    if body.version_no != locked.version_no:
        raise VersionMismatchError(
            f"This site is at version {locked.version_no}; reload it before saving"
        )
    sources = _live_sources_by_id(db, locked.id)
    contours = {
        row.source_id: row
        for row in db.query(SiteContour).filter(SiteContour.site_id == locked.id, live_contours())
    }
    removed = [_live_source(sources, source_id) for source_id in body.removed_source_ids]
    for source in removed:
        _require_source_author(source, user)
    changes = {change.target: change for change in body.contours}
    for change in body.contours:
        if change.source_id is not None:
            _live_source(sources, change.source_id)
    for source in removed:
        pending = changes.get(source.id)
        _assert_source_detaches_safely(
            (source.id in contours and pending is None)
            or (pending is not None and pending.zone is not None),
            "A source is removed once it carries no contour: redraw it on another one first",
        )
    kept = {source_id for source_id in contours if source_id not in changes}
    drawn = [key for key, change in changes.items() if change.zone is not None]
    if not kept and not drawn:
        raise SiteContourRequiredError("A site keeps at least one source with a contour")
    shapes = {
        key: zone_shape(db, change.zone)
        for key, change in changes.items()
        if change.zone is not None
    }
    effective = [
        key for key, change in changes.items() if change.zone is not None or key in contours
    ]

    current_links: dict[uuid.UUID, EventSiteLink] = {}
    if body.event_links is not None:
        lock_own_events(db, user=user, links=body.event_links)
        current_links = own_links(db, site_id=locked.id, user=user)
    links_move = body.event_links is not None and links_change(current_links, body.event_links)
    record_moves = (body.name, body.kind) != (locked.name, locked.kind)
    state_moves = record_moves or bool(removed or effective or body.added_sources)
    if not state_moves and not links_move:
        raise NothingChangedError(f"Nothing changed since version {locked.version_no}.")

    # Batch-lock all upload rows in id order to prevent AB-BA deadlocks across concurrent writes.
    upload_ids = sorted({source.upload_id for source in body.added_sources if source.upload_id})
    staged_uploads = (
        uploads.take_uploads(db, uploader=user, upload_ids=upload_ids) if upload_ids else {}
    )
    if state_moves:
        _file_version(db, site=locked, editor=user, note=body.note)
    locked.name, locked.kind = body.name, body.kind
    added = [
        _stage_site_source(
            db, site_id=locked.id, author=user, body=source, staged_uploads=staged_uploads
        )
        for source in body.added_sources
    ]
    now = datetime.now(UTC)
    for source in removed:
        source.removed_at = now
    for key in effective:
        source_id = key if isinstance(key, uuid.UUID) else added[key].id
        if source_id in contours:
            contours[source_id].superseded_at = now
    db.flush()
    for key, geometry in shapes.items():
        source_id = key if isinstance(key, uuid.UUID) else added[key].id
        db.add(
            SiteContour(site_id=locked.id, source_id=source_id, author_id=user.id, zone=geometry)
        )
    if body.event_links is not None:
        set_links(db, site_id=locked.id, current=current_links, links=body.event_links)
    db.commit()
    return _reload_site(db, site_id)
