"""Merge the identical sources of one owner (the sources that hold the same content) onto one row,
and turn the duplicates of one owner that hold the content of their original into citations of it.

Two live, non-site heads of one owner merge when :func:`events.sources.read_content` reads the
same content off both, their files compared by digest rather than by stored object. The oldest
row survives and takes every citation of the others; the others are deleted, and the stored
objects nothing names any more are swept after the commit.

A head whose ``duplicated_from_source_id`` names a public head of another owner holding the same
content, compared the same way, gives its citations to that original and is deleted.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import delete, exists, func, or_, select, text, update
from sqlalchemy.orm import Session

from app.models.case import Case, CaseSource
from app.models.content_report import ContentReport
from app.models.event import Event
from app.models.source import EventSource, Source
from app.services.events.sources import (
    SOURCE_RELATIONS,
    SourceContent,
    read_content,
    set_graphic,
)
from app.services.evidence_intake import (
    StoredObject,
    media_objects,
    sweep_unreferenced,
    unreferenced,
)
from app.services.row_locks import lock_row
from app.services.sources import public_sources_criteria

SKIP_VERSIONS = "a row has superseded versions"
SKIP_OSA_IDS = "the rows carry different OSA ids"
SKIP_ROLES = "an event cites two rows under different roles"
SKIP_CASE_FIELDS = "a case cites two rows with different OSA fields"
SKIP_PROOF = "a proof displays the file of a row to delete"
SKIP_BUSY = "a write cited these sources during the run"
SKIP_UNCITED = "nothing cites the duplicate"
SKIP_DIFFERS = "the duplicate differs from the original"
SKIP_ORIGINAL_DELETED = "the original is deleted"
SKIP_ORIGINAL_SUPERSEDED = "the original is a superseded version"
SKIP_ORIGINAL_WITHHELD = "the original is withheld"
SKIP_ORIGINAL_OWN = "the original belongs to the same owner"
SKIP_ORIGINAL_PRIVATE = "the original is not public"
SKIP_DUPLICATE_OSA_ID = "the duplicate carries an OSA id"
SKIP_GRAPHIC = "the duplicate is graphic and the original is not"
SKIP_REPORTED = "a report names the duplicate"
SKIP_EARLIER_VERSION = "an event cites an earlier version of the original"


@dataclass
class SkippedGroup:
    owner_id: uuid.UUID
    source_ids: list[uuid.UUID]
    reason: str


@dataclass
class OwnerMerge:
    """What merging one owner's sources did, or would do in a report."""

    owner_id: uuid.UUID
    groups: int = 0
    rows_merged: int = 0
    citations_moved: int = 0
    citations_dropped: int = 0
    reports_moved: int = 0
    duplicates_repointed: int = 0
    objects_freed: int = 0
    skipped: list[SkippedGroup] = field(default_factory=list)
    # Duplicates turned into citations of their original, and those left with the reason.
    duplicates_cited: int = 0
    duplicates_skipped: list[SkippedGroup] = field(default_factory=list)
    # Content groups that share a file digest, or a link URL, with another content group.
    apart_by_digest: int = 0
    apart_by_url: int = 0


def _merge_key(content: SourceContent) -> SourceContent:
    """``content`` with its file named by digest: the stored object a duplicate names is not content."""
    if content.file is None:
        return content
    return dataclasses.replace(content, file=dataclasses.replace(content.file, storage_url=""))


def _candidates(owner_id: uuid.UUID):
    return (
        Source.owner_id == owner_id,
        Source.site_id.is_(None),
        Source.head_id.is_(None),
        Source.deleted_at.is_(None),
        Source.hidden_at.is_(None),
    )


def owners_with_candidates(db: Session) -> list[uuid.UUID]:
    """The owners holding at least two live, non-site heads, or one that duplicates a source."""
    rows = db.execute(
        select(Source.owner_id)
        .where(
            Source.owner_id.is_not(None),
            Source.site_id.is_(None),
            Source.head_id.is_(None),
            Source.deleted_at.is_(None),
            Source.hidden_at.is_(None),
        )
        .group_by(Source.owner_id)
        .having(or_(func.count() > 1, func.count(Source.duplicated_from_source_id) > 0))
        .order_by(Source.owner_id)
    ).all()
    return [owner_id for (owner_id,) in rows if owner_id is not None]


