"""The source list of an event write, the publish floor, and the wire shape of a source.

The file of a source is a staged upload (``services/uploads``) or a stored file of the same
event: the source's own is kept, another source's is copied by row onto the same stored object.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from geoalchemy2.elements import WKBElement
from sqlalchemy import delete, exists
from sqlalchemy.orm import Session, joinedload

from app.models.case import CaseSource
from app.models.event import Event
from app.models.media import Media
from app.models.source import (
    EVIDENCE_ROLES,
    MAX_LINKS_PER_SOURCE,
    MAX_SOURCES_PER_EVENT,
    ArchiveProvider,
    EventSource,
    PostedAtPrecision,
    Source,
    SourceLink,
    SourceRole,
)
from app.models.tag import Tag
from app.models.upload import Upload
from app.models.user import User
from app.schemas.source import (
    ArchivedLinkRead,
    CoordsRead,
    SourceCreate,
    SourceLinkCreate,
    SourceLinkRead,
    SourceOrigin,
    SourcePublisher,
    SourceRead,
    SourceWarning,
)
from app.services import uploads, versions
from app.services.evidence_intake import StoredObject, media_objects
from app.services.imagery import LinkCheck, source_warnings
from app.services.sanitize import safe_link_href
from app.services.source_archive import (
    SnapshotRejected,
    _normalised_target,
    same_snapshot,
    validate_snapshot,
)
from app.services.source_archive import provider_of as snapshot_provider

from .coordinates import _optional_point
from .errors import (
    InvalidSourceUrlError,
    SourceFileRequiredError,
    SourceLinkRequiredError,
    SourceMediaNotFoundError,
    SourceNotFoundError,
    SourceRequiredError,
    TooManySourceLinksError,
    TooManySourcesError,
)


@dataclass(frozen=True)
class _CleanLink:
    url: str
    posted_at: datetime | None
    posted_at_precision: PostedAtPrecision
    snapshot_url: str | None
    archive_provider: ArchiveProvider | None
    archived_at: datetime | None
    archived_at_set: bool


@dataclass(frozen=True)
class PlannedSource:
    """One posted source, checked: what it becomes and where its file comes from."""

    spec: SourceCreate
    # Blanks and repeats dropped, snapshots checked.
    links: list[_CleanLink]
    tags: list[Tag]
    capture_position: WKBElement | None
    # The stored event-source link this one updates, or None to create a new source.
    stored_link: EventSource | None
    # Where the file comes from: kept in place, a staged upload, or a copy of a stored file.
    keeps_media: bool
    upload: Upload | None
    copy_of: Media | None

    @property
    def stored(self) -> Source | None:
        return self.stored_link.source if self.stored_link is not None else None

    @property
    def has_file(self) -> bool:
        return self.keeps_media or self.upload is not None or self.copy_of is not None

    @property
    def is_graphic(self) -> bool:
        """The posted flag, ratcheted: a stored source or the copied file's source keeps it."""
        return (
            self.spec.is_graphic
            or (self.stored is not None and self.stored.is_graphic)
            or (self.copy_of is not None and self.copy_of.source.is_graphic)
        )


def _clean_links(links: list[SourceLinkCreate], *, require_link: bool = True) -> list[_CleanLink]:
    """Strip each URL, drop blanks and repeats, check each snapshot."""
    cleaned: list[_CleanLink] = []
    seen: set[str] = set()
    for link in links:
        url = link.url.strip()
        if not url or url in seen:
            continue
        # Read surfaces render the URL as an outbound link.
        if safe_link_href(url) is None:
            raise InvalidSourceUrlError(f"A source URL must be an http(s) link: {url}")
        seen.add(url)
        snapshot = (link.snapshot_url or "").strip() or None
        provider: ArchiveProvider | None = None
        if snapshot is not None:
            derived = validate_snapshot(snapshot)
            if link.archive_provider is not None and link.archive_provider != derived:
                raise SnapshotRejected(
                    "snapshot_provider_not_allowed",
                    f"That archive link belongs to {derived}, not {link.archive_provider}.",
                )
            provider = derived
        cleaned.append(
            _CleanLink(
                url=url,
                posted_at=link.posted_at,
                posted_at_precision=link.posted_at_precision,
                snapshot_url=snapshot,
                archive_provider=provider,
                archived_at=link.archived_at,
                archived_at_set="archived_at" in link.model_fields_set,
            )
        )
    if len(cleaned) > MAX_LINKS_PER_SOURCE:
        raise TooManySourceLinksError(f"A source carries at most {MAX_LINKS_PER_SOURCE} URLs")
    if require_link and not cleaned:
        raise SourceLinkRequiredError("Every source needs a URL")
    return cleaned


