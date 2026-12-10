"""The source list of an event write, the publish floor, the versions of a source, and the wire
shape of a source.

The file of a source is a staged upload (``services/uploads``) or a stored file of the same
event: the source's own is kept, another source's is copied by row onto the same stored object.

Only the owner of a source writes its content. An event cites another analyst's source as it
stands, and a write that changes it is refused.

A source's row is its head and holds the latest content. Machine-created draft sources start
at version 0; human-created and validated sources start at version 1. Every write that changes
the content of a head runs between :func:`read_content` and :func:`keep_cited_version`, which
files the previous content as a superseded version (``Source.head_id``) when the head is at
version 1 or higher or a published event cites it.
"""

from __future__ import annotations

import copy
import json
import uuid
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Literal

from geoalchemy2.elements import WKBElement
from sqlalchemy import ColumnElement, delete, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload
from sqlalchemy.orm.attributes import flag_modified

from app.core.urls import safe_link_href
from app.database import integrity_error_constraint
from app.errors import EventNotFoundError, NotAuthorizedError
from app.models.case import Case, CaseSource
from app.models.event import STATUS_GEOLOCATED, Event
from app.models.media import Media, MediaKind
from app.models.source import (
    EVIDENCE_ROLES,
    MAX_LINKS_PER_SOURCE,
    MAX_SOURCES_PER_EVENT,
    ArchiveProvider,
    CaptureDevice,
    EventSource,
    PostedAtPrecision,
    Source,
    SourceLink,
    SourceRole,
)
from app.models.tag import Tag
from app.models.upload import Upload
from app.models.user import User
from app.schemas.case import CaseRead
from app.schemas.event import (
    EventCloseKeptSourceRead,
    EventClosePreviewRead,
    EventCloseSourceRead,
    EventList,
)
from app.schemas.source import (
    ArchivedLinkRead,
    CoordsRead,
    SourceCreate,
    SourceLinkCreate,
    SourceLinkRead,
    SourceRead,
    SourceWarning,
)
from app.services import notifications, uploads, versions
from app.services.case_reads import build_case_reads, version_ids, visible_source_predicate
from app.services.event_filters import visible_events
from app.services.evidence_intake import StoredObject, media_objects
from app.services.imagery import LinkCheck, source_warnings
from app.services.row_locks import lock_row
from app.services.sanitize import extract_image_srcs
from app.services.source_archive import (
    SnapshotRejected,
    _normalised_target,
    same_snapshot,
    validate_snapshot,
)
from app.services.source_archive import provider_of as snapshot_provider

from .coordinates import _optional_point
from .errors import (
    EventStateError,
    InvalidSourceUrlError,
    SourceFileRequiredError,
    SourceLinkRequiredError,
    SourceMediaNotFoundError,
    SourceNotFoundError,
    SourceRequiredError,
    SourceVersionNotCitedError,
    SourceVersionSupersededError,
    TooManySourceLinksError,
    TooManySourcesError,
    VersionNoteRequiredError,
)