def _group(rows: Iterable[Source]) -> list[list[Source]]:
    """The rows by content, each group oldest first."""
    buckets: dict[tuple[object, ...], list[tuple[SourceContent, list[Source]]]] = defaultdict(list)
    for row in sorted(rows, key=lambda r: (r.created_at, r.id)):
        content = _merge_key(read_content(row))
        bucket = buckets[
            (
                content.title,
                content.file.sha256 if content.file is not None else None,
                frozenset(link.url for link in content.links),
            )
        ]
        for known, members in bucket:
            if known == content:
                members.append(row)
                break
        else:
            bucket.append((content, [row]))
    return [members for bucket in buckets.values() for _, members in bucket]


def _shown_in_proof(db: Session, urls: list[str]) -> bool:
    if not urls:
        return False
    return bool(
        db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM unnest(CAST(:urls AS text[])) AS u(url) "
                "WHERE EXISTS (SELECT 1 FROM events e WHERE strpos(e.proof, u.url) > 0) "
                "OR EXISTS (SELECT 1 FROM event_versions v WHERE v.redacted_at IS NULL "
                "AND strpos(v.snapshot ->> 'proof', u.url) > 0))"
            ),
            {"urls": urls},
        )
    )


def _has_versions(db: Session, ids: list[uuid.UUID]) -> bool:
    return db.scalar(select(Source.id).where(Source.head_id.in_(ids)).limit(1)) is not None


def _links_disagree(event_links: list[EventSource], case_links: list[CaseSource]) -> str | None:
    """Why one event or case cannot keep a single link for rows it cites more than once."""
    roles: dict[uuid.UUID, set[str | None]] = defaultdict(set)
    for link in event_links:
        roles[link.event_id].add(link.role)
    if any(len(found) > 1 for found in roles.values()):
        return SKIP_ROLES
    fields: dict[uuid.UUID, list[object]] = defaultdict(list)
    for case_link in case_links:
        if case_link.osa_extensions not in fields[case_link.case_id]:
            fields[case_link.case_id].append(case_link.osa_extensions)
    if any(len(found) > 1 for found in fields.values()):
        return SKIP_CASE_FIELDS
    return None


def _freed_files_shown(db: Session, survivor: Source, dropped: list[Source]) -> bool:
    """Whether a proof displays a file of ``dropped`` that ``survivor`` does not store."""
    kept_url = survivor.media.storage_url if survivor.media is not None else None
    urls = [
        row.media.storage_url
        for row in dropped
        if row.media is not None and row.media.storage_url != kept_url
    ]
    return _shown_in_proof(db, urls)


def _skip_reason(
    db: Session,
    group: list[Source],
    event_links: list[EventSource],
    case_links: list[CaseSource],
) -> str | None:
    if _has_versions(db, [row.id for row in group]):
        return SKIP_VERSIONS
    if len({row.osa_id for row in group if row.osa_id is not None}) > 1:
        return SKIP_OSA_IDS
    disagreement = _links_disagree(event_links, case_links)
    if disagreement is not None:
        return disagreement
    if _freed_files_shown(db, group[0], group[1:]):
        return SKIP_PROOF
    return None


def _fold_links(
    db: Session,
    model: type[EventSource] | type[CaseSource],
    parent: str,
    survivor: Source,
    links: list[EventSource] | list[CaseSource],
    result: OwnerMerge,
) -> None:
    """Point each citing event or case at ``survivor`` once, at the first place it cited the
    group, with that link's role or OSA fields."""
    by_parent: dict[uuid.UUID, list[EventSource | CaseSource]] = defaultdict(list)
    for link in links:
        by_parent[getattr(link, parent)].append(link)
    parent_col = getattr(model, parent)
    for parent_id, cited in by_parent.items():
        kept = min(cited, key=lambda link: (link.position, link.source_id != survivor.id))
        dropped = [link.source_id for link in cited if link is not kept]
        if dropped:
            db.execute(delete(model).where(parent_col == parent_id, model.source_id.in_(dropped)))
            result.citations_dropped += len(dropped)
        if kept.source_id != survivor.id:
            db.execute(
                update(model)
                .where(parent_col == parent_id, model.source_id == kept.source_id)
                .values(source_id=survivor.id)
            )
            result.citations_moved += 1


def _repoint_duplicates(db: Session, of_ids: list[uuid.UUID], survivor: Source) -> int:
    return len(
        db.scalars(
            update(Source)
            .where(Source.duplicated_from_source_id.in_(of_ids), Source.id != survivor.id)
            .values(duplicated_from_source_id=survivor.id)
            .returning(Source.id)
        ).all()
    )