def plan_sources(
    db: Session, *, geo: Event | None, specs: list[SourceCreate], uploader: User
) -> list[PlannedSource]:
    """Check a posted source list before anything is written, ``geo`` being the event whose
    sources it replaces (None on a create). Locks the uploads it names."""
    if len(specs) > MAX_SOURCES_PER_EVENT:
        raise TooManySourcesError(f"An event holds at most {MAX_SOURCES_PER_EVENT} sources")
    stored_by_id = {es.source_id: es for es in geo.event_sources} if geo is not None else {}
    seen_ids: set[uuid.UUID] = set()
    for spec in specs:
        if spec.id is None:
            continue
        if spec.id not in stored_by_id or spec.id in seen_ids:
            raise SourceNotFoundError(f"No source {spec.id} on this event")
        seen_ids.add(spec.id)

    staged = uploads.take_uploads(
        db, uploader=uploader, upload_ids=[s.upload_id for s in specs if s.upload_id]
    )
    files = _readable_files(db, [s.media_id for s in specs if s.media_id], geo=geo)
    tag_ids = {tag_id for spec in specs for tag_id in spec.tag_ids}
    tags_by_id = (
        {tag.id: tag for tag in db.query(Tag).filter(Tag.id.in_(tag_ids)).order_by(Tag.name)}
        if tag_ids
        else {}
    )

    planned: list[PlannedSource] = []
    for spec in specs:
        stored_link = stored_by_id.get(spec.id) if spec.id is not None else None
        stored = stored_link.source if stored_link is not None else None
        keeps_media = False
        copy_of: Media | None = None
        if spec.media_id is not None:
            media = files[spec.media_id]
            keeps_media = stored is not None and media.source_id == stored.id
            copy_of = None if keeps_media else media
        upload = staged.get(spec.upload_id) if spec.upload_id else None
        cleaned_links = _clean_links(spec.links, require_link=False)
        has_file = keeps_media or upload is not None or copy_of is not None
        if (spec.links and not cleaned_links) or (not cleaned_links and not has_file):
            raise SourceLinkRequiredError("Every source needs a URL or a file")
        position = spec.capture_position
        planned.append(
            PlannedSource(
                spec=spec,
                links=cleaned_links,
                tags=[tag for tag_id, tag in tags_by_id.items() if tag_id in spec.tag_ids],
                capture_position=_optional_point(
                    position.lat if position else None,
                    position.lng if position else None,
                    field="capture_position",
                ),
                stored_link=stored_link,
                keeps_media=keeps_media,
                upload=upload,
                copy_of=copy_of,
            )
        )
    return planned


def _readable_files(
    db: Session, media_ids: list[uuid.UUID], *, geo: Event | None
) -> dict[uuid.UUID, Media]:
    """The source files the ids name, all of them files of ``geo``'s sources."""
    if not media_ids:
        return {}
    rows = (
        (
            db.query(Media)
            .join(Source, Source.id == Media.source_id)
            .join(EventSource, EventSource.source_id == Source.id)
            .options(joinedload(Media.source))
            .filter(Media.id.in_(media_ids), EventSource.event_id == geo.id)
            .all()
        )
        if geo is not None
        else []
    )
    found = {row.id: row for row in rows}
    missing = set(media_ids) - set(found)
    if missing:
        raise SourceMediaNotFoundError(
            "A source names a file that does not exist: " + ", ".join(sorted(map(str, missing)))
        )
    return found


