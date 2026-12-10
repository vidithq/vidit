"""Sources: publish, browse, inspect, edit, delete, duplicate, and probe."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import ColumnElement, and_, case, exists, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.cache import points_cache
from app.errors import CodedError, NotAuthenticatedError
from app.models.approval import EventApproval
from app.models.case import Case, CaseSource
from app.models.event import STATUS_GEOLOCATED, Event
from app.models.media import Media
from app.models.source import CaptureDevice, EventSource, Source, SourceLink
from app.models.tag import Tag
from app.models.upload import Upload
from app.models.user import User
from app.schemas.source_api import (
    CitedEventRead,
    CitingEventRead,
    SourceCreateRequest,
    SourceDetail,
    SourceListItem,
    SourceListResponse,
    SourceMatchRead,
    SourceProbeRead,
    SourceProbeRequest,
    SourceUpdateRequest,
    SourceVersionField,
    SourceVersionRead,
)
from app.schemas.user import AuthorRef
from app.services import uploads
from app.services.case_reads import (
    build_case_reads,
    version_ids,
    visible_cases,
)
from app.services.event_filters import (
    CASE_EVENT_STATUSES,
    credited_to,
    owner_username_matches,
    visible_events,
)
from app.services.events.coordinates import _optional_point
from app.services.events.errors import (
    SourceLinkRequiredError,
    SourceVersionSupersededError,
)
from app.services.events.errors import (
    SourceVersionNotCitedError as SourceVersionNotCitedError,
)
from app.services.events.errors import (
    VersionNoteRequiredError as VersionNoteRequiredError,
)
from app.services.events.queries import CARD_LOADS, SOURCE_RELATIONS, build_event_list
from app.services.events.sources import (
    SourceContent,
    _attach_file,
    _clean_links,
    _link_rows,
    build_source_read,
    duplicate_row,
    hand_over_citations,
    keep_cited_version,
    publish_citing_event_versions,
    read_content,
    set_graphic,
    source_versions,
)
from app.services.evidence_intake import StoredObject, media_objects, sweep_unreferenced
from app.services.pagination import keyset_before
from app.services.permissions import ensure_owner
from app.services.row_locks import lock_row
from app.services.source_archive import _normalised_target
from app.services.source_match import normalised_urls, url_candidate_predicate

_MAX_MATCHES = 20
_URL_CANDIDATE_CAP = 100
_MATCH_REASON_SHA256 = "Same media file (SHA-256)"
_MATCH_REASON_URL = "Same source URL"
_SOURCE_VERSION_FIELDS: tuple[SourceVersionField, ...] = (
    "file",
    "title",
    "capture_device",
    "links",
    "captured_at",
    "capture_position",
    "tags",
)


def _changed_source_fields(
    current: SourceContent, previous: SourceContent
) -> list[SourceVersionField]:
    return [
        field
        for field in _SOURCE_VERSION_FIELDS
        if getattr(current, field) != getattr(previous, field)
    ]


class SourceNotFoundError(CodedError):
    code = "source_not_found"
    status_code = 404


class SourceAlreadyOwnedError(CodedError):
    """The caller owns the source they ask to duplicate."""

    code = "source_already_owned"
    status_code = 409


class SourceInUseError(CodedError):
    code = "source_in_use"
    status_code = 409


def public_sources_criteria(
    *,
    include_hidden: bool = False,
    include_superseded: bool = False,
) -> tuple[ColumnElement[bool], ...]:
    """Criteria for all live non-site heads with a live owner, and with ``include_superseded``
    (a read by id) for every version of those heads."""
    criteria: list[ColumnElement[bool]] = [
        Source.site_id.is_(None),
        Source.head_id.is_(None),
        Source.deleted_at.is_(None),
        Source.owner.has(User.deleted_at.is_(None)),
    ]
    if not include_hidden:
        criteria.append(Source.hidden_at.is_(None))
    if include_superseded:
        heads = select(Source.id).where(*criteria).correlate(None)
        return (func.coalesce(Source.head_id, Source.id).in_(heads),)
    return tuple(criteria)


def reportable_sources() -> tuple[ColumnElement[bool], ...]:
    """Publicly visible non-site sources that any reader can report."""
    return public_sources_criteria(include_superseded=True)


def _visible_event_filter(viewer: User | None) -> ColumnElement[bool]:
    if viewer is not None and viewer.is_admin:
        return Event.deleted_at.is_(None)
    public_status = Event.status.in_(CASE_EVENT_STATUSES)
    if viewer is not None:
        return and_(*visible_events(), or_(public_status, credited_to([viewer.id])))
    return and_(*visible_events(), public_status)


def _visible_case_filter(viewer: User | None) -> ColumnElement[bool]:
    if viewer is not None and viewer.is_admin:
        return Case.deleted_at.is_(None)
    return and_(*visible_cases())


def citation_counts_for(
    db: Session,
    source_ids: Sequence[uuid.UUID],
    *,
    viewer: User | None = None,
) -> tuple[dict[uuid.UUID, int], dict[uuid.UUID, int]]:
    """Batch-count visible citing events and cases for each id in ``source_ids``. An event
    that cites any version of a head cites the head."""
    ids = list(dict.fromkeys(source_ids))
    if not ids:
        return {}, {}
    event_rows = (
        db.query(Source.id, func.count(func.distinct(EventSource.event_id)))
        .select_from(Source)
        .join(EventSource, EventSource.source_id.in_(version_ids()))
        .join(Event, Event.id == EventSource.event_id)
        .filter(Source.id.in_(ids), _visible_event_filter(viewer))
        .group_by(Source.id)
        .all()
    )
    case_rows = (
        db.query(CaseSource.source_id, func.count(CaseSource.case_id))
        .join(Case, Case.id == CaseSource.case_id)
        .filter(CaseSource.source_id.in_(ids), _visible_case_filter(viewer))
        .group_by(CaseSource.source_id)
        .all()
    )
    return (
        {source_id: int(count) for source_id, count in event_rows},
        {source_id: int(count) for source_id, count in case_rows},
    )


def build_source_list_items(
    db: Session,
    sources: Sequence[Source],
    *,
    viewer: User | None = None,
) -> list[SourceListItem]:
    """Serialize loaded non-site sources with batch citation counts."""
    event_counts, case_counts = citation_counts_for(db, [src.id for src in sources], viewer=viewer)
    items: list[SourceListItem] = []
    for src in sources:
        if src.owner is None:
            continue
        read = build_source_read(src, role=None)
        items.append(
            SourceListItem(
                **read.model_dump(exclude={"owner"}),
                owner=AuthorRef.model_validate(src.owner),
                duplicated_from_source_id=src.duplicated_from_source_id,
                created_at=src.created_at,
                updated_at=src.updated_at,
                event_citation_count=event_counts.get(src.id, 0),
                case_citation_count=case_counts.get(src.id, 0),
                hidden_at=src.hidden_at,
            )
        )
    return items


def find_matching_sources(
    db: Session,
    *,
    urls: Sequence[str],
    sha256s: Sequence[str],
    owner_id: uuid.UUID,
    viewer: User | None = None,
    exclude_source_id: uuid.UUID | None = None,
) -> list[SourceMatchRead]:
    """All live, unhidden, non-site public heads sharing a media hash or normalized link URL.

    Ranks the caller's own sources ahead of other analysts' sources, then ``v1+`` heads ahead
    of ``v0`` drafts, then most-cited and newest.
    """
    clean_hashes = list(dict.fromkeys(h.strip().lower() for h in sha256s if h and h.strip()))
    norms = normalised_urls(urls)
    target_urls = set(norms)

    if not clean_hashes and not target_urls:
        return []

    base_criteria: list[ColumnElement[bool]] = list(public_sources_criteria())
    if exclude_source_id is not None:
        base_criteria.append(Source.id != exclude_source_id)

    sql_order = (
        case((Source.owner_id == owner_id, 0), else_=1).asc(),
        case((Source.version_no >= 1, 0), else_=1).asc(),
        Source.created_at.desc(),
        Source.id.desc(),
    )

    matched: dict[uuid.UUID, tuple[Source, str]] = {}

    if clean_hashes:
        hash_rows = (
            db.query(Source)
            .join(Media, Media.source_id == Source.id)
            .options(*SOURCE_RELATIONS)
            .filter(
                *base_criteria,
                or_(Media.sha256.in_(clean_hashes), Media.original_sha256.in_(clean_hashes)),
            )
            .order_by(*sql_order)
            .limit(_URL_CANDIDATE_CAP)
            .all()
        )
        for src in hash_rows:
            if src.owner is not None:
                matched[src.id] = (src, _MATCH_REASON_SHA256)

    if norms:
        url_predicates = [url_candidate_predicate(norm) for norm in norms[:20]]
        url_candidates = (
            db.query(Source)
            .options(*SOURCE_RELATIONS)
            .filter(*base_criteria, Source.links.any(or_(*url_predicates)))
            .order_by(*sql_order)
            .limit(_URL_CANDIDATE_CAP)
            .all()
        )
        for src in url_candidates:
            if src.id in matched or src.owner is None:
                continue
            if any(_normalised_target(link.url) in target_urls for link in src.links):
                matched[src.id] = (src, _MATCH_REASON_URL)

    if not matched:
        return []

    event_counts, case_counts = citation_counts_for(db, list(matched), viewer=viewer)
    ordered = sorted(
        matched.values(),
        key=lambda pair: (
            event_counts.get(pair[0].id, 0) + case_counts.get(pair[0].id, 0),
            pair[0].created_at,
            pair[0].id,
        ),
        reverse=True,
    )
    ordered.sort(
        key=lambda pair: (
            0 if pair[0].owner_id == owner_id else 1,
            1 if pair[0].version_no == 0 else 0,
        )
    )
    ordered = ordered[:_MAX_MATCHES]

    results: list[SourceMatchRead] = []
    for src, reason in ordered:
        if src.owner is None:
            continue
        read = build_source_read(src, role=None)
        results.append(
            SourceMatchRead(
                id=src.id,
                title=src.title,
                owner=AuthorRef.model_validate(src.owner),
                links=read.links,
                capture_device=read.capture_device,
                is_graphic=read.is_graphic,
                media=read.media,
                is_draft=src.version_no == 0,
                created_at=src.created_at,
                match_reason=reason,
                event_citation_count=event_counts.get(src.id, 0),
                case_citation_count=case_counts.get(src.id, 0),
            )
        )
    return results


def _owner_cites(db: Session, source: Source) -> bool:
    """Whether a live event of the owner of ``source`` cites one of its versions."""
    return bool(
        db.query(
            exists().where(
                EventSource.source_id.in_(version_ids(source.id)),
                EventSource.event_id == Event.id,
                Event.owner_id == source.owner_id,
                Event.deleted_at.is_(None),
            )
        ).scalar()
    )


def _reload_source(db: Session, source_id: uuid.UUID) -> Source:
    return db.query(Source).options(*SOURCE_RELATIONS).filter(Source.id == source_id).one()


def build_source_detail(
    db: Session,
    source: Source,
    *,
    viewer: User | None,
) -> SourceDetail:
    """Assemble the full ``/sources/{id}`` payload with citations and versions."""
    item = build_source_list_items(db, [source], viewer=viewer)[0]
    citing_event_ids = select(EventSource.event_id).where(
        EventSource.source_id.in_(version_ids(source.id))
    )
    cited_event_rows = (
        db.query(Event)
        .options(*CARD_LOADS)
        .filter(Event.id.in_(citing_event_ids), _visible_event_filter(viewer))
        .order_by(Event.created_at.desc(), Event.id.desc())
        .all()
    )
    cited_case_rows = (
        db.query(Case)
        .select_from(CaseSource)
        .join(Case, Case.id == CaseSource.case_id)
        .options(joinedload(Case.owner))
        .filter(CaseSource.source_id == source.id, _visible_case_filter(viewer))
        .order_by(Case.created_at.desc(), Case.id.desc())
        .all()
    )
    cited_versions = _cited_version_nos(db, source.id, [ev.id for ev in cited_event_rows])
    can_edit = viewer is not None and source.owner_id == viewer.id and source.head_id is None
    can_delete = can_edit and not _owner_cites(db, source)
    head_id = source.head_id or source.id
    rows = sorted(
        source_versions(db, source, with_content=True),
        key=lambda row: row.version_no,
        reverse=True,
    )
    contents = [read_content(row) for row in rows]
    counts = {
        source_id: int(count)
        for source_id, count in db.query(EventSource.source_id, func.count(EventSource.event_id))
        .join(Event, Event.id == EventSource.event_id)
        .filter(EventSource.source_id.in_([row.id for row in rows]), _visible_event_filter(viewer))
        .group_by(EventSource.source_id)
    }
    head = next((row for row in rows if row.id == head_id), None)
    if head is None:
        # Its owner deleted it after the caller read it.
        raise SourceNotFoundError("Source not found")
    return SourceDetail(
        **item.model_dump(),
        can_edit=can_edit,
        can_delete=can_delete,
        cited_events=[
            CitedEventRead(**dict(build_event_list(ev)), cited_version_no=cited_versions[ev.id])
            for ev in cited_event_rows
        ],
        cited_cases=build_case_reads(db, cited_case_rows, viewer=viewer),
        versions=[
            SourceVersionRead(
                id=row.id,
                version_no=row.version_no,
                updated_at=row.updated_at,
                note=row.version_note,
                event_citation_count=counts.get(row.id, 0),
                changed_fields=(
                    _changed_source_fields(contents[i], contents[i + 1])
                    if i + 1 < len(rows)
                    else None
                ),
            )
            for i, row in enumerate(rows)
        ],
        next_version_no=head.version_no + 1,
        citing_events=_citing_events(db, source, owner=viewer) if can_edit and viewer else [],
    )


def _cited_version_nos(
    db: Session, source_id: uuid.UUID, event_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """The version of the source ``source_id`` names that each of ``event_ids`` cites."""
    return {
        event_id: version_no
        for event_id, version_no in db.query(EventSource.event_id, Source.version_no)
        .join(Source, Source.id == EventSource.source_id)
        .filter(EventSource.event_id.in_(event_ids), Source.id.in_(version_ids(source_id)))
    }


def _citing_events(db: Session, head: Source, *, owner: User) -> list[CitingEventRead]:
    events = (
        db.query(Event)
        .options(*CARD_LOADS)
        .filter(
            Event.id.in_(
                select(EventSource.event_id).where(EventSource.source_id.in_(version_ids(head.id)))
            ),
            Event.owner_id == owner.id,
            Event.status == STATUS_GEOLOCATED,
            *visible_events(),
        )
        .order_by(Event.occurred_date.desc().nulls_last(), Event.created_at.desc())
        .all()
    )
    event_ids = [event.id for event in events]
    cited_versions = _cited_version_nos(db, head.id, event_ids)
    approvals = {
        event_id: int(count)
        for event_id, count in db.query(EventApproval.event_id, func.count(EventApproval.id))
        .join(
            Event,
            and_(Event.id == EventApproval.event_id, Event.version_no == EventApproval.version_no),
        )
        .join(User, User.id == EventApproval.reviewer_id)
        .filter(EventApproval.event_id.in_(event_ids), User.deleted_at.is_(None))
        .group_by(EventApproval.event_id)
    }
    return [
        CitingEventRead(
            **dict(build_event_list(event)),
            cited_version_no=cited_versions[event.id],
            approval_count=approvals.get(event.id, 0),
        )
        for event in events
    ]


def create_source(db: Session, *, body: SourceCreateRequest, owner: User) -> SourceDetail:
    """Publish a new source owned by ``owner``."""
    cleaned_links = _clean_links(body.links, require_link=False)
    staged = uploads.take_uploads(
        db, uploader=owner, upload_ids=[body.upload_id] if body.upload_id else []
    )
    upload = staged.get(body.upload_id) if body.upload_id else None
    if (body.links and not cleaned_links) or (not cleaned_links and upload is None):
        raise SourceLinkRequiredError("Every source needs a URL or a file")
    tags = (
        db.query(Tag).filter(Tag.id.in_(body.tag_ids)).order_by(Tag.name).all()
        if body.tag_ids
        else []
    )
    position = body.capture_position
    source = Source(
        owner_id=owner.id,
        title=body.title,
        capture_device=body.capture_device,
        captured_at=body.captured_at,
        capture_position=_optional_point(
            position.lat if position else None,
            position.lng if position else None,
            field="capture_position",
        ),
        is_graphic=body.is_graphic,
    )
    source.links = _link_rows(source, cleaned_links)
    source.tags = tags
    _attach_file(db, source, upload=upload, copy_of=None)
    db.add(source)
    db.flush()
    source_id = source.id
    db.commit()
    return build_source_detail(db, _reload_source(db, source_id), viewer=owner)


def _readable_source(db: Session, *, source_id: uuid.UUID, viewer: User | None) -> Source:
    """One non-site source, a head or a superseded version, if visible to ``viewer``, else 404."""
    is_admin = viewer is not None and viewer.is_admin
    source = (
        db.query(Source)
        .options(*SOURCE_RELATIONS)
        .filter(
            Source.id == source_id,
            *public_sources_criteria(include_hidden=is_admin, include_superseded=True),
        )
        .first()
    )
    if source is None:
        raise SourceNotFoundError("Source not found")
    return source


def get_source_detail(db: Session, *, source_id: uuid.UUID, viewer: User | None) -> SourceDetail:
    """Read one non-site source if visible to ``viewer``, else raise 404."""
    source = _readable_source(db, source_id=source_id, viewer=viewer)
    return build_source_detail(db, source, viewer=viewer)


def duplicate_source(db: Session, *, source_id: uuid.UUID, user: User) -> SourceDetail:
    """Create a source ``user`` owns holding the content of the version ``source_id`` names, its
    file a new row on the same stored object. ``duplicated_from_source_id`` names the head of the
    original.

    ``FOR SHARE`` holds the row duplicated until the commit, so a concurrent delete or file change
    sweeps after this write names the stored object, as :func:`uploads.spend_upload` does."""
    if (
        db.scalar(select(Source.id).where(Source.id == source_id).with_for_update(read=True))
        is None
    ):
        raise SourceNotFoundError("Source not found")
    source = _readable_source(db, source_id=source_id, viewer=user)
    if source.hidden_at is not None:
        raise SourceNotFoundError("Source not found")
    if source.owner_id == user.id:
        raise SourceAlreadyOwnedError("This source is already yours.")
    duplicate = duplicate_row(db, source, owner_id=user.id)
    db.flush()
    duplicate_id = duplicate.id
    db.commit()
    return build_source_detail(db, _reload_source(db, duplicate_id), viewer=user)


def list_sources(
    db: Session,
    *,
    viewer: User | None,
    scope: Literal["mine", "public"],
    q: str,
    capture_device: CaptureDevice | None,
    author: str | None,
    is_draft: bool | None = None,
    limit: int,
    offset: int,
) -> SourceListResponse:
    """List non-site sources by scope with search and filters."""
    if scope == "mine":
        if viewer is None:
            raise NotAuthenticatedError("Not authenticated")
        criteria: list[ColumnElement[bool]] = [
            Source.site_id.is_(None),
            Source.head_id.is_(None),
            Source.deleted_at.is_(None),
            Source.hidden_at.is_(None),
            Source.owner_id == viewer.id,
        ]
    else:
        criteria = list(public_sources_criteria())

    if is_draft is True:
        criteria.append(Source.version_no == 0)
    elif is_draft is False:
        criteria.append(Source.version_no >= 1)
    if capture_device is not None:
        criteria.append(Source.capture_device == capture_device)
    if author:
        criteria.append(Source.owner.has(owner_username_matches(author)))
    term = q.strip()
    if term:
        criteria.append(
            or_(
                Source.title.icontains(term, autoescape=True),
                Source.links.any(SourceLink.url.icontains(term, autoescape=True)),
                Source.tags.any(Tag.name.icontains(term, autoescape=True)),
                Source.owner.has(User.username.icontains(term, autoescape=True)),
            )
        )

    total = int(db.query(func.count(Source.id)).filter(*criteria).scalar() or 0)
    if total == 0:
        return SourceListResponse(items=[], total=0)

    order_by: list[Any] = []
    if scope == "public" and viewer is not None:
        order_by.append(case((Source.owner_id == viewer.id, 0), else_=1).asc())
    order_by.extend([Source.created_at.desc(), Source.id.desc()])

    rows = (
        db.query(Source)
        .options(*SOURCE_RELATIONS)
        .filter(*criteria)
        .order_by(*order_by)
        .offset(offset)
        .limit(limit)
        .all()
    )
    return SourceListResponse(
        items=build_source_list_items(db, rows, viewer=viewer),
        total=total,
    )


def list_user_sources(
    db: Session,
    *,
    owner_id: uuid.UUID,
    limit: int,
    cursor: tuple[datetime, uuid.UUID] | None,
) -> list[Source]:
    """One window of an analyst's visible non-site sources, newest first, over-fetched by one."""
    query = (
        db.query(Source)
        .options(*SOURCE_RELATIONS)
        .filter(Source.owner_id == owner_id, *public_sources_criteria())
    )
    if cursor is not None:
        query = query.filter(keyset_before((Source.created_at, Source.id), cursor))
    return query.order_by(Source.created_at.desc(), Source.id.desc()).limit(limit + 1).all()


