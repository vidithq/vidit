"""Content moderation actions: takedowns, graphic flags, report verdicts, version redaction."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session, joinedload

from app.cache import points_cache
from app.errors import CodedError, EventNotFoundError, VersionNotFoundError
from app.models.audit_log import (
    ACTION_CASE_ERASED,
    ACTION_EVENT_MARKED_GRAPHIC,
    ACTION_EVENT_UNMARKED_GRAPHIC,
    ACTION_EVENT_VERSION_REDACTED,
    ACTION_REPORT_RESOLVED,
    ACTION_SOURCE_MARKED_GRAPHIC,
)
from app.models.case import Case
from app.models.content_report import ContentReport, ContentReportResolution
from app.models.event import Event, EventVersion
from app.models.site import Site
from app.models.source import Source
from app.services import versions
from app.services.audit import log_admin_event
from app.services.cases import CaseNotFoundError, erase_if_released
from app.services.events.sources import set_graphic, source_versions
from app.services.evidence_intake import (
    StoredObject,
    orphaned_source_media,
    prune_unreferenced_proof_media,
    sweep_snapshot_media,
    sweep_unreferenced,
)
from app.services.reports import (
    REPORT_LOADS,
    TARGETS,
    ReportAlreadyResolvedError,
    ReportNotFoundError,
    ReportTargetGoneError,
    ReportVerdictNotApplicableError,
)
from app.services.row_locks import lock_row
from app.services.sites.errors import SiteNotFoundError


def move_takedown(
    db: Session, *, row: Event | Case | Site | Source, hidden: bool, actor_id: uuid.UUID
) -> bool:
    """Stamp or clear one row's ``hidden_at`` and file an audit row (no commit). A source moves
    with every version of it."""
    if hidden == (row.hidden_at is not None):
        return False
    row.hidden_at = datetime.now(UTC) if hidden else None
    if isinstance(row, Source):
        for version in source_versions(db, row):
            version.hidden_at = row.hidden_at
    target: dict[str, str]
    if isinstance(row, Event):
        noun, restored, target = "event", "unhidden", {"event_id": str(row.id)}
    elif isinstance(row, Case):
        noun, restored = "case", "restored"
        target = {"case_id": str(row.id), "title": row.title}
    elif isinstance(row, Source):
        noun, restored = "source", "restored"
        target = {"source_id": str(row.id), "title": row.title}
    else:
        noun, restored, target = "site", "restored", {"site_id": str(row.id), "name": row.name}
    log_admin_event(
        db,
        actor_id=actor_id,
        action=f"{noun}_hidden" if hidden else f"{noun}_{restored}",
        target=target,
    )
    return True


_TAKEDOWN_NOT_FOUND: dict[type[Case | Site], tuple[type[CodedError], str]] = {
    Case: (CaseNotFoundError, "Case not found"),
    Site: (SiteNotFoundError, "Site not found"),
}


def set_takedown[T: (Case, Site)](
    db: Session, model: type[T], row_id: uuid.UUID, *, hidden: bool, actor_id: uuid.UUID
) -> T:
    """Move one row's takedown either way, by id, under lock."""
    row = lock_row(db, model, model.id == row_id).first()
    if row is None:
        error, message = _TAKEDOWN_NOT_FOUND[model]
        raise error(message)
    move_takedown(db, row=row, hidden=hidden, actor_id=actor_id)
    db.commit()
    return row


def _mark_graphic(db: Session, *, event: Event, actor_id: uuid.UUID, graphic: bool) -> bool:
    moved = [source for source in event.sources if source.is_graphic != graphic]
    if not moved:
        return False
    for source in moved:
        set_graphic(db, source, graphic)
    log_admin_event(
        db,
        actor_id=actor_id,
        action=ACTION_EVENT_MARKED_GRAPHIC if graphic else ACTION_EVENT_UNMARKED_GRAPHIC,
        target={"event_id": str(event.id)},
    )
    return True