def _merge_group(
    db: Session,
    group: list[Source],
    event_links: list[EventSource],
    case_links: list[CaseSource],
    result: OwnerMerge,
) -> list[StoredObject]:
    survivor, merged = group[0], group[1:]
    merged_ids = [row.id for row in merged]
    group_ids = {row.id for row in group}
    if any(row.is_graphic for row in group) and not survivor.is_graphic:
        set_graphic(db, survivor, True)
    survivor.is_standalone = any(row.is_standalone for row in group)
    if survivor.osa_id is None:
        survivor.osa_id = next((row.osa_id for row in merged if row.osa_id is not None), None)
    if survivor.duplicated_from_source_id in group_ids:
        survivor.duplicated_from_source_id = None
    if survivor.duplicated_from_source_id is None:
        survivor.duplicated_from_source_id = next(
            (
                row.duplicated_from_source_id
                for row in merged
                if row.duplicated_from_source_id is not None
                and row.duplicated_from_source_id not in group_ids
            ),
            None,
        )
    kept_url = survivor.media.storage_url if survivor.media is not None else None
    files = media_objects(
        row.media for row in merged if row.media is not None and row.media.storage_url != kept_url
    )
    db.flush()

    _fold_links(db, EventSource, "event_id", survivor, event_links, result)
    _fold_links(db, CaseSource, "case_id", survivor, case_links, result)
    result.reports_moved += len(
        db.scalars(
            update(ContentReport)
            .where(ContentReport.source_id.in_(merged_ids))
            .values(source_id=survivor.id)
            .returning(ContentReport.id)
        ).all()
    )
    result.duplicates_repointed += _repoint_duplicates(db, merged_ids, survivor)
    db.execute(delete(Source).where(Source.id.in_(merged_ids)))
    result.groups += 1
    result.rows_merged += len(merged)
    return files


def _original_skip(original: Source | None, owner_id: uuid.UUID, db: Session) -> str | None:
    if (
        original is None
        or original.deleted_at is not None
        or original.owner is None
        or original.owner.deleted_at is not None
    ):
        return SKIP_ORIGINAL_DELETED
    if original.head_id is not None:
        return SKIP_ORIGINAL_SUPERSEDED
    if original.hidden_at is not None:
        return SKIP_ORIGINAL_WITHHELD
    if original.owner_id == owner_id:
        return SKIP_ORIGINAL_OWN
    if not db.scalar(
        select(exists().where(Source.id == original.id, *public_sources_criteria(None)))
    ):
        return SKIP_ORIGINAL_PRIVATE
    return None


def _cite_original(
    db: Session,
    duplicate: Source,
    original: Source | None,
    locked_events: set[uuid.UUID],
    locked_cases: set[uuid.UUID],
    result: OwnerMerge,
) -> tuple[str | None, list[StoredObject]]:
    """Move the citations of ``duplicate`` onto ``original`` and delete ``duplicate``, or say why not."""
    reason = _original_skip(original, result.owner_id, db)
    if reason is not None or original is None:
        return reason or SKIP_ORIGINAL_DELETED, []
    if _has_versions(db, [duplicate.id]):
        return SKIP_VERSIONS, []
    duplicate_events = list(
        db.scalars(select(EventSource).where(EventSource.source_id == duplicate.id))
    )
    duplicate_cases = list(
        db.scalars(select(CaseSource).where(CaseSource.source_id == duplicate.id))
    )
    if not duplicate_events and not duplicate_cases:
        return SKIP_UNCITED, []
    if _merge_key(read_content(duplicate)) != _merge_key(read_content(original)):
        return SKIP_DIFFERS, []
    if duplicate.osa_id is not None:
        return SKIP_DUPLICATE_OSA_ID, []
    if duplicate.is_graphic and not original.is_graphic:
        return SKIP_GRAPHIC, []
    if db.scalar(select(ContentReport.id).where(ContentReport.source_id == duplicate.id).limit(1)):
        return SKIP_REPORTED, []
    if any(link.event_id not in locked_events for link in duplicate_events) or any(
        link.case_id not in locked_cases for link in duplicate_cases
    ):
        return SKIP_BUSY, []
    event_ids = [link.event_id for link in duplicate_events]
    case_ids = [link.case_id for link in duplicate_cases]
    earlier = select(Source.id).where(Source.head_id == original.id)
    if db.scalar(
        select(EventSource.event_id)
        .where(EventSource.event_id.in_(event_ids), EventSource.source_id.in_(earlier))
        .limit(1)
    ):
        return SKIP_EARLIER_VERSION, []
    event_links = duplicate_events + list(
        db.scalars(
            select(EventSource).where(
                EventSource.source_id == original.id, EventSource.event_id.in_(event_ids)
            )
        )
    )
    case_links = duplicate_cases + list(
        db.scalars(
            select(CaseSource).where(
                CaseSource.source_id == original.id, CaseSource.case_id.in_(case_ids)
            )
        )
    )
    reason = _links_disagree(event_links, case_links)
    if reason is not None:
        return reason, []
    if _freed_files_shown(db, original, [duplicate]):
        return SKIP_PROOF, []
    kept_url = original.media.storage_url if original.media is not None else None
    files = media_objects(
        [duplicate.media]
        if duplicate.media is not None and duplicate.media.storage_url != kept_url
        else []
    )
    _fold_links(db, EventSource, "event_id", original, event_links, result)
    _fold_links(db, CaseSource, "case_id", original, case_links, result)
    result.duplicates_repointed += _repoint_duplicates(db, [duplicate.id], original)
    db.execute(delete(Source).where(Source.id == duplicate.id))
    result.duplicates_cited += 1
    return None, files