def _lock_owned_source(
    db: Session, *, source_id: uuid.UUID, user: User, lock: bool = True
) -> Source:
    """The head ``source_id`` names, owned by ``user``; ``lock=False`` checks it unlocked."""
    criteria: list[ColumnElement[bool]] = [
        Source.id == source_id,
        Source.site_id.is_(None),
        Source.deleted_at.is_(None),
    ]
    if not user.is_admin:
        criteria.append(Source.hidden_at.is_(None))
    query = lock_row(db, Source, *criteria) if lock else db.query(Source).filter(*criteria)
    source = query.first()
    if source is None:
        raise SourceNotFoundError("Source not found")
    ensure_owner(source, user)
    if source.head_id is not None:
        raise SourceVersionSupersededError(
            "This is a superseded version of the source. Edit or delete its current version."
        )
    return source


def update_source(
    db: Session,
    *,
    source_id: uuid.UUID,
    body: SourceUpdateRequest,
    user: User,
) -> SourceDetail:
    """Update fields, links, tags, or media on a non-site source owned by ``user``. Published
    events that cite it keep the content they cite (``keep_cited_version``), except those
    ``publish_event_ids`` names, which get a new version with the current one."""
    publish_ids = list(dict.fromkeys(body.publish_event_ids))
    if publish_ids and body.version_note is None:
        raise VersionNoteRequiredError("Add a version note for the events you publish.")
    _lock_owned_source(db, source_id=source_id, user=user, lock=False)
    # Events lock before sources, as in ``osa/importing``: the write may repoint these events.
    citing = select(EventSource.event_id).where(EventSource.source_id == source_id)
    lock_row(
        db,
        Event,
        or_(
            and_(Event.id.in_(citing), Event.version_no > 0),
            and_(Event.id.in_(publish_ids), Event.owner_id == user.id),
        ),
        nowait=True,
    ).order_by(Event.id).all()
    source = _lock_owned_source(db, source_id=source_id, user=user)
    before = read_content(source)
    fields = body.model_fields_set

    new_links = None
    if "links" in fields and body.links is not None:
        cleaned = _clean_links(body.links, require_link=False)
        if body.links and not cleaned:
            raise SourceLinkRequiredError("Every source needs a URL or a file")
        new_links = _link_rows(source, cleaned)

    upload = None
    if body.upload_id is not None:
        staged = uploads.take_uploads(db, uploader=user, upload_ids=[body.upload_id])
        upload = staged.get(body.upload_id)

    tags = None
    if "tag_ids" in fields and body.tag_ids is not None:
        tags = (
            db.query(Tag).filter(Tag.id.in_(body.tag_ids)).order_by(Tag.name).all()
            if body.tag_ids
            else []
        )

    position_point = None
    position_set = "capture_position" in fields
    if position_set and body.capture_position is not None:
        position_point = _optional_point(
            body.capture_position.lat,
            body.capture_position.lng,
            field="capture_position",
        )

    will_have_links = len(new_links) > 0 if new_links is not None else len(source.links) > 0
    will_have_media = upload is not None or (source.media is not None and not body.remove_media)
    if not will_have_links and not will_have_media:
        raise SourceLinkRequiredError("Every source needs a URL or a file")

    removed: list[StoredObject] = []
    with db.no_autoflush:
        if new_links is not None:
            source.links.clear()
        if (upload is not None or body.remove_media) and source.media is not None:
            removed.extend(media_objects([source.media]))
            source.media = None
    db.flush()

    with db.no_autoflush:
        if "title" in fields and body.title is not None:
            source.title = body.title
        if "capture_device" in fields:
            source.capture_device = body.capture_device
        if "captured_at" in fields:
            source.captured_at = body.captured_at
        if position_set:
            source.capture_position = position_point
        if new_links is not None:
            source.links = new_links
        if tags is not None:
            source.tags = tags
        if upload is not None:
            _attach_file(db, source, upload=upload, copy_of=None)

    if "is_graphic" in fields and body.is_graphic:
        set_graphic(db, source, True)
    keep_cited_version(db, source, before, actor_id=user.id, note=body.version_note)
    if source.version_no == 0:
        source.version_no = 1
    if publish_ids:
        publish_citing_event_versions(
            db, [(source, publish_ids)], note=body.version_note, user_id=user.id
        )
    db.commit()
    points_cache.invalidate()
    if removed:
        sweep_unreferenced(db, removed, context=f"source {source_id} update")
    return build_source_detail(db, _reload_source(db, source_id), viewer=user)