def check_publish_floor(sources: Iterable[tuple[SourceRole | None, bool]]) -> None:
    """Hold an event to its evidence: a ``direct`` or ``indirect`` source with a file.

    Each item is ``(role, has_file)``.
    """
    evidence = [has_file for role, has_file in sources if role in EVIDENCE_ROLES]
    if not evidence:
        raise SourceRequiredError("A direct or indirect source is required")
    if not any(evidence):
        raise SourceFileRequiredError("A direct or indirect source needs its file")


def planned_floor(planned: list[PlannedSource]) -> list[tuple[SourceRole | None, bool]]:
    return [(p.spec.role, p.has_file) for p in planned]


def _link_rows(source: Source, links: list[_CleanLink]) -> list[SourceLink]:
    """The new link rows; a re-posted copy keeps the ``archived_at`` it was recorded at."""
    stored = {link.url: link for link in source.links}
    now = datetime.now(UTC)
    rows: list[SourceLink] = []
    for link in links:
        previous = stored.get(link.url)
        archived_at: datetime | None = None
        if link.snapshot_url is not None:
            if link.archived_at_set:
                archived_at = link.archived_at
            else:
                unchanged = previous is not None and same_snapshot(
                    previous.snapshot_url, link.snapshot_url
                )
                archived_at = previous.archived_at if unchanged and previous else now
        rows.append(
            SourceLink(
                url=link.url,
                posted_at=link.posted_at,
                posted_at_precision=link.posted_at_precision,
                snapshot_url=link.snapshot_url,
                archive_provider=link.archive_provider,
                archived_at=archived_at,
            )
        )
    return rows


def delete_orphan_sources(db: Session, source_ids: Iterable[uuid.UUID]) -> None:
    """Delete unreferenced non-site sources with no event or case links left."""
    ids = list(dict.fromkeys(source_ids))
    if not ids:
        return
    db.execute(
        delete(Source).where(
            Source.id.in_(ids),
            Source.site_id.is_(None),
            ~exists().where(EventSource.source_id == Source.id),
            ~exists().where(CaseSource.source_id == Source.id),
        )
    )


def _apply_osa_metadata(source: Source, spec: SourceCreate, *, creating: bool) -> None:
    fields = spec.model_fields_set
    if creating or "osa_id" in fields:
        source.osa_id = spec.osa_id
    if creating or "publisher" in fields:
        if spec.publisher is None:
            source.publisher_name = None
            source.publisher_platform = None
            source.publisher_url = None
        else:
            source.publisher_name = spec.publisher.name
            source.publisher_platform = spec.publisher.platform
            source.publisher_url = spec.publisher.url
    if creating or "license" in fields:
        source.license = spec.license
    if creating or "origin" in fields:
        if spec.origin is None:
            source.origin_tool = None
            source.origin_url = None
        else:
            source.origin_tool = spec.origin.tool
            source.origin_url = spec.origin.url