def resolve_report(
    db: Session,
    *,
    report_id: uuid.UUID,
    resolution: ContentReportResolution,
    actor_id: uuid.UUID,
) -> ContentReport:
    """Close one report with a verdict, applying it to what the report names."""
    report = lock_row(db, ContentReport, ContentReport.id == report_id).first()
    if report is None:
        raise ReportNotFoundError("Report not found")
    if report.resolved_at is not None:
        raise ReportAlreadyResolvedError("This report is already resolved")

    hidden_changed = False
    case: Case | None = None
    if report.case_id is not None:
        case = lock_row(db, Case, Case.id == report.case_id).one()
    site: Site | None = None
    if report.site_id is not None and resolution != "dismissed":
        site = lock_row(db, Site, Site.id == report.site_id).one()
    source: Source | None = None
    if report.source_id is not None and resolution != "dismissed":
        source = lock_row(db, Source, Source.id == report.source_id).one()
    if resolution != "dismissed":
        if report.event_id is not None:
            event = lock_row(db, Event, Event.id == report.event_id).one()
            if resolution == "marked_graphic":
                _mark_graphic(db, event=event, actor_id=actor_id, graphic=True)
            elif resolution == "hidden":
                hidden_changed = move_takedown(db, row=event, hidden=True, actor_id=actor_id)
        elif source is not None:
            if resolution == "marked_graphic":
                if set_graphic(db, source, True):
                    log_admin_event(
                        db,
                        actor_id=actor_id,
                        action=ACTION_SOURCE_MARKED_GRAPHIC,
                        target={"source_id": str(source.id)},
                    )
            elif resolution == "hidden":
                move_takedown(db, row=source, hidden=True, actor_id=actor_id)
        elif case is not None or site is not None:
            if resolution == "marked_graphic":
                raise ReportVerdictNotApplicableError(
                    "Only an event or source carries footage, so only one can be marked graphic"
                )
            if case is not None:
                move_takedown(db, row=case, hidden=True, actor_id=actor_id)
            elif site is not None:
                move_takedown(db, row=site, hidden=True, actor_id=actor_id)
        else:
            raise ReportTargetGoneError(
                "The reported item was deleted, so this report can only be dismissed"
            )

    ids = {f"{kind}_id": getattr(report, f"{kind}_id") for kind in TARGETS}
    report.resolved_at = datetime.now(UTC)
    report.resolution = resolution
    report.resolved_by_id = actor_id
    log_admin_event(
        db,
        actor_id=actor_id,
        action=ACTION_REPORT_RESOLVED,
        target={
            "report_id": str(report.id),
            **{key: str(value) if value is not None else None for key, value in ids.items()},
            "resolution": resolution,
        },
    )
    case_sweep: list[StoredObject] = []
    if case is not None:
        erased = {"case_id": str(case.id), "title": case.title}
        released = erase_if_released(db, case=case)
        if released is not None:
            case_sweep = released
            log_admin_event(db, actor_id=actor_id, action=ACTION_CASE_ERASED, target=erased)
    db.commit()
    if hidden_changed:
        points_cache.invalidate()
    if case_sweep:
        sweep_unreferenced(db, case_sweep, context=f"report {report_id} case erase")
    return (
        db.query(ContentReport).options(*REPORT_LOADS).filter(ContentReport.id == report_id).one()
    )


def set_event_moderation(
    db: Session,
    *,
    event_id: uuid.UUID,
    is_graphic: bool | None,
    hidden: bool | None,
    actor_id: uuid.UUID,
) -> Event:
    """Apply an admin's moderation state to one event, with no report behind it."""
    event = lock_row(db, Event, Event.id == event_id, Event.deleted_at.is_(None)).first()
    if event is None:
        raise EventNotFoundError("Event not found")

    if is_graphic is not None:
        _mark_graphic(db, event=event, actor_id=actor_id, graphic=is_graphic)
    hidden_changed = (
        move_takedown(db, row=event, hidden=hidden, actor_id=actor_id)
        if hidden is not None
        else False
    )

    db.commit()
    if hidden_changed:
        points_cache.invalidate()
    return event


def redact_version(
    db: Session,
    *,
    actor_id: uuid.UUID,
    event_id: uuid.UUID,
    version_no: int,
) -> EventVersion:
    """Blank one filed version of an event in place, keeping its row and number."""
    event = lock_row(db, Event, Event.id == event_id, Event.deleted_at.is_(None)).first()
    if event is None:
        raise EventNotFoundError("Event not found")
    row = versions.get_version(db, EventVersion, event.id, version_no)
    if row is None:
        raise VersionNotFoundError("Version not found")
    superseded_sources = versions.source_media_of(row.snapshot)
    if not versions.redact_version(db, version=row, actor_id=actor_id):
        return row
    db.flush()

    removed_proofs = prune_unreferenced_proof_media(db, event)
    db.flush()
    freed_sources = orphaned_source_media(db, event, dropped=superseded_sources)
    log_admin_event(
        db,
        actor_id=actor_id,
        action=ACTION_EVENT_VERSION_REDACTED,
        target={
            "event_id": str(event.id),
            "version_no": version_no,
            "removed_media_count": len(removed_proofs) + len(freed_sources),
        },
    )
    row_id = row.id
    db.commit()

    context = f"event {event_id} version {version_no} redaction"
    sweep_unreferenced(db, removed_proofs, context=context)
    sweep_snapshot_media(freed_sources, context=context)
    return (
        db.query(EventVersion)
        .options(joinedload(EventVersion.edited_by))
        .filter(EventVersion.id == row_id)
        .one()
    )
