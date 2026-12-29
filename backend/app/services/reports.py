"""Content report creation and queue listing."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, NamedTuple

from fastapi import BackgroundTasks
from sqlalchemy import ColumnElement, func
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.errors import AssistRunNotFoundError, CodedError, EventNotFoundError
from app.models.assist_run import AssistRun
from app.models.case import Case
from app.models.content_report import ContentReport
from app.models.event import Event
from app.models.site import Site
from app.models.source import Source
from app.models.user import User
from app.schemas.report import ContentReportCreate
from app.services import email
from app.services.assist_reads import visible_runs
from app.services.case_reads import visible_cases
from app.services.cases import CaseNotFoundError
from app.services.event_filters import visible_events
from app.services.sites.errors import SiteNotFoundError
from app.services.sites.reads import visible_sites
from app.services.sources import SourceNotFoundError, reportable_sources


class ReportError(CodedError):
    code: str
    status_code = 400


class ReportNotFoundError(ReportError):
    code = "report_not_found"
    status_code = 404


class ReportAlreadyResolvedError(ReportError):
    code = "report_already_resolved"
    status_code = 409


class ReportTargetGoneError(ReportError):
    code = "report_target_gone"
    status_code = 409


class ReportVerdictNotApplicableError(ReportError):
    code = "report_verdict_not_applicable"
    status_code = 409


class _Target(NamedTuple):
    model: Any
    title: Any
    visible: Callable[[], tuple[ColumnElement[bool], ...]]
    not_found: type[CodedError]
    not_found_message: str


# Each kind files against ``ContentReport.<kind>_id`` (``ck_content_reports_one_target``).
TARGETS: dict[str, _Target] = {
    "event": _Target(Event, Event.title, visible_events, EventNotFoundError, "Event not found"),
    "case": _Target(
        Case,
        Case.title,
        visible_cases,
        CaseNotFoundError,
        "Case not found",
    ),
    "site": _Target(Site, Site.name, visible_sites, SiteNotFoundError, "Site not found"),
    "source": _Target(
        Source,
        Source.title,
        reportable_sources,
        SourceNotFoundError,
        "Source not found",
    ),
    "assist_run": _Target(
        AssistRun,
        func.coalesce(AssistRun.title, AssistRun.source_url, "Assist run"),
        lambda: visible_runs(None),
        AssistRunNotFoundError,
        "Assist run not found.",
    ),
}


def create_report(
    db: Session,
    *,
    body: ContentReportCreate,
    reporter: User | None,
    background_tasks: BackgroundTasks,
) -> ContentReport:
    """File one report against a target a reader can see, or raise the target's not-found error."""
    kind, target_id = body.kind, body.target_id
    target = TARGETS[kind]
    visible = (
        db.query(target.model.id, target.title.label("title"))
        .filter(target.model.id == target_id, *target.visible())
        .first()
    )
    if visible is None:
        raise target.not_found(target.not_found_message)

    report = ContentReport(
        reason=body.reason,
        details=body.details,
        reporter_id=reporter.id if reporter is not None else None,
        reporter_name=body.reporter_name,
        reporter_email=body.reporter_email,
        good_faith_confirmed=body.good_faith_confirmed,
        **{f"{kind}_id": target_id},
    )
    db.add(report)
    db.commit()

    target_label = kind.replace("_", " ")
    address = settings.report_notify_email
    if address:
        message = email.content_report_email(
            to=address,
            target=target_label,
            target_id=str(target_id),
            target_title=visible.title,
            reason=report.reason,
            details=report.details,
            reporter=(reporter and reporter.username) or "anonymous",
            created_at=report.created_at,
            reporter_name=report.reporter_name,
            reporter_email=report.reporter_email,
            good_faith_confirmed=report.good_faith_confirmed,
            anonymous_csam=body.anonymous_csam,
        )
        background_tasks.add_task(
            email.send_best_effort,
            message,
            what=f"content report notification for report {report.id}",
        )
    if report.reporter_email:
        receipt = email.content_report_receipt_email(
            to=report.reporter_email,
            report_id=str(report.id),
            target=target_label,
            target_id=str(target_id),
            target_title=visible.title,
            reason=report.reason,
            created_at=report.created_at,
        )
        background_tasks.add_task(
            email.send_best_effort,
            receipt,
            what=f"content report receipt for report {report.id}",
        )
    return report


REPORT_LOADS = (
    joinedload(ContentReport.event).joinedload(Event.owner),
    joinedload(ContentReport.case).joinedload(Case.owner),
    joinedload(ContentReport.site).joinedload(Site.owner),
    joinedload(ContentReport.source).joinedload(Source.owner),
    joinedload(ContentReport.assist_run).joinedload(AssistRun.user),
)


def list_reports(
    db: Session, *, page: int, per_page: int, open_only: bool = False
) -> tuple[list[ContentReport], int]:
    """``ix_content_reports_queue`` carries the three order expressions in this order."""
    base = db.query(ContentReport)
    if open_only:
        base = base.filter(ContentReport.resolved_at.is_(None))
    total = base.with_entities(func.count(ContentReport.id)).scalar() or 0
    rows = (
        base.options(*REPORT_LOADS)
        .order_by(
            ContentReport.resolved_at.isnot(None),
            ContentReport.created_at.desc(),
            ContentReport.id.desc(),
        )
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )
    return rows, total