def apply_sources(
    db: Session, geo: Event, planned: list[PlannedSource]
) -> tuple[list[StoredObject], list[Source]]:
    """Write the planned list onto ``geo`` (already flushed) and return the dropped files and
    applied sources in list order.

    Stored sources the list leaves out are detached from ``geo`` and deleted if no other event
    cites them; the others are updated in place and new ones created, each at its place in the
    list. A taken upload becomes the source's ``media`` row and its staged row goes; a copied
    file becomes a new ``media`` row on the same stored object.

    Two flushes: the replaced files and links go first, since ``uq_media_source_id`` and
    ``uq_source_links_source_url`` would trip on an insert ahead of its delete. The dropped
    objects are the caller's to sweep after the commit (``evidence_intake.sweep_unreferenced``).
    """
    kept = {p.stored.id for p in planned if p.stored is not None}
    removed: list[StoredObject] = []
    dropped_source_ids: list[uuid.UUID] = []
    links_by_source: dict[int, list[SourceLink]] = {}
    with db.no_autoflush:
        for es in list(geo.event_sources):
            if es.source_id not in kept:
                dropped_source_ids.append(es.source_id)
                if es.source.media is not None:
                    removed += media_objects([es.source.media])
                geo.event_sources.remove(es)
        for index, p in enumerate(planned):
            if p.stored is None:
                continue
            links_by_source[index] = _link_rows(p.stored, p.links)
            p.stored.links.clear()
            if p.stored.media is not None and not p.keeps_media:
                removed += media_objects([p.stored.media])
                p.stored.media = None
    db.flush()
    delete_orphan_sources(db, dropped_source_ids)

    applied: list[Source] = []
    with db.no_autoflush:
        for index, p in enumerate(planned):
            es = p.stored_link
            creating = es is None
            if es is None:
                source = Source()
                db.add(source)
                es = EventSource(event=geo, source=source, role=p.spec.role, position=index)
                db.add(es)
                links_by_source[index] = _link_rows(source, p.links)
            else:
                source = es.source
                es.role = p.spec.role
                es.position = index
            applied.append(source)
            source.title = p.spec.title
            source.capture_device = p.spec.capture_device
            source.captured_at = p.spec.captured_at
            source.capture_position = p.capture_position
            source.is_graphic = p.is_graphic
            _apply_osa_metadata(source, p.spec, creating=creating)
            source.links = links_by_source[index]
            source.tags = p.tags
            if p.keeps_media and source.media is not None:
                if "media_credit" in p.spec.model_fields_set:
                    source.media.credit = p.spec.media_credit
                if "media_license" in p.spec.model_fields_set:
                    source.media.license = p.spec.media_license
            else:
                _attach_file(
                    db,
                    source,
                    upload=p.upload,
                    copy_of=p.copy_of,
                    credit=p.spec.media_credit,
                    license=p.spec.media_license,
                    credit_set="media_credit" in p.spec.model_fields_set,
                    license_set="media_license" in p.spec.model_fields_set,
                )
    db.flush()
    db.expire(geo, ["event_sources", "sources"])
    return removed, applied


def _attach_file(
    db: Session,
    source: Source,
    *,
    upload: Upload | None,
    copy_of: Media | None,
    credit: str | None = None,
    license: str | None = None,
    credit_set: bool = False,
    license_set: bool = False,
) -> None:
    """Give ``source`` its file: a taken upload, whose staged row goes, or a new row on the
    stored object of ``copy_of``."""
    origin: Upload | Media
    if upload is not None:
        origin, storage_url = upload, uploads.storage_url_of(upload)
        credit_value = credit if credit_set else None
        license_value = license if license_set else None
    elif copy_of is not None:
        origin, storage_url = copy_of, copy_of.storage_url
        credit_value = credit if credit_set else copy_of.credit
        license_value = license if license_set else copy_of.license
    else:
        return
    source.media = Media(
        storage_url=storage_url,
        kind=origin.kind,
        sha256=origin.sha256,
        original_sha256=origin.original_sha256,
        mime=origin.mime,
        credit=credit_value,
        license=license_value,
        original_filename=origin.original_filename,
    )
    if upload is not None:
        db.delete(upload)


def file_source(
    db: Session,
    *,
    source: Source,
    links: list[SourceLinkCreate],
    uploader: User,
    upload_id: uuid.UUID | None,
    copy_of: Media | None,
    credit: str | None = None,
    license: str | None = None,
    credit_set: bool = False,
    license_set: bool = False,
) -> Source:
    """Stage a new source outside an event write, such as a site source: its links and its file.
    Not committed."""
    cleaned = _clean_links(links, require_link=True)
    staged = uploads.take_uploads(
        db, uploader=uploader, upload_ids=[upload_id] if upload_id else []
    )
    source.links = _link_rows(source, cleaned)
    _attach_file(
        db,
        source,
        upload=staged.get(upload_id) if upload_id else None,
        copy_of=copy_of,
        credit=credit,
        license=license,
        credit_set=credit_set,
        license_set=license_set,
    )
    db.add(source)
    return source