def _count_apart(groups: list[list[Source]], result: OwnerMerge) -> None:
    by_digest: dict[str, int] = defaultdict(int)
    by_url: dict[str, int] = defaultdict(int)
    for group in groups:
        row = group[0]
        if row.media is not None:
            by_digest[row.media.sha256] += 1
        for url in {link.url for link in row.links}:
            by_url[url] += 1
    for group in groups:
        row = group[0]
        if row.media is not None and by_digest[row.media.sha256] > 1:
            result.apart_by_digest += 1
        if any(by_url[link.url] > 1 for link in row.links):
            result.apart_by_url += 1


def merge_owner_sources(db: Session, owner_id: uuid.UUID, *, apply: bool) -> OwnerMerge:
    """Merge ``owner_id``'s identical sources, then turn their duplicates that hold
    the content of their original into citations of it, in one transaction.

    Locks as the write paths do, events before sources: the citing events, the citing cases,
    the reports on the rows, the rows, then the originals of the duplicates. With ``apply`` false
    the transaction rolls back and the result tells what a run with ``apply`` would do.
    """
    result = OwnerMerge(owner_id=owner_id)
    try:
        ids = list(db.scalars(select(Source.id).where(*_candidates(owner_id))))
        citing = select(EventSource.event_id).where(EventSource.source_id.in_(ids))
        locked_events = {
            event.id for event in lock_row(db, Event, Event.id.in_(citing)).order_by(Event.id)
        }
        shelving = select(CaseSource.case_id).where(CaseSource.source_id.in_(ids))
        locked_cases = {
            case.id for case in lock_row(db, Case, Case.id.in_(shelving)).order_by(Case.id)
        }
        lock_row(db, ContentReport, ContentReport.source_id.in_(ids)).order_by(
            ContentReport.id
        ).all()
        rows = (
            lock_row(db, Source, Source.id.in_(ids), *_candidates(owner_id))
            .options(*SOURCE_RELATIONS)
            .order_by(Source.id)
            .all()
        )
        groups = _group(rows)
        _count_apart(groups, result)
        objects: list[StoredObject] = []
        merged: set[uuid.UUID] = set()
        for group in groups:
            if len(group) < 2:
                continue
            group_ids = [row.id for row in group]
            event_links = list(
                db.scalars(select(EventSource).where(EventSource.source_id.in_(group_ids)))
            )
            case_links = list(
                db.scalars(select(CaseSource).where(CaseSource.source_id.in_(group_ids)))
            )
            reason = (
                SKIP_BUSY
                if any(link.event_id not in locked_events for link in event_links)
                or any(link.case_id not in locked_cases for link in case_links)
                else _skip_reason(db, group, event_links, case_links)
            )
            if reason is not None:
                result.skipped.append(SkippedGroup(owner_id, group_ids, reason))
                continue
            objects += _merge_group(db, group, event_links, case_links, result)
            merged.update(row.id for row in group[1:])
        duplicates = [
            row
            for row in rows
            if row.id not in merged and row.duplicated_from_source_id is not None
        ]
        originals = {
            row.id: row
            for row in lock_row(
                db,
                Source,
                Source.id.in_([row.duplicated_from_source_id for row in duplicates]),
            )
            .options(*SOURCE_RELATIONS)
            .order_by(Source.id)
        }
        for row in duplicates:
            original_id = row.duplicated_from_source_id
            assert original_id is not None
            reason, files = _cite_original(
                db, row, originals.get(original_id), locked_events, locked_cases, result
            )
            if reason is not None:
                result.duplicates_skipped.append(
                    SkippedGroup(owner_id, [row.id, original_id], reason)
                )
            objects += files
        db.flush()
        by_url = {obj.storage_url: obj for obj in objects}
        result.objects_freed = len(unreferenced(db, by_url))
        if not apply:
            db.rollback()
            return result
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.expire_all()
    if by_url:
        sweep_unreferenced(db, by_url.values(), context=f"source merge of owner {owner_id}")
    return result