def delete_source(db: Session, *, source_id: uuid.UUID, user: User) -> None:
    """Delete a non-site source owned by ``user`` unless a live event of theirs cites any
    version of it (:func:`delete_heads`)."""
    source = _lock_owned_source(db, source_id=source_id, user=user)
    if _owner_cites(db, source):
        raise SourceInUseError("Remove this source from your events before deleting it.")
    removed = delete_heads(db, [source.id])
    db.commit()
    if removed:
        sweep_unreferenced(db, removed, context=f"source {source_id} delete")


def delete_heads(db: Session, head_ids: Sequence[uuid.UUID]) -> list[StoredObject]:
    """Delete the heads ``head_ids`` names that still exist, with their superseded versions
    (``ON DELETE CASCADE`` on ``head_id``), once every other analyst who cites one holds their
    own duplicate (:func:`hand_over_citations`). Returns the stored files to sweep after the
    commit."""
    hand_over_citations(db, head_ids)
    heads = db.query(Source).filter(Source.id.in_(head_ids), Source.head_id.is_(None)).all()
    removed = media_objects(
        version.media
        for head in heads
        for version in source_versions(db, head)
        if version.media is not None
    )
    for head in heads:
        db.delete(head)
    return removed


def probe_sources(db: Session, *, body: SourceProbeRequest, user: User) -> SourceProbeRead:
    """Non-blocking probe for public sources matching URLs or a media hash."""
    sha256s: list[str] = []
    if body.sha256:
        sha256s.append(body.sha256)
    if body.upload_id is not None:
        upload = (
            db.query(Upload)
            .filter(Upload.id == body.upload_id, Upload.uploader_id == user.id)
            .first()
        )
        if upload is not None:
            if upload.sha256:
                sha256s.append(upload.sha256)
            if upload.original_sha256:
                sha256s.append(upload.original_sha256)
    if body.exclude_source_id is not None and body.sha256:
        excluded_media = (
            db.query(Media)
            .join(Source, Source.id == Media.source_id)
            .filter(
                Source.id == body.exclude_source_id,
                Source.owner_id == user.id,
                Media.sha256 == body.sha256.lower(),
            )
            .first()
        )
        if excluded_media is not None and excluded_media.original_sha256:
            sha256s.append(excluded_media.original_sha256)
    matches = find_matching_sources(
        db,
        urls=body.urls,
        sha256s=sha256s,
        exclude_source_id=body.exclude_source_id,
        owner_id=user.id,
        viewer=user,
    )
    return SourceProbeRead(matches=matches)