def create_standalone_source(db: Session, *, spec: SourceCreate, uploader: User) -> Source:
    """Create a standalone source outside an event write (such as a collected case source).
    Staged and flushed; the caller links it to its parent and commits."""
    if spec.media_id is not None:
        raise SourceMediaNotFoundError("media_id is only supported on event writes")
    cleaned_links = _clean_links(spec.links, require_link=False)
    staged = uploads.take_uploads(
        db, uploader=uploader, upload_ids=[spec.upload_id] if spec.upload_id else []
    )
    upload = staged.get(spec.upload_id) if spec.upload_id else None
    if (spec.links and not cleaned_links) or (not cleaned_links and upload is None):
        raise SourceLinkRequiredError("Every source needs a URL or a file")
    tags = (
        db.query(Tag).filter(Tag.id.in_(spec.tag_ids)).order_by(Tag.name).all()
        if spec.tag_ids
        else []
    )
    position = spec.capture_position
    source = Source(
        title=spec.title,
        capture_device=spec.capture_device,
        captured_at=spec.captured_at,
        capture_position=_optional_point(
            position.lat if position else None,
            position.lng if position else None,
            field="capture_position",
        ),
        is_graphic=spec.is_graphic,
    )
    _apply_osa_metadata(source, spec, creating=True)
    source.links = _link_rows(source, cleaned_links)
    source.tags = tags
    _attach_file(
        db,
        source,
        upload=upload,
        copy_of=None,
        credit=spec.media_credit,
        license=spec.media_license,
        credit_set="media_credit" in spec.model_fields_set,
        license_set="media_license" in spec.model_fields_set,
    )
    db.add(source)
    db.flush()
    return source