# Relations loaded on every ``Source`` when serving or duplicating source details.
SOURCE_RELATIONS = (
    selectinload(Source.links),
    selectinload(Source.tags),
    selectinload(Source.media),
    selectinload(Source.head),
    selectinload(Source.owner),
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
class StoredFile:
    """The file of a source as plain values, readable after its ``media`` row is gone."""

    storage_url: str
    kind: MediaKind
    sha256: str
    original_sha256: str | None
    mime: str | None
    original_filename: str | None


@dataclass(frozen=True)
class SourceContent:
    """What one version of a source holds, read off its row. Two reads of one row compare equal
    exactly when no write changed its content between them.

    The graphic flag and the takedown are absent: both apply to every version of a source.
    Mirrored by frontend ``StandaloneSourceForm.tsx::changesContent``; change both."""

    title: str
    capture_device: CaptureDevice | None
    captured_at: datetime | None
    capture_position: tuple[float, float] | None
    osa_extensions: dict[str, Any] | None
    links: frozenset[_CleanLink]
    tags: tuple[Tag, ...]
    file: StoredFile | None
    # The links in the order the source shows them, which a rewrite of the same links may move.
    shown_links: tuple[_CleanLink, ...] = field(compare=False)
    updated_at: datetime = field(compare=False)


@dataclass(frozen=True)
class PlannedSource:
    """One posted source, checked: what it becomes and where its file comes from."""

    spec: SourceCreate
    title: str
    capture_device: CaptureDevice | None
    captured_at: datetime | None
    capture_position_coords: tuple[float, float] | None
    # Blanks and repeats dropped, snapshots checked.
    links: list[_CleanLink]
    tags: list[Tag]
    capture_position: WKBElement | None
    # The stored event-source link this one updates, or None to create or attach a source.
    stored_link: EventSource | None
    # An existing source referenced by ``spec.source_id``, or None.
    attached: Source | None
    # Where the file comes from: kept in place, a staged upload, or a copy of a stored file.
    keeps_media: bool
    upload: Upload | None
    copy_of: Media | None

    @property
    def stored(self) -> Source | None:
        return self.stored_link.source if self.stored_link is not None else None

    @property
    def origin(self) -> Source | None:
        return self.stored if self.stored is not None else self.attached

    @property
    def has_file(self) -> bool:
        return self.keeps_media or self.upload is not None or self.copy_of is not None

    @property
    def is_graphic(self) -> bool:
        """The posted flag, ratcheted: a stored, attached, or copied file's source keeps it."""
        return (
            self.spec.is_graphic
            or (self.stored is not None and self.stored.is_graphic)
            or (self.attached is not None and self.attached.is_graphic)
            or (self.copy_of is not None and self.copy_of.source.is_graphic)
        )


_CITATION_SOURCE_KEYS = ("event_sources_source_id_fkey", "case_sources_source_id_fkey")


@contextmanager
def cited_sources_still_exist() -> Iterator[None]:
    """Answer ``source_not_found`` for a flush that cites a source its owner deleted after
    :func:`resolve_attachable_sources` read it."""
    try:
        yield
    except IntegrityError as exc:
        if integrity_error_constraint(exc, _CITATION_SOURCE_KEYS) in _CITATION_SOURCE_KEYS:
            raise SourceNotFoundError("A source this write cites was deleted") from exc
        raise


def resolve_attachable_sources(
    db: Session, *, source_ids: Sequence[uuid.UUID], user: User
) -> dict[uuid.UUID, Source]:
    """Load non-site, live, unhidden heads visible to ``user``, raising on any missing id."""
    unique_ids = list(dict.fromkeys(source_ids))
    if not unique_ids:
        return {}
    rows = (
        db.query(Source)
        .options(*SOURCE_RELATIONS)
        .filter(
            Source.id.in_(unique_ids),
            Source.site_id.is_(None),
            Source.head_id.is_(None),
            Source.deleted_at.is_(None),
            Source.hidden_at.is_(None),
            Source.owner.has(User.deleted_at.is_(None)),
            visible_source_predicate(user),
        )
        .all()
    )
    by_id = {row.id: row for row in rows}
    for source_id in unique_ids:
        if source_id not in by_id:
            raise SourceNotFoundError(f"Source {source_id} not found")
    return by_id


def read_content(source: Source) -> SourceContent:
    """The content ``source`` holds now. Read it before a write, for :func:`keep_cited_version`."""
    shape = versions.point_shape(source.capture_position)
    media = source.media
    shown_links = tuple(_clean_links_from_stored(source.links))
    return SourceContent(
        title=source.title,
        capture_device=source.capture_device,
        captured_at=source.captured_at,
        capture_position=(shape["lat"], shape["lng"]) if shape is not None else None,
        # An import writes ``{}`` where a form leaves ``None``: both hold no extension.
        osa_extensions=copy.deepcopy(source.osa_extensions) or None,
        links=frozenset(shown_links),
        tags=tuple(sorted(source.tags, key=lambda tag: str(tag.id))),
        file=(
            StoredFile(
                storage_url=media.storage_url,
                kind=media.kind,
                sha256=media.sha256,
                original_sha256=media.original_sha256,
                mime=media.mime,
                original_filename=media.original_filename,
            )
            if media is not None
            else None
        ),
        shown_links=shown_links,
        updated_at=source.updated_at,
    )


def _row_from_content(db: Session, content: SourceContent, **columns: Any) -> Source:
    """Stage a new source row holding ``content``, its file a new row on the same stored object."""
    lat, lng = content.capture_position or (None, None)
    row = Source(
        title=content.title,
        capture_device=content.capture_device,
        captured_at=content.captured_at,
        capture_position=_optional_point(lat, lng, field="capture_position"),
        osa_extensions=copy.deepcopy(content.osa_extensions),
        **columns,
    )
    db.add(row)
    row.links = _link_rows(row, list(content.shown_links))
    # ``Source.links`` orders links posted and created together by id.
    created_at = datetime.now(UTC)
    for link, link_id in zip(row.links, sorted(uuid.uuid4() for _ in row.links), strict=True):
        link.id, link.created_at = link_id, created_at
    row.tags = list(content.tags)
    _attach_file(db, row, upload=None, copy_of=content.file)
    return row


def duplicate_row(db: Session, version: Source, **columns: Any) -> Source:
    """Stage a duplicate of ``version``: a new head holding its content, its file a new row on
    the same stored object, with its graphic flag and takedown, and ``duplicated_from_source_id``
    naming the head of ``version``. ``columns`` set the owner and the rest."""
    return _row_from_content(
        db,
        read_content(version),
        duplicated_from_source_id=version.head_id or version.id,
        is_graphic=version.is_graphic,
        hidden_at=version.hidden_at,
        **columns,
    )


def hand_over_citations(db: Session, head_ids: Collection[uuid.UUID]) -> None:
    """Before the heads ``head_ids`` names are deleted, give each analyst other than the owner
    whose event or case cites a version of one a duplicate of that version they own, and move
    those citations onto it with their role, position, and case fields. Each event cites the
    same content as before, so no event version is filed.

    Locks the heads, then the citing events and cases without waiting: a write holds its event
    or case before the source, so a busy one answers ``409 lock_timeout``.
    """
    if not head_ids:
        return
    for head in lock_row(db, Source, Source.id.in_(list(head_ids))).order_by(Source.id):
        if head.owner_id is not None:
            _hand_over_head(db, head, head.owner_id)


def _hand_over_head(db: Session, head: Source, owner_id: uuid.UUID) -> None:
    lineage = {row.id: row for row in source_versions(db, head)}
    events = (
        lock_row(
            db,
            Event,
            Event.id.in_(
                select(EventSource.event_id).where(EventSource.source_id.in_(list(lineage)))
            ),
            Event.owner_id != owner_id,
            nowait=True,
        )
        .order_by(Event.id)
        .all()
    )
    cases = (
        lock_row(
            db,
            Case,
            Case.id.in_(select(CaseSource.case_id).where(CaseSource.source_id.in_(list(lineage)))),
            Case.owner_id != owner_id,
            nowait=True,
        )
        .order_by(Case.id)
        .all()
    )
    if not events and not cases:
        return
    event_owners = {event.id: event.owner_id for event in events}
    case_owners = {case.id: case.owner_id for case in cases}
    duplicates: dict[tuple[uuid.UUID, uuid.UUID], Source] = {}

    def duplicate_for(citer_id: uuid.UUID, version_id: uuid.UUID) -> Source:
        key = (citer_id, version_id)
        if key not in duplicates:
            duplicates[key] = duplicate_row(
                db,
                lineage[version_id],
                id=uuid.uuid4(),
                owner_id=citer_id,
            )
        return duplicates[key]

    with db.no_autoflush:
        for link in db.query(EventSource).filter(
            EventSource.source_id.in_(list(lineage)),
            EventSource.event_id.in_(list(event_owners)),
        ):
            duplicate = duplicate_for(event_owners[link.event_id], link.source_id)
            db.add(
                EventSource(
                    event_id=link.event_id,
                    source_id=duplicate.id,
                    role=link.role,
                    position=link.position,
                )
            )
            db.delete(link)
        for case_link in db.query(CaseSource).filter(
            CaseSource.source_id.in_(list(lineage)),
            CaseSource.case_id.in_(list(case_owners)),
        ):
            duplicate = duplicate_for(case_owners[case_link.case_id], case_link.source_id)
            db.add(
                CaseSource(
                    case_id=case_link.case_id,
                    source_id=duplicate.id,
                    position=case_link.position,
                    added_at=case_link.added_at,
                    osa_extensions=case_link.osa_extensions,
                )
            )
            db.delete(case_link)
    db.flush()
    for row in lineage.values():
        db.expire(row, ["event_sources", "events", "case_sources", "cases"])
    for event in events:
        db.expire(event, ["event_sources", "sources"])
    for case in cases:
        db.expire(case, ["case_sources", "sources"])


def source_versions(db: Session, source: Source, *, with_content: bool = False) -> list[Source]:
    """Every version of ``source``: its head and the superseded versions, ``source`` included."""
    head_id = source.head_id or source.id
    query = db.query(Source)
    if with_content:
        query = query.options(
            selectinload(Source.media),
            selectinload(Source.links),
            selectinload(Source.tags),
        )
    return query.filter(or_(Source.id == head_id, Source.head_id == head_id)).all()


def keep_written_at(row: Source) -> None:
    """Hold ``updated_at`` of a superseded version, the date its content was written, through a
    write that moves a flag every version shares."""
    if row.head_id is not None:
        flag_modified(row, "updated_at")


def set_graphic(db: Session, source: Source, graphic: bool) -> bool:
    """Move the graphic flag of every version of ``source``; false when none moved."""
    moved = [row for row in source_versions(db, source) if row.is_graphic != graphic]
    for row in moved:
        row.is_graphic = graphic
        keep_written_at(row)
    return bool(moved)


def _without_copies(content: SourceContent) -> SourceContent:
    """``content`` with no archived copy on its links: a save that only archives escapes the
    version ceiling (``versions.VersionLimitError``)."""
    return replace(
        content,
        links=frozenset(
            replace(
                link,
                snapshot_url=None,
                archive_provider=None,
                archived_at=None,
                archived_at_set=False,
            )
            for link in content.links
        ),
    )


def keep_cited_version(
    db: Session,
    head: Source,
    before: SourceContent,
    *,
    actor_id: uuid.UUID,
    moving_event_ids: Collection[uuid.UUID] = (),
    note: str | None = None,
) -> bool:
    """Close a write by ``actor_id`` to ``head`` that started from ``before``
    (:func:`read_content`).

    When the content changed, ``head`` moves to its next version if ``head.version_no >= 1`` or
    a published event outside ``moving_event_ids`` cites it, and ``before`` is filed as a
    superseded version that the published events citing it now point at. Otherwise the write
    edits ``head`` in place under version 0. A new version notifies the other analysts whose
    published events cite an earlier one. Returns whether a superseded version was filed.

    ``moving_event_ids`` are the events this write moves to the new content, each of which files
    its own event version. ``note`` is the version note of the new version; the superseded
    version keeps the note it had.
    """
    if read_content(head) == before:
        return False
    pinned_ids = db.scalars(
        select(EventSource.event_id)
        .join(Event, Event.id == EventSource.event_id)
        .where(
            EventSource.source_id == head.id,
            Event.version_no > 0,
            EventSource.event_id.not_in(list(moving_event_ids)),
        )
    ).all()
    if head.version_no == 0 and not pinned_ids:
        return False
    if head.version_no >= versions.MAX_VERSIONS_PER_EVENT and _without_copies(
        read_content(head)
    ) != _without_copies(before):
        raise versions.VersionLimitError(
            f"This source has reached {versions.MAX_VERSIONS_PER_EVENT} versions and can no "
            "longer be edited."
        )
    pinned: list[Event] = []
    links: list[EventSource] = []
    if pinned_ids:
        # Their own writes hold this lock while they rewrite the rows repointed below. The caller
        # holds its own event and this source already, so the lock does not wait.
        pinned = lock_row(db, Event, Event.id.in_(pinned_ids), nowait=True).all()
        links = (
            db.query(EventSource)
            .filter(EventSource.source_id == head.id, EventSource.event_id.in_(pinned_ids))
            .all()
        )
    superseded = _row_from_content(
        db,
        before,
        id=uuid.uuid4(),
        head_id=head.id,
        version_no=head.version_no,
        version_note=head.version_note,
        owner_id=head.owner_id,
        is_graphic=head.is_graphic,
        hidden_at=head.hidden_at,
        created_at=head.created_at,
        updated_at=before.updated_at,
    )
    for link in links:
        db.add(
            EventSource(
                event_id=link.event_id,
                source_id=superseded.id,
                role=link.role,
                position=link.position,
            )
        )
        db.delete(link)
    db.flush()
    db.expire(head, ["event_sources", "events"])
    for event in pinned:
        db.expire(event, ["event_sources", "sources"])
    head.version_no += 1
    head.version_note = note
    notifications.notify_source_version_published(db, head=head, actor_id=actor_id)
    return True


def publish_citing_event_versions(
    db: Session,
    updates: Sequence[tuple[Source, Sequence[uuid.UUID]]],
    *,
    note: str | None,
    user_id: uuid.UUID,
) -> int:
    """Point each event at every updated head it was asked to publish in place of the earlier
    version it cites, with the same role and position, filing one event version per event as an
    event edit does. Returns the number of events updated."""
    event_heads: dict[uuid.UUID, list[Source]] = {}
    all_heads: dict[uuid.UUID, Source] = {}
    for head, event_ids in updates:
        all_heads[head.id] = head
        for event_id in dict.fromkeys(event_ids):
            heads = event_heads.setdefault(event_id, [])
            if all(existing.id != head.id for existing in heads):
                heads.append(head)
    if not event_heads:
        return 0
    clean_note = (note or "").strip() or None
    if clean_note is None:
        raise VersionNoteRequiredError("Add a version note for the events you publish.")
    actor = db.get(User, user_id)
    assert actor is not None

    target_event_ids = list(event_heads)
    head_ids = list(all_heads)
    events = {
        event.id: event
        for event in db.query(Event).filter(Event.id.in_(target_event_ids), *visible_events())
    }
    earlier: dict[tuple[uuid.UUID, uuid.UUID], EventSource] = {
        (link.event_id, head_id): link
        for link, head_id in db.query(EventSource, Source.head_id)
        .join(Source, Source.id == EventSource.source_id)
        .filter(EventSource.event_id.in_(target_event_ids), Source.head_id.in_(head_ids))
        if head_id is not None
    }
    cites_head: set[tuple[uuid.UUID, uuid.UUID]] = {
        (row[0], row[1])
        for row in db.execute(
            select(EventSource.event_id, EventSource.source_id).where(
                EventSource.event_id.in_(target_event_ids),
                EventSource.source_id.in_(head_ids),
            )
        ).all()
    }
    for event_id, heads in event_heads.items():
        event = events.get(event_id)
        if event is None:
            raise EventNotFoundError("Event not found")
        if event.owner_id != user_id:
            raise NotAuthorizedError("Not authorized")
        if event.status != STATUS_GEOLOCATED:
            raise EventStateError("Only a published event gets a new version with the source")
        for head in heads:
            key = (event_id, head.id)
            if key not in earlier or key in cites_head:
                raise SourceVersionNotCitedError(
                    "This event cites no earlier version of this source."
                )
    for event_id, heads in event_heads.items():
        event = events[event_id]
        versions.file_version(db, geo=event, edited_by=actor, note=clean_note)
        for head in heads:
            link = earlier[(event_id, head.id)]
            db.add(
                EventSource(
                    event_id=event_id,
                    source_id=head.id,
                    role=link.role,
                    position=link.position,
                )
            )
            db.delete(link)
    db.flush()
    for head in all_heads.values():
        db.expire(head, ["event_sources", "events"])
    for event in events.values():
        db.expire(event, ["event_sources", "sources"])
    return len(event_heads)


def _clean_links_from_stored(links: Sequence[SourceLink]) -> list[_CleanLink]:
    return [
        _CleanLink(
            url=link.url,
            posted_at=link.posted_at,
            posted_at_precision=link.posted_at_precision,
            snapshot_url=link.snapshot_url,
            archive_provider=link.archive_provider,
            archived_at=link.archived_at,
            archived_at_set=True,
        )
        for link in links
    ]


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
    sources it replaces (None on a create). Locks the uploads it names.

    A stored citation of a withheld source that the list leaves out stays where it stands
    (:func:`keep_withheld`) and does not count toward ``MAX_SOURCES_PER_EVENT``."""
    if len(specs) > MAX_SOURCES_PER_EVENT:
        raise TooManySourcesError(f"An event holds at most {MAX_SOURCES_PER_EVENT} sources")
    stored_by_id = {es.source_id: es for es in geo.event_sources} if geo is not None else {}
    seen_ids: set[uuid.UUID] = set()
    attach_ids: list[uuid.UUID] = []
    for spec in specs:
        if spec.id is not None:
            if spec.id not in stored_by_id or spec.id in seen_ids:
                raise SourceNotFoundError(f"No source {spec.id} on this event")
            seen_ids.add(spec.id)
        elif spec.source_id is not None:
            if spec.source_id in seen_ids:
                raise SourceNotFoundError(f"Duplicate source {spec.source_id} on this event")
            seen_ids.add(spec.source_id)
            attach_ids.append(spec.source_id)

    attached_by_id = resolve_attachable_sources(db, source_ids=attach_ids, user=uploader)
    staged = uploads.take_uploads(
        db, uploader=uploader, upload_ids=[s.upload_id for s in specs if s.upload_id]
    )
    event_media_ids: list[uuid.UUID] = []
    for spec in specs:
        if spec.media_id is None:
            continue
        attached = attached_by_id.get(spec.source_id) if spec.source_id is not None else None
        if (
            attached is not None
            and attached.media is not None
            and spec.media_id == attached.media.id
        ):
            continue
        event_media_ids.append(spec.media_id)
    files = _readable_files(db, event_media_ids, geo=geo)
    tag_ids = {tag_id for spec in specs for tag_id in spec.tag_ids}
    tags_by_id = (
        {tag.id: tag for tag in db.query(Tag).filter(Tag.id.in_(tag_ids)).order_by(Tag.name)}
        if tag_ids
        else {}
    )

    planned: list[PlannedSource] = []
    for spec in specs:
        fields = spec.model_fields_set
        stored_link = stored_by_id.get(spec.id) if spec.id is not None else None
        stored = stored_link.source if stored_link is not None else None
        attached = attached_by_id.get(spec.source_id) if spec.source_id is not None else None
        keeps_media = False
        copy_of: Media | None = None
        media_fields_explicit = "media_id" in fields or "upload_id" in fields
        if spec.media_id is not None:
            if (
                attached is not None
                and attached.media is not None
                and spec.media_id == attached.media.id
            ):
                keeps_media = True
            else:
                media = files[spec.media_id]
                keeps_media = stored is not None and media.source_id == stored.id
                copy_of = None if keeps_media else media
        elif attached is not None and not media_fields_explicit:
            keeps_media = attached.media is not None
        upload = staged.get(spec.upload_id) if spec.upload_id else None

        if attached is not None and "links" not in fields:
            cleaned_links = _clean_links_from_stored(attached.links)
        else:
            cleaned_links = _clean_links(spec.links, require_link=False)
        has_file = keeps_media or upload is not None or copy_of is not None
        if (spec.links and not cleaned_links) or (not cleaned_links and not has_file):
            raise SourceLinkRequiredError("Every source needs a URL or a file")

        title = spec.title if ("title" in fields or attached is None) else attached.title
        capture_device = (
            spec.capture_device
            if ("capture_device" in fields or attached is None)
            else attached.capture_device
        )
        captured_at = (
            spec.captured_at
            if ("captured_at" in fields or attached is None)
            else attached.captured_at
        )
        if "capture_position" in fields or attached is None:
            position = spec.capture_position
            capture_position_coords = (position.lat, position.lng) if position else None
            capture_position = _optional_point(
                position.lat if position else None,
                position.lng if position else None,
                field="capture_position",
            )
        else:
            shape = versions.point_shape(attached.capture_position)
            capture_position_coords = (shape["lat"], shape["lng"]) if shape is not None else None
            capture_position = (
                _optional_point(shape["lat"], shape["lng"], field="capture_position")
                if shape is not None
                else None
            )
        if "tag_ids" in fields or attached is None:
            resolved_tags = [tag for tag_id, tag in tags_by_id.items() if tag_id in spec.tag_ids]
        else:
            resolved_tags = list(attached.tags)

        planned.append(
            PlannedSource(
                spec=spec,
                title=title,
                capture_device=capture_device,
                captured_at=captured_at,
                capture_position_coords=capture_position_coords,
                links=cleaned_links,
                tags=resolved_tags,
                capture_position=capture_position,
                stored_link=stored_link,
                attached=attached,
                keeps_media=keeps_media,
                upload=upload,
                copy_of=copy_of,
            )
        )
    if geo is not None:
        planned = keep_withheld(
            geo.event_sources,
            planned,
            viewer=uploader,
            posted_id=lambda p: p.spec.id,
            keep=_kept_plan,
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


def meets_publish_floor(sources: Iterable[tuple[SourceRole | None, bool]]) -> bool:
    """Whether :func:`check_publish_floor` lets ``sources`` through."""
    try:
        check_publish_floor(sources)
    except (SourceRequiredError, SourceFileRequiredError):
        return False
    return True


def is_withheld(source: Source) -> bool:
    """Whether a moderator withheld ``source``: only an admin reads it, and the publish floor of
    an event counts it for nothing."""
    return source.hidden_at is not None


def shown_event_sources(geo: Event, viewer: User | None) -> list[EventSource]:
    """The citations of ``geo`` whose source ``viewer`` reads: a withheld source only an admin
    reads."""
    if viewer is not None and viewer.is_admin:
        return list(geo.event_sources)
    return [es for es in geo.event_sources if not is_withheld(es.source)]


def keep_withheld[C: (EventSource, CaseSource), T](
    stored: Sequence[C],
    posted: Sequence[T],
    *,
    viewer: User,
    posted_id: Callable[[T], uuid.UUID | None],
    keep: Callable[[C], T],
) -> list[T]:
    """``posted`` with each citation in ``stored`` of a withheld source that it leaves out put
    back at its index in ``stored``: a caller who is not an admin does not read a withheld source,
    so the list they post leaves it out without removing it."""
    if viewer.is_admin:
        return list(posted)
    named = {posted_id(item) for item in posted}
    merged = list(posted)
    for index, citation in enumerate(stored):
        if is_withheld(citation.source) and citation.source_id not in named:
            merged.insert(index, keep(citation))
    return merged


def _kept_plan(es: EventSource) -> PlannedSource:
    source = es.source
    shape = versions.point_shape(source.capture_position)
    return PlannedSource(
        spec=SourceCreate(id=es.source_id, role=es.role),
        title=source.title,
        capture_device=source.capture_device,
        captured_at=source.captured_at,
        capture_position_coords=(shape["lat"], shape["lng"]) if shape is not None else None,
        links=_clean_links_from_stored(source.links),
        tags=list(source.tags),
        capture_position=source.capture_position,
        stored_link=es,
        attached=None,
        keeps_media=source.media is not None,
        upload=None,
        copy_of=None,
    )


def planned_floor(planned: list[PlannedSource]) -> list[tuple[SourceRole | None, bool]]:
    """The input :func:`check_publish_floor` takes for ``planned``, as a reader sees it."""
    return [
        (p.spec.role, p.has_file) for p in planned if p.origin is None or not is_withheld(p.origin)
    ]


def publish_floor_missing(
    *,
    conflicts: Iterable[Any],
    sources: Iterable[tuple[SourceRole | None, bool]],
    proof_html: str | None,
) -> list[str]:
    """Names of missing publication-floor requirements for warnings on an import."""
    missing: list[str] = []
    if not any(True for _ in conflicts):
        missing.append("conflict")
    if not meets_publish_floor(sources):
        missing.append("direct or indirect source file")
    if not proof_html or not extract_image_srcs(proof_html):
        missing.append("proof image")
    return missing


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


def cited_head_ids(
    db: Session,
    head_ids: Collection[uuid.UUID],
    *,
    exclude_event_id: uuid.UUID | None = None,
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Return ``(by_event, by_case)`` among ``head_ids``: heads cited through any version by an
    event (other than ``exclude_event_id``) or by a case."""
    ids = list(dict.fromkeys(head_ids))
    if not ids:
        return set(), set()
    head = func.coalesce(Source.head_id, Source.id)
    event_query = (
        select(head).join(EventSource, EventSource.source_id == Source.id).where(head.in_(ids))
    )
    if exclude_event_id is not None:
        event_query = event_query.where(EventSource.event_id != exclude_event_id)
    by_event = set(db.scalars(event_query))
    by_case = set(
        db.scalars(
            select(head).join(CaseSource, CaseSource.source_id == Source.id).where(head.in_(ids))
        )
    )
    return by_event, by_case


def classify_event_sources(
    db: Session,
    geo: Event,
    *,
    viewer: User,
) -> EventClosePreviewRead:
    """Classify the non-site source heads ``geo`` cites into unused (deletable on close) and
    kept (owned by another analyst, or cited by another event or a case)."""
    from app.services.events.queries import CARD_LOADS, build_event_list

    shown = shown_event_sources(geo, viewer)
    head_ids = list(dict.fromkeys(es.source.head_id or es.source_id for es in shown))
    if not head_ids:
        return EventClosePreviewRead(unused_sources=[], kept_sources=[])

    heads_by_id = {
        row.id: row
        for row in db.query(Source)
        .options(
            selectinload(Source.links),
            selectinload(Source.media),
            selectinload(Source.tags),
            selectinload(Source.owner),
        )
        .filter(Source.id.in_(head_ids))
        .all()
    }
    live_heads = [
        heads_by_id[hid]
        for hid in head_ids
        if hid in heads_by_id
        and heads_by_id[hid].site_id is None
        and heads_by_id[hid].deleted_at is None
        and (viewer.is_admin or heads_by_id[hid].hidden_at is None)
    ]
    if not live_heads:
        return EventClosePreviewRead(unused_sources=[], kept_sources=[])

    live_head_ids = [head.id for head in live_heads]
    by_event, by_case = cited_head_ids(db, live_head_ids, exclude_event_id=geo.id)

    citing_events: dict[uuid.UUID, list[EventList]] = defaultdict(list)
    hidden_events: dict[uuid.UUID, int] = defaultdict(int)
    event_head_ids = [hid for hid in live_head_ids if hid in by_event]
    if event_head_ids:
        head_col = func.coalesce(Source.head_id, Source.id)
        seen_events: set[tuple[uuid.UUID, uuid.UUID]] = set()
        event_rows = (
            db.query(head_col, Event)
            .join(EventSource, EventSource.source_id == Source.id)
            .join(Event, Event.id == EventSource.event_id)
            .options(*CARD_LOADS)
            .filter(head_col.in_(event_head_ids), EventSource.event_id != geo.id)
            .order_by(Event.created_at.desc(), Event.id.desc())
            .all()
        )
        for hid, ev in event_rows:
            pair = (hid, ev.id)
            if pair in seen_events:
                continue
            seen_events.add(pair)
            if ev.deleted_at is None and (viewer.is_admin or ev.hidden_at is None):
                citing_events[hid].append(build_event_list(ev))
            else:
                hidden_events[hid] += 1

    citing_case_ids_by_head: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    visible_case_by_id: dict[uuid.UUID, Case] = {}
    hidden_cases: dict[uuid.UUID, int] = defaultdict(int)
    case_head_ids = [hid for hid in live_head_ids if hid in by_case]
    if case_head_ids:
        head_col = func.coalesce(Source.head_id, Source.id)
        seen_cases: set[tuple[uuid.UUID, uuid.UUID]] = set()
        case_rows = (
            db.query(head_col, Case)
            .join(CaseSource, CaseSource.source_id == Source.id)
            .join(Case, Case.id == CaseSource.case_id)
            .options(joinedload(Case.owner))
            .filter(head_col.in_(case_head_ids))
            .order_by(Case.created_at.desc(), Case.id.desc())
            .all()
        )
        for hid, case_row in case_rows:
            pair = (hid, case_row.id)
            if pair in seen_cases:
                continue
            seen_cases.add(pair)
            owner_live = case_row.owner is not None and case_row.owner.deleted_at is None
            if case_row.deleted_at is None and (
                viewer.is_admin or (case_row.hidden_at is None and owner_live)
            ):
                citing_case_ids_by_head[hid].append(case_row.id)
                visible_case_by_id.setdefault(case_row.id, case_row)
            else:
                hidden_cases[hid] += 1

    case_reads_by_id: dict[uuid.UUID, CaseRead] = (
        {
            read.id: read
            for read in build_case_reads(db, list(visible_case_by_id.values()), viewer=viewer)
        }
        if visible_case_by_id
        else {}
    )

    unused_sources: list[EventCloseSourceRead] = []
    kept_sources: list[EventCloseKeptSourceRead] = []
    for head in live_heads:
        source_read = EventCloseSourceRead(
            **build_source_read(head, role=None).model_dump(),
            created_at=head.created_at,
        )
        is_foreign = head.owner_id != geo.owner_id
        if not is_foreign and head.id not in by_event and head.id not in by_case:
            unused_sources.append(source_read)
        else:
            kept_sources.append(
                EventCloseKeptSourceRead(
                    source=source_read,
                    is_foreign=is_foreign,
                    citing_events=citing_events.get(head.id, []),
                    citing_cases=[
                        case_reads_by_id[cid]
                        for cid in citing_case_ids_by_head.get(head.id, [])
                        if cid in case_reads_by_id
                    ],
                    hidden_event_count=hidden_events.get(head.id, 0),
                    hidden_case_count=hidden_cases.get(head.id, 0),
                )
            )

    return EventClosePreviewRead(unused_sources=unused_sources, kept_sources=kept_sources)


def delete_orphan_sources(
    db: Session,
    source_ids: Iterable[uuid.UUID],
    *,
    owner_id: uuid.UUID,
    preserve_case_links: bool = True,
    draft_only: bool = False,
    exclude_event_id: uuid.UUID | None = None,
    include_named_files: bool = False,
    exclude_hidden: bool = False,
) -> list[StoredObject]:
    """Delete the non-site heads of ``source_ids`` owned by ``owner_id`` (each id names a head
    or one of its versions) that no event (other than ``exclude_event_id``) cites through any
    version. A head goes with all its versions; a version never goes alone. Heads another analyst
    owns are never deleted.

    When ``draft_only`` is true (detection re-import), only ``version_no == 0`` heads are
    deleted; validated ``v1+`` heads stay. When ``preserve_case_links`` is true, heads still
    linked to any case stay. Admin hard-delete passes ``preserve_case_links=False``: a head a
    case of its owner cites stays, and the cases of other analysts first get their own
    duplicates (:func:`hand_over_citations`). When ``exclude_hidden`` is true, withheld heads
    stay.

    Returns the stored files of the deleted heads to sweep after commit: only versions not named
    in ``source_ids`` by default, or every version when ``include_named_files`` is true.
    """
    ids = list(dict.fromkeys(source_ids))
    if not ids:
        return []
    head_ids = list(
        dict.fromkeys(
            db.scalars(select(func.coalesce(Source.head_id, Source.id)).where(Source.id.in_(ids)))
        )
    )
    if not head_ids:
        return []
    if exclude_event_id is not None:
        lock_row(db, Source, Source.id.in_(head_ids)).order_by(Source.id).all()
    files_query = (
        db.query(Media, func.coalesce(Source.head_id, Source.id))
        .join(Source, Source.id == Media.source_id)
        .filter(or_(Source.id.in_(head_ids), Source.head_id.in_(head_ids)))
    )
    if not include_named_files:
        files_query = files_query.filter(Source.id.not_in(ids))
    files = files_query.all()
    cited = exists().where(EventSource.source_id.in_(version_ids()))
    if exclude_event_id is not None:
        cited = cited.where(EventSource.event_id != exclude_event_id)
    case_link = exists().where(CaseSource.source_id.in_(version_ids()))
    if not preserve_case_links:
        case_link = case_link.where(CaseSource.case_id == Case.id, Case.owner_id == Source.owner_id)
    orphans: list[ColumnElement[bool]] = [
        Source.id.in_(head_ids),
        Source.head_id.is_(None),
        Source.site_id.is_(None),
        Source.owner_id == owner_id,
        ~cited,
        ~case_link,
    ]
    if draft_only:
        orphans.append(Source.version_no == 0)
    if exclude_hidden:
        orphans.append(Source.hidden_at.is_(None))
    if not preserve_case_links:
        hand_over_citations(db, db.scalars(select(Source.id).where(*orphans)).all())
    deleted = set(db.scalars(delete(Source).where(*orphans).returning(Source.id)))
    return media_objects(media for media, head_id in files if head_id in deleted)


def _link_key(link: SourceLink) -> tuple[Any, ...]:
    return (
        link.url,
        _instant(link.posted_at),
        link.posted_at_precision,
        link.snapshot_url,
        link.archive_provider,
        _instant(link.archived_at),
    )


def _source_content_changed(
    source: Source, planned: PlannedSource, new_links: list[SourceLink]
) -> bool:
    """Whether ``planned`` changes the content of ``source``: a field, link, tag, or its file."""
    shape = versions.point_shape(source.capture_position)
    old_pos = (shape["lat"], shape["lng"]) if shape else None
    media_changed = not planned.keeps_media and (
        source.media is not None or planned.upload is not None or planned.copy_of is not None
    )
    return (
        source.title != planned.title
        or source.capture_device != planned.capture_device
        or _instant(source.captured_at) != _instant(planned.captured_at)
        or old_pos != planned.capture_position_coords
        or {tag.id for tag in source.tags} != {tag.id for tag in planned.tags}
        or sorted(_link_key(link) for link in source.links)
        != sorted(_link_key(link) for link in new_links)
        or media_changed
    )


# What an event write does with one planned source: ``link`` an attached head as it stands,
# ``keep`` a stored source as it stands, ``write`` new content onto a head, or ``create`` a row.
_Action = Literal["link", "keep", "write", "create"]


def _action_for(planned: PlannedSource, new_links: list[SourceLink], *, geo: Event) -> _Action:
    origin = planned.origin
    if origin is None:
        return "create"
    changed = _source_content_changed(origin, planned, new_links)
    # Mirrored by frontend ``lib/sources.ts::isForeignSource``; change both.
    if origin.owner_id != geo.owner_id:
        if changed or (planned.spec.is_graphic and not origin.is_graphic):
            raise NotAuthorizedError(
                "Only the owner of a source edits it. Duplicate it to your sources to edit it."
            )
        return "link" if planned.attached is not None else "keep"
    if planned.attached is not None:
        return "write" if changed else "link"
    if not changed:
        return "keep"
    if origin.head_id is not None:
        raise SourceVersionSupersededError(
            "This event cites an earlier version of this source, which cannot be edited. "
            "Use its current version to edit it."
        )
    return "write"


def apply_sources(
    db: Session,
    geo: Event,
    planned: list[PlannedSource],
    *,
    actor_id: uuid.UUID,
    note: str | None = None,
) -> tuple[list[StoredObject], list[Source]]:
    """Write the planned list onto ``geo`` (already flushed) for ``actor_id`` and return the
    dropped files and applied sources in list order.

    Stored sources the list leaves out are detached from ``geo`` and stay in the owner's
    sources. A kept or attached source whose content the list does not change is left untouched,
    except that publishing a ``geolocated`` event validates its owner's ``v0`` draft sources to
    version 1. Changed content is written onto the head of a source ``geo.owner_id`` owns:
    :func:`keep_cited_version` keeps the other published events on the content they cite, except
    those ``publish_event_ids`` names, which get a new version with the head
    (:func:`publish_citing_event_versions`). A stored superseded version refuses a change, and
    so does a source another analyst owns, which ``geo`` cites as it stands.

    Two flushes: the replaced files and links go first, since ``uq_media_source_id`` and
    ``uq_source_links_source_url`` would trip on an insert ahead of its delete. The dropped
    objects are the caller's to sweep after the commit (``evidence_intake.sweep_unreferenced``).
    """
    clean_note = (note or "").strip() or None
    kept = {p.stored.id for p in planned if p.stored is not None}
    removed: list[StoredObject] = []
    links_by_source: dict[int, list[SourceLink]] = {}
    actions: list[_Action] = []
    before: dict[int, SourceContent] = {}
    publish_targets: dict[int, list[uuid.UUID]] = {}
    with db.no_autoflush:
        for index, p in enumerate(planned):
            if p.origin is not None:
                links_by_source[index] = _link_rows(p.origin, p.links)
            actions.append(_action_for(p, links_by_source.get(index, []), geo=geo))
        written = {
            index: p.origin
            for index, (p, action) in enumerate(zip(planned, actions, strict=True))
            if action == "write" and p.origin is not None
        }
        promoting_ids = [
            p.origin.id
            for p in planned
            if geo.status == STATUS_GEOLOCATED
            and p.origin is not None
            and p.origin.owner_id == geo.owner_id
            and p.origin.head_id is None
            and p.origin.version_no == 0
        ]
        if written:
            target_event_ids: list[uuid.UUID] = []
            for index in written:
                ids = [
                    event_id
                    for event_id in dict.fromkeys(planned[index].spec.publish_event_ids)
                    if event_id != geo.id
                ]
                if ids:
                    publish_targets[index] = ids
                    for event_id in ids:
                        if event_id not in target_event_ids:
                            target_event_ids.append(event_id)
            if target_event_ids and clean_note is None:
                raise VersionNoteRequiredError("Add a version note for the events you publish.")
            if target_event_ids:
                # Events lock before sources: the write may repoint these events after updating
                # their sources.
                lock_row(
                    db,
                    Event,
                    Event.id.in_(target_event_ids),
                    Event.owner_id == geo.owner_id,
                    nowait=True,
                ).order_by(Event.id).all()
        lock_head_ids = list(dict.fromkeys([*(s.id for s in written.values()), *promoting_ids]))
        if lock_head_ids:
            # A head several events cite has several writers: each takes it here, after its own
            # event, and reads again what the one before it left.
            lock_row(db, Source, Source.id.in_(lock_head_ids)).order_by(Source.id).all()
            for index, source in written.items():
                db.expire(source, ["links", "tags", "media"])
                links_by_source[index] = _link_rows(source, planned[index].links)
                before[index] = read_content(source)

        detached_source_ids: set[uuid.UUID] = set()
        for es in list(geo.event_sources):
            if es.source_id in kept:
                continue
            detached_source_ids.add(es.source_id)
            geo.event_sources.remove(es)
        for p, action in zip(planned, actions, strict=True):
            if action == "write" and p.origin is not None:
                p.origin.links.clear()
                if p.origin.media is not None and not p.keeps_media:
                    removed += media_objects([p.origin.media])
                    p.origin.media = None
    db.flush()

    applied: list[Source] = []
    with db.no_autoflush:
        for index, (p, action) in enumerate(zip(planned, actions, strict=True)):
            origin = p.origin
            if origin is None:
                source = Source(owner_id=geo.owner_id, is_graphic=p.is_graphic)
                db.add(source)
            else:
                source = origin
            if p.stored_link is not None and action in ("keep", "write"):
                p.stored_link.role = p.spec.role
                p.stored_link.position = index
            else:
                db.add(EventSource(event=geo, source=source, role=p.spec.role, position=index))
            applied.append(source)
            if action in ("link", "keep"):
                continue
            source.title = p.title
            source.capture_device = p.capture_device
            source.captured_at = p.captured_at
            source.capture_position = p.capture_position
            source.links = (
                links_by_source[index] if origin is not None else _link_rows(source, p.links)
            )
            source.tags = list(p.tags)
            if not p.keeps_media:
                _attach_file(db, source, upload=p.upload, copy_of=p.copy_of)
    with cited_sources_still_exist():
        db.flush()
    applied_ids = {source.id for source in applied}
    discard_draft_ids = [
        p.spec.replaces_draft_source_id
        for p in planned
        if p.spec.replaces_draft_source_id is not None
        and p.spec.replaces_draft_source_id in detached_source_ids
        and p.spec.replaces_draft_source_id not in applied_ids
    ]
    if discard_draft_ids:
        removed.extend(
            delete_orphan_sources(
                db,
                discard_draft_ids,
                owner_id=geo.owner_id,
                draft_only=True,
                preserve_case_links=True,
                include_named_files=True,
                exclude_hidden=True,
            )
        )
    for index, content in before.items():
        keep_cited_version(
            db,
            applied[index],
            content,
            actor_id=actor_id,
            moving_event_ids=(geo.id,),
            note=clean_note,
        )
    if geo.status == STATUS_GEOLOCATED:
        for source in applied:
            if (
                source.owner_id == geo.owner_id
                and source.head_id is None
                and source.version_no == 0
            ):
                source.version_no = 1
    for source, p in zip(applied, planned, strict=True):
        if p.is_graphic and not source.is_graphic:
            set_graphic(db, source, True)
    if publish_targets:
        publish_citing_event_versions(
            db,
            [(applied[index], ids) for index, ids in publish_targets.items()],
            note=clean_note,
            user_id=actor_id,
        )
    db.expire(geo, ["event_sources", "sources"])
    return removed, applied


def _attach_file(
    db: Session,
    source: Source,
    *,
    upload: Upload | None,
    copy_of: Media | StoredFile | None,
) -> None:
    """Give ``source`` its file: a taken upload, whose staged row is spent
    (:func:`uploads.spend_upload`), or a new row on the stored object of ``copy_of``."""
    origin: Upload | Media | StoredFile
    if upload is not None:
        origin, storage_url = upload, uploads.spend_upload(db, upload)
    elif copy_of is not None:
        origin, storage_url = copy_of, copy_of.storage_url
    else:
        return
    source.media = Media(
        storage_url=storage_url,
        kind=origin.kind,
        sha256=origin.sha256,
        original_sha256=origin.original_sha256,
        mime=origin.mime,
        original_filename=origin.original_filename,
    )


def file_source(
    db: Session,
    *,
    source: Source,
    links: list[SourceLinkCreate],
    uploader: User,
    upload_id: uuid.UUID | None,
    copy_of: Media | None,
    staged_uploads: dict[uuid.UUID, Upload] | None = None,
) -> Source:
    """Stage a new source outside an event write, such as a site source: its links and its file.
    Not committed."""
    cleaned = _clean_links(links, require_link=True)
    if upload_id is None:
        upload = None
    elif staged_uploads is not None:
        upload = staged_uploads.pop(upload_id, None)
        if upload is None:
            raise uploads.UploadNotFoundError(
                f"A source names an upload that does not exist: {upload_id}"
            )
    else:
        upload = uploads.take_uploads(db, uploader=uploader, upload_ids=[upload_id]).get(upload_id)
    source.links = _link_rows(source, cleaned)
    _attach_file(
        db,
        source,
        upload=upload,
        copy_of=copy_of,
    )
    db.add(source)
    return source


def create_standalone_source(db: Session, *, spec: SourceCreate, uploader: User) -> Source:
    """Create a source outside an event write (such as ``POST /sources``).
    Staged and flushed; the caller links it to its parent (if any) and commits."""
    if spec.source_id is not None:
        raise SourceNotFoundError("source_id is only supported on event writes")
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
        owner_id=uploader.id,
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
    source.links = _link_rows(source, cleaned_links)
    source.tags = tags
    _attach_file(
        db,
        source,
        upload=upload,
        copy_of=None,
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
            origin = item.origin
            point = (
                [item.capture_position_coords[0], item.capture_position_coords[1]]
                if item.capture_position_coords is not None
                else None
            )
            if item.keeps_media and origin is not None and origin.media is not None:
                file: str | None = origin.media.storage_url
            elif item.copy_of is not None:
                file = item.copy_of.storage_url
            elif item.upload is not None:
                file = f"upload:{item.upload.id}"
            else:
                file = None
            value = {
                "attached_source_id": str(item.attached.id) if item.attached is not None else None,
                "title": item.title,
                "role": item.spec.role,
                "capture_device": item.capture_device,
                "captured_at": _instant(item.captured_at),
                "capture_position": point,
                "is_graphic": item.is_graphic,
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
            }
        else:
            source = item.source
            shape = versions.point_shape(source.capture_position)
            point = [shape["lat"], shape["lng"]] if shape else None
            file = source.media.storage_url if source.media is not None else None
            value = {
                "attached_source_id": None,
                "title": source.title,
                "role": item.role,
                "capture_device": source.capture_device,
                "captured_at": _instant(source.captured_at),
                "capture_position": point,
                "is_graphic": source.is_graphic,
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
    return SourceRead(
        id=source.id,
        title=source.title,
        role=role,
        capture_device=source.capture_device,
        captured_at=source.captured_at,
        capture_position=CoordsRead(**point) if point is not None else None,
        is_graphic=source.is_graphic,
        links=links,
        tags=source.tags,
        media=source.media,
        warnings=warning_reads(
            source.capture_device,
            source.captured_at,
            [LinkCheck(link.url, archived=link.snapshot_url is not None) for link in source.links],
        ),
        version_no=source.version_no,
        is_draft=source.version_no == 0,
        head_id=source.head_id,
        current_version_no=source.head.version_no if source.head is not None else None,
        owner=source.owner
        if source.owner is not None and source.owner.deleted_at is None
        else None,
    )


def warning_reads(
    capture_device: str | None, captured_at: datetime | None, links: list[LinkCheck]
) -> list[SourceWarning]:
    """The imagery warnings of a source, stored or as the form holds it."""
    return [
        SourceWarning.model_validate(w) for w in source_warnings(capture_device, captured_at, links)
    ]
