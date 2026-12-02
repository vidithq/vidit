"""Merge the sources of one owner that hold the same content onto one row.

Two live, non-site heads of one owner merge when :func:`events.sources.read_content` reads the
same content off both, their files compared by digest rather than by stored object. The oldest
row survives and takes every citation of the others; the others are deleted, and the stored
objects nothing names any more are swept after the commit.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlalchemy import delete, select, text, update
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

SKIP_VERSIONS = "a row has superseded versions"
SKIP_OSA_IDS = "the rows carry different OSA ids"
SKIP_ROLES = "an event cites two rows under different roles"
SKIP_CASE_FIELDS = "a case cites two rows with different OSA fields"
SKIP_PROOF = "a proof displays the file of a row to delete"
SKIP_BUSY = "a write cited these sources during the run"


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
    copies_repointed: int = 0
    objects_freed: int = 0
    skipped: list[SkippedGroup] = field(default_factory=list)
    # Content groups that share a file digest, or a link URL, with another content group.
    apart_by_digest: int = 0
    apart_by_url: int = 0


def _merge_key(content: SourceContent) -> SourceContent:
    """``content`` with its file named by digest: the stored object a copy names is not content."""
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
    """The owners holding at least two live, non-site heads."""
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
        .having(text("count(*) > 1"))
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


def _skip_reason(
    db: Session,
    group: list[Source],
    event_links: list[EventSource],
    case_links: list[CaseSource],
) -> str | None:
    ids = [row.id for row in group]
    if db.scalar(select(Source.id).where(Source.head_id.in_(ids)).limit(1)) is not None:
        return SKIP_VERSIONS
    if len({row.osa_id for row in group if row.osa_id is not None}) > 1:
        return SKIP_OSA_IDS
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
    survivor = group[0]
    kept_url = survivor.media.storage_url if survivor.media is not None else None
    urls = [
        row.media.storage_url
        for row in group[1:]
        if row.media is not None and row.media.storage_url != kept_url
    ]
    if _shown_in_proof(db, urls):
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
    if survivor.copied_from_source_id in group_ids:
        survivor.copied_from_source_id = None
    if survivor.copied_from_source_id is None:
        survivor.copied_from_source_id = next(
            (
                row.copied_from_source_id
                for row in merged
                if row.copied_from_source_id is not None
                and row.copied_from_source_id not in group_ids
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
    result.copies_repointed += len(
        db.scalars(
            update(Source)
            .where(Source.copied_from_source_id.in_(merged_ids), Source.id != survivor.id)
            .values(copied_from_source_id=survivor.id)
            .returning(Source.id)
        ).all()
    )
    db.execute(delete(Source).where(Source.id.in_(merged_ids)))
    result.groups += 1
    result.rows_merged += len(merged)
    return files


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
    """Merge ``owner_id``'s sources that hold the same content, in one transaction.

    Locks as the write paths do, events before sources: the citing events, the citing cases,
    the reports on the rows, then the rows. With ``apply`` false the transaction rolls back and
    the result tells what a run with ``apply`` would do.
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
