"""Content moderation actions: takedowns, graphic flags, report verdicts, version redaction."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.cache import invalidate_points
from app.errors import (
    AssistRunNotFoundError,
    CodedError,
    EventNotFoundError,
    VersionNotFoundError,
)
from app.models.assist_run import AssistRun
from app.models.audit_log import (
    ACTION_ASSIST_RUN_HIDDEN,
    ACTION_ASSIST_RUN_RESTORED,
    ACTION_CASE_ERASED,
    ACTION_CASE_HIDDEN,
    ACTION_CASE_RESTORED,
    ACTION_EVENT_HIDDEN,
    ACTION_EVENT_MARKED_GRAPHIC,
    ACTION_EVENT_UNHIDDEN,
    ACTION_EVENT_UNMARKED_GRAPHIC,
    ACTION_EVENT_VERSION_REDACTED,
    ACTION_REPORT_RESOLVED,
    ACTION_SITE_HIDDEN,
    ACTION_SITE_RESTORED,
    ACTION_SOURCE_HIDDEN,
    ACTION_SOURCE_MARKED_GRAPHIC,
    ACTION_SOURCE_RESTORED,
    AuditLog,
)
from app.models.case import Case
from app.models.content_report import ContentReport, ContentReportResolution
from app.models.event import Event, EventVersion
from app.models.site import Site
from app.models.source import EventSource, Source
from app.services import email, versions
from app.services.audit import log_admin_event
from app.services.cases import CaseNotFoundError, erase_if_released
from app.services.event_filters import published_events
from app.services.events.sources import (
    keep_written_at,
    meets_publish_floor,
    set_graphic,
    shown_event_sources,
    source_versions,
)
from app.services.evidence_intake import (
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
from app.services.sources import SourceNotFoundError


def move_takedown(
    db: Session,
    *,
    row: Event | Case | Site | Source | AssistRun,
    hidden: bool,
    actor_id: uuid.UUID,
    source: Source | None = None,
) -> bool:
    """Stamp or clear one row's ``hidden_at`` and file an audit row (no commit). A source moves
    with every version of it, and with the published events it holds up (:func:`_follow_source`).
    ``source`` names the source that moves an event, which the event's audit row records.

    A moderator who withholds an event a source already withheld files an audit row of their
    own, so restoring the source leaves the event withheld."""
    if hidden == (row.hidden_at is not None):
        if hidden and source is None and isinstance(row, Event) and _source_withheld(db, row.id):
            log_admin_event(
                db, actor_id=actor_id, action=ACTION_EVENT_HIDDEN, target={"event_id": str(row.id)}
            )
        return False
    row.hidden_at = datetime.now(UTC) if hidden else None
    if isinstance(row, Source):
        for version in source_versions(db, row):
            version.hidden_at = row.hidden_at
            keep_written_at(version)
    target: dict[str, str]
    if isinstance(row, Event):
        action = ACTION_EVENT_HIDDEN if hidden else ACTION_EVENT_UNHIDDEN
        target = {"event_id": str(row.id)}
        if source is not None:
            target["source_id"] = str(source.id)
    elif isinstance(row, Case):
        action = ACTION_CASE_HIDDEN if hidden else ACTION_CASE_RESTORED
        target = {"case_id": str(row.id), "title": row.title}
    elif isinstance(row, Source):
        action = ACTION_SOURCE_HIDDEN if hidden else ACTION_SOURCE_RESTORED
        target = {"source_id": str(row.id), "title": row.title}
    elif isinstance(row, Site):
        action = ACTION_SITE_HIDDEN if hidden else ACTION_SITE_RESTORED
        target = {"site_id": str(row.id), "name": row.name}
    else:
        action = ACTION_ASSIST_RUN_HIDDEN if hidden else ACTION_ASSIST_RUN_RESTORED
        target = {"assist_run_id": str(row.id)}
    log_admin_event(
        db,
        actor_id=actor_id,
        action=action,
        target=target,
    )
    if isinstance(row, Source):
        _follow_source(db, row, actor_id=actor_id)
    return True


def _withheld_by_source(db: Session, event_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """The events among ``event_ids`` whose latest takedown a withheld source made."""
    event_id = AuditLog.target["event_id"].as_string()
    latest = (
        select(event_id.label("event_id"), AuditLog.target["source_id"].as_string().label("by"))
        .where(AuditLog.action == ACTION_EVENT_HIDDEN, event_id.in_([str(i) for i in event_ids]))
        .order_by(event_id, AuditLog.created_at.desc(), AuditLog.id.desc())
        .distinct(event_id)
        .subquery()
    )
    return {
        uuid.UUID(row_id)
        for row_id in db.scalars(select(latest.c.event_id).where(latest.c.by.is_not(None)))
    }


def _source_withheld(db: Session, event_id: uuid.UUID) -> bool:
    return event_id in _withheld_by_source(db, [event_id])


def _follow_source(db: Session, source: Source, *, actor_id: uuid.UUID) -> None:
    """Withhold each published event that ``source``, now withheld, leaves below the evidence
    floor for readers, or restore each event a withheld source took down once it meets the floor
    again. An event a moderator withheld stays withheld.

    Locks the events without waiting: a write holds its event before the source, so a busy one
    answers ``409 lock_timeout``."""
    withheld = source.hidden_at is not None
    versions = [version.id for version in source_versions(db, source)]
    events = (
        lock_row(
            db,
            Event,
            Event.id.in_(select(EventSource.event_id).where(EventSource.source_id.in_(versions))),
            Event.deleted_at.is_(None),
            published_events(),
            Event.hidden_at.is_(None) if withheld else Event.hidden_at.is_not(None),
            nowait=True,
        )
        .order_by(Event.id)
        .all()
    )
    if not withheld:
        followed = _withheld_by_source(db, [event.id for event in events])
        events = [event for event in events if event.id in followed]
    for event in events:
        readable = [
            (es.role, es.source.media is not None) for es in shown_event_sources(event, None)
        ]
        if meets_publish_floor(readable) != withheld:
            move_takedown(db, row=event, hidden=withheld, actor_id=actor_id, source=source)


_TAKEDOWN_NOT_FOUND: dict[type[Case | Site | Source | AssistRun], tuple[type[CodedError], str]] = {
    Case: (CaseNotFoundError, "Case not found"),
    Site: (SiteNotFoundError, "Site not found"),
    Source: (SourceNotFoundError, "Source not found"),
    AssistRun: (AssistRunNotFoundError, "Assist run not found."),
}


def set_takedown[T: (Case, Site, Source, AssistRun)](
    db: Session, model: type[T], row_id: uuid.UUID, *, hidden: bool, actor_id: uuid.UUID
) -> T:
    """Move one row's takedown either way, by id, under lock. A source moves with every version
    of it, whichever version ``row_id`` names, and with the events it holds up."""
    row = lock_row(db, model, model.id == row_id).first()
    if row is None:
        error, message = _TAKEDOWN_NOT_FOUND[model]
        raise error(message)
    moved = move_takedown(db, row=row, hidden=hidden, actor_id=actor_id)
    db.commit()
    if moved and isinstance(row, Source):
        invalidate_points()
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


def _report_target_summary(
    db: Session, report: ContentReport
) -> tuple[str, str | None, str | None]:
    """Return ``(target_label, target_id, target_title)`` for decision emails before erasure."""
    if report.event_id is not None:
        title = db.scalar(select(Event.title).where(Event.id == report.event_id))
        return "event", str(report.event_id), title
    if report.case_id is not None:
        title = db.scalar(select(Case.title).where(Case.id == report.case_id))
        return "case", str(report.case_id), title
    if report.site_id is not None:
        title = db.scalar(select(Site.name).where(Site.id == report.site_id))
        return "site", str(report.site_id), title
    if report.source_id is not None:
        title = db.scalar(select(Source.title).where(Source.id == report.source_id))
        return "source", str(report.source_id), title
    if report.assist_run_id is not None:
        row = db.execute(
            select(AssistRun.title, AssistRun.source_url).where(
                AssistRun.id == report.assist_run_id
            )
        ).first()
        title = (row.title or row.source_url or "Assist run") if row is not None else None
        return "assist run", str(report.assist_run_id), title
    return "item", None, None


def resolve_report(
    db: Session,
    *,
    report_id: uuid.UUID,
    resolution: ContentReportResolution,
    actor_id: uuid.UUID,
    resolution_note: str | None = None,
    background_tasks: BackgroundTasks | None = None,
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
    run: AssistRun | None = None
    if report.assist_run_id is not None and resolution != "dismissed":
        run = lock_row(db, AssistRun, AssistRun.id == report.assist_run_id).one()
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
                hidden_changed = move_takedown(db, row=source, hidden=True, actor_id=actor_id)
        elif case is not None or site is not None or run is not None:
            if resolution == "marked_graphic":
                raise ReportVerdictNotApplicableError(
                    "Only an event or source carries footage, so only one can be marked graphic"
                )
            if case is not None:
                move_takedown(db, row=case, hidden=True, actor_id=actor_id)
            elif site is not None:
                move_takedown(db, row=site, hidden=True, actor_id=actor_id)
            elif run is not None:
                move_takedown(db, row=run, hidden=True, actor_id=actor_id)
        else:
            raise ReportTargetGoneError(
                "The reported item was deleted, so this report can only be dismissed"
            )

    target_label, target_id, target_title = (
        _report_target_summary(db, report) if report.reporter_email else ("item", None, None)
    )
    ids = {f"{kind}_id": getattr(report, f"{kind}_id") for kind in TARGETS}
    report.resolved_at = datetime.now(UTC)
    report.resolution = resolution
    report.resolution_note = resolution_note
    report.resolved_by_id = actor_id
    audit_target: dict[str, object] = {
        "report_id": str(report.id),
        **{key: str(value) if value is not None else None for key, value in ids.items()},
        "resolution": resolution,
    }
    if resolution_note is not None:
        audit_target["resolution_note"] = resolution_note
    log_admin_event(
        db,
        actor_id=actor_id,
        action=ACTION_REPORT_RESOLVED,
        target=audit_target,
    )
    if case is not None:
        erased = {"case_id": str(case.id), "title": case.title}
        if erase_if_released(db, case=case):
            log_admin_event(db, actor_id=actor_id, action=ACTION_CASE_ERASED, target=erased)
            if target_id == str(case.id):
                target_id = None
    db.commit()
    if hidden_changed:
        invalidate_points()

    resolved = (
        db.query(ContentReport).options(*REPORT_LOADS).filter(ContentReport.id == report_id).one()
    )
    if (
        background_tasks is not None
        and resolved.reporter_email
        and resolved.resolved_at is not None
    ):
        notice = email.content_report_resolution_email(
            to=resolved.reporter_email,
            report_id=str(resolved.id),
            target=target_label,
            target_id=target_id,
            target_title=target_title,
            reason=resolved.reason,
            resolution=resolution,
            resolution_note=resolved.resolution_note,
            resolved_at=resolved.resolved_at,
        )
        background_tasks.add_task(
            email.send_best_effort,
            notice,
            what=f"content report resolution for report {resolved.id}",
        )
    return resolved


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
        invalidate_points()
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