def _instant(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def _comparable_link(
    url: str,
    posted_at: datetime | None,
    posted_at_precision: PostedAtPrecision,
    snapshot: str | None,
    *,
    archives: bool,
) -> list[Any]:
    entry: list[Any] = [url, _instant(posted_at), posted_at_precision]
    if archives:
        entry.append(_normalised_target(snapshot) if snapshot else None)
    return entry


def _publisher_tuple(source: Source) -> list[str | None] | None:
    if source.publisher_name is None:
        return None
    return [source.publisher_name, source.publisher_platform, source.publisher_url]


def _origin_tuple(source: Source) -> list[str | None] | None:
    if source.origin_tool is None:
        return None
    return [source.origin_tool, source.origin_url]


def comparable(
    sources: Iterable[EventSource] | Iterable[PlannedSource], *, archives: bool
) -> list[str]:
    """A source list as the value the no-change check compares, in list order: a move is a change.

    Stored event-source links and a planned list fold to the same shape: the editable fields,
    the links (with their snapshot when ``archives``) and tag ids, and the file as the stored URL
    it names (an upload has none yet, so it always reads as a change).
    """
    entries: list[str] = []
    for item in sources:
        if isinstance(item, PlannedSource):
            spec = item.spec
            stored = item.stored
            fields_set = spec.model_fields_set
            position = spec.capture_position
            point = [position.lat, position.lng] if position else None
            osa_id = (
                str(spec.osa_id)
                if "osa_id" in fields_set and spec.osa_id is not None
                else (
                    None
                    if "osa_id" in fields_set
                    else (str(stored.osa_id) if stored and stored.osa_id else None)
                )
            )
            publisher = (
                (
                    [spec.publisher.name, spec.publisher.platform, spec.publisher.url]
                    if spec.publisher is not None
                    else None
                )
                if "publisher" in fields_set
                else (_publisher_tuple(stored) if stored is not None else None)
            )
            source_license = (
                spec.license
                if "license" in fields_set
                else (stored.license if stored is not None else None)
            )
            origin = (
                ([spec.origin.tool, spec.origin.url] if spec.origin is not None else None)
                if "origin" in fields_set
                else (_origin_tuple(stored) if stored is not None else None)
            )
            if item.keeps_media and stored is not None and stored.media is not None:
                file: str | None = stored.media.storage_url
                media_credit = (
                    spec.media_credit if "media_credit" in fields_set else stored.media.credit
                )
                media_license = (
                    spec.media_license if "media_license" in fields_set else stored.media.license
                )
            elif item.copy_of is not None:
                file = item.copy_of.storage_url
                media_credit = (
                    spec.media_credit if "media_credit" in fields_set else item.copy_of.credit
                )
                media_license = (
                    spec.media_license if "media_license" in fields_set else item.copy_of.license
                )
            elif item.upload is not None:
                file = f"upload:{item.upload.id}"
                media_credit = spec.media_credit
                media_license = spec.media_license
            else:
                file = None
                media_credit = None
                media_license = None
            value = {
                "osa_id": osa_id,
                "title": spec.title,
                "role": spec.role,
                "capture_device": spec.capture_device,
                "captured_at": _instant(spec.captured_at),
                "capture_position": point,
                "is_graphic": item.is_graphic,
                "publisher": publisher,
                "license": source_license,
                "origin": origin,
                "links": sorted(
                    _comparable_link(
                        link.url,
                        link.posted_at,
                        link.posted_at_precision,
                        link.snapshot_url,
                        archives=archives,
                    )
                    for link in item.links
                ),
                "tags": sorted(str(tag.id) for tag in item.tags),
                "file": file,
                "media_credit": media_credit,
                "media_license": media_license,
            }
        else:
            source = item.source
            shape = versions.point_shape(source.capture_position)
            point = [shape["lat"], shape["lng"]] if shape else None
            file = source.media.storage_url if source.media is not None else None
            media_credit = source.media.credit if source.media is not None else None
            media_license = source.media.license if source.media is not None else None
            value = {
                "osa_id": str(source.osa_id) if source.osa_id is not None else None,
                "title": source.title,
                "role": item.role,
                "capture_device": source.capture_device,
                "captured_at": _instant(source.captured_at),
                "capture_position": point,
                "is_graphic": source.is_graphic,
                "publisher": _publisher_tuple(source),
                "license": source.license,
                "origin": _origin_tuple(source),
                "links": sorted(
                    _comparable_link(
                        link.url,
                        link.posted_at,
                        link.posted_at_precision,
                        link.snapshot_url,
                        archives=archives,
                    )
                    for link in source.links
                ),
                "tags": sorted(str(tag.id) for tag in source.tags),
                "file": file,
                "media_credit": media_credit,
                "media_license": media_license,
            }
        entries.append(json.dumps(value, sort_keys=True, default=str))
    return entries


def build_source_read(source: Source, *, role: SourceRole | None = None) -> SourceRead:
    """One source's wire shape; the caller loads its links, tags and media (``SOURCE_LOAD``)."""
    point = versions.point_shape(source.capture_position)
    links: list[SourceLinkRead] = []
    for link in source.links:
        provider = link.archive_provider or (
            snapshot_provider(link.snapshot_url) if link.snapshot_url else None
        )
        archived = (
            ArchivedLinkRead(url=link.snapshot_url, provider=provider, archived_at=link.archived_at)
            if link.snapshot_url and provider is not None
            else None
        )
        links.append(
            SourceLinkRead(
                url=link.url,
                posted_at=link.posted_at,
                posted_at_precision=link.posted_at_precision,
                archived=archived,
            )
        )
    publisher = (
        SourcePublisher(
            name=source.publisher_name,
            platform=source.publisher_platform,
            url=source.publisher_url,
        )
        if source.publisher_name is not None
        else None
    )
    origin = (
        SourceOrigin(tool=source.origin_tool, url=source.origin_url)
        if source.origin_tool is not None
        else None
    )
    return SourceRead(
        id=source.id,
        osa_id=source.osa_id,
        title=source.title,
        role=role,
        capture_device=source.capture_device,
        captured_at=source.captured_at,
        capture_position=CoordsRead(**point) if point is not None else None,
        is_graphic=source.is_graphic,
        publisher=publisher,
        license=source.license,
        origin=origin,
        links=links,
        tags=source.tags,
        media=source.media,
        warnings=warning_reads(
            source.capture_device,
            source.captured_at,
            [LinkCheck(link.url, archived=link.snapshot_url is not None) for link in source.links],
        ),
    )


def warning_reads(
    capture_device: str | None, captured_at: datetime | None, links: list[LinkCheck]
) -> list[SourceWarning]:
    """The imagery warnings of a source, stored or as the form holds it."""
    return [
        SourceWarning.model_validate(w) for w in source_warnings(capture_device, captured_at, links)
    ]
