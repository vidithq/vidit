"""Assist run visibility, filtering and public cards shared by profiles, feed and search."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Date, case, exists, false, func, literal, or_, select
from sqlalchemy.orm import Query as SAQuery
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models.assist_run import AssistOutcome, AssistRun
from app.models.event import Event
from app.models.media import Media
from app.models.source import EventSource, Source, event_source_order
from app.models.user import User
from app.schemas.admin import AdminUserAssistQuotaRead
from app.schemas.assist import AssistRunAuthorRead, AssistRunListItem, AssistRunMediaRead
from app.services.case_reads import visible_source_predicate
from app.services.event_filters import EventFilters, owner_username_matches
from app.services.storage import get_storage

# Cap per-user, per-mode daily quota exemptions so repeated multi-location or
# failing submissions cannot bypass personal limits indefinitely.
ASSIST_DAILY_QUOTA_EXEMPT_CAP = 5


def is_configured() -> bool:
    return bool(
        settings.geolocation_assist_url.strip() and settings.geolocation_assist_secret.strip()
    )


def utc_day_window(now: datetime) -> tuple[datetime, datetime]:
    day_start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return day_start, day_start + timedelta(days=1)


def user_daily_runs_filter(user: User, day_start: datetime) -> ColumnElement[bool]:
    """Filter ``AssistRun`` rows in ``user``'s active UTC-day quota window."""
    reset_at = user.assist_quota_reset_at
    if reset_at is not None and reset_at > day_start:
        return AssistRun.created_at > reset_at
    return AssistRun.created_at >= day_start


def quota_exempt_run_predicate() -> ColumnElement[bool]:
    """Runs exempt from personal daily Assist quota (up to the daily exemption cap)."""
    return or_(
        AssistRun.status == "failed",
        (AssistRun.status == "succeeded") & (AssistRun.outcome == "multiple_locations"),
    )


def effective_daily_quota_used(total_runs: int, exempt_runs: int) -> int:
    """Return quota used after exempting up to ``ASSIST_DAILY_QUOTA_EXEMPT_CAP`` runs."""
    return max(0, total_runs - min(exempt_runs, ASSIST_DAILY_QUOTA_EXEMPT_CAP))


def user_daily_quota_for_user(
    db: Session,
    user: User,
    *,
    day_start: datetime,
) -> tuple[int, int]:
    """Return ``(geolocate_used, prove_used)`` for one user in the active UTC-day window."""
    exempt_expr = func.coalesce(
        func.sum(case((quota_exempt_run_predicate(), 1), else_=0)),
        0,
    )
    rows = (
        db.query(AssistRun.mode, func.count(AssistRun.id), exempt_expr)
        .filter(AssistRun.user_id == user.id, user_daily_runs_filter(user, day_start))
        .group_by(AssistRun.mode)
        .all()
    )
    geolocate_used = 0
    prove_used = 0
    for mode, total, exempt in rows:
        used = effective_daily_quota_used(int(total), int(exempt))
        if mode == "geolocate":
            geolocate_used = used
        elif mode == "prove":
            prove_used = used
    return geolocate_used, prove_used


def user_daily_quota_counts(
    db: Session,
    users: list[User],
    *,
    now: datetime | None = None,
) -> dict[uuid.UUID, tuple[int, int]]:
    """Return ``(geolocate_used, prove_used)`` per user for the active UTC-day quota window."""
    if not users:
        return {}
    day_start, _ = utc_day_window(now or datetime.now(UTC))
    user_ids = [u.id for u in users]
    exempt_expr = func.coalesce(
        func.sum(case((quota_exempt_run_predicate(), 1), else_=0)),
        0,
    )
    rows = (
        db.query(
            AssistRun.user_id,
            AssistRun.mode,
            func.count(AssistRun.id),
            exempt_expr,
        )
        .join(User, User.id == AssistRun.user_id)
        .filter(
            AssistRun.user_id.in_(user_ids),
            AssistRun.created_at >= day_start,
            or_(
                User.assist_quota_reset_at.is_(None),
                User.assist_quota_reset_at <= day_start,
                AssistRun.created_at > User.assist_quota_reset_at,
            ),
        )
        .group_by(AssistRun.user_id, AssistRun.mode)
        .all()
    )
    counts: dict[uuid.UUID, list[int]] = {u.id: [0, 0] for u in users}
    for uid, mode, total, exempt in rows:
        bucket = counts.get(uid)
        if bucket is None:
            continue
        used = effective_daily_quota_used(int(total), int(exempt))
        if mode == "geolocate":
            bucket[0] = used
        elif mode == "prove":
            bucket[1] = used
    return {uid: (vals[0], vals[1]) for uid, vals in counts.items()}


def user_assist_quota_reads(
    db: Session,
    users: list[User],
    *,
    now: datetime | None = None,
) -> dict[uuid.UUID, AdminUserAssistQuotaRead]:
    """Build per-user daily Assist quota snapshots for admin user listings."""
    counts = user_daily_quota_counts(db, users, now=now)
    geo_limit = settings.geolocation_assist_daily_geolocate_limit
    prove_limit = settings.geolocation_assist_daily_prove_limit
    return {
        uid: AdminUserAssistQuotaRead(
            geolocate_used=geo_used,
            geolocate_limit=geo_limit,
            prove_used=prove_used,
            prove_limit=prove_limit,
        )
        for uid, (geo_used, prove_used) in counts.items()
    }


def user_can_use_assist(user: User | None) -> bool:
    if not is_configured():
        return False
    allowlist = settings.geolocation_assist_allowlist
    if not allowlist:
        return True
    if user is None:
        return False
    return bool(user.is_admin or user.username.lower() in allowlist)


def viewer_can_read_runs(viewer: User | None) -> bool:
    return not settings.geolocation_assist_allowlist or user_can_use_assist(viewer)


def visible_runs(viewer: User | None) -> tuple[ColumnElement[bool], ...]:
    """The runs ``viewer`` reads: a withheld run stays readable for an admin only."""
    if viewer is not None and viewer.is_admin:
        return ()
    return (AssistRun.hidden_at.is_(None),)


RUN_FILTERS = ("status", "author", "media", "submitted_from", "submitted_to")


def public_run_criteria() -> tuple[ColumnElement[bool], ...]:
    return (*visible_runs(None), AssistRun.user.has(User.deleted_at.is_(None)))


def public_runs(db: Session, *, viewer: User | None, filters: EventFilters) -> SAQuery | None:
    """The feed and search exclude withheld runs even for admins."""
    if filters.active_beyond(*RUN_FILTERS) or not viewer_can_read_runs(viewer):
        return None
    runs = db.query(AssistRun).filter(*public_run_criteria())
    if filters.author:
        runs = runs.filter(AssistRun.user.has(owner_username_matches(filters.author)))
    if filters.media:
        kinds = filters.media
        runs = runs.filter(
            or_(
                *(AssistRun.source_media.contains([{"kind": kind}]) for kind in kinds),
                AssistRun.source_id.in_(
                    select(Source.id).where(
                        visible_source_predicate(viewer, allow_removed_for_owner=True),
                        Source.media.has(Media.kind.in_(kinds)),
                    )
                ),
                AssistRun.proof_image_key.is_not(None) if "image" in kinds else false(),
            )
        )
    return filters.apply_submitted(runs, AssistRun.created_at)


def run_is_graphic() -> ColumnElement[bool]:
    return or_(
        exists().where(Source.id == AssistRun.source_id, Source.is_graphic),
        exists().where(Event.id == AssistRun.published_event_id, Event.is_graphic),
    )


def with_run_dates(events: SAQuery, runs: SAQuery | None) -> SAQuery:
    """Runs have an added date but no event date."""
    dates = events.with_entities(
        Event.occurred_date.label("occurred_date"), Event.created_at.label("created_at")
    )
    if runs is None:
        return dates
    return dates.union_all(runs.with_entities(literal(None, Date), AssistRun.created_at))


def stored_source_media(run: AssistRun) -> list[dict[str, Any]]:
    return [
        entry
        for entry in run.source_media or ()
        if isinstance(entry, Mapping)
        and isinstance(entry.get("key"), str)
        and entry.get("kind") in ("image", "video")
    ]


def _author_read(user: User) -> AssistRunAuthorRead:
    return AssistRunAuthorRead(username=user.username, avatar_url=user.avatar_url)


def run_outcome(run: AssistRun) -> AssistOutcome | None:
    # Earlier providers could return a search circle during target verification.
    return "none" if run.mode == "prove" and run.outcome == "area" else run.outcome


def _to_list_item(
    run: AssistRun,
    *,
    source_media: list[AssistRunMediaRead] | None = None,
) -> AssistRunListItem:
    storage = get_storage()
    return AssistRunListItem(
        id=run.id,
        mode=run.mode,
        status=run.status,
        outcome=run_outcome(run),
        has_unverified_location=bool(
            run.outcome == "none" and (run.result_summary or {}).get("proof_retry_until")
        ),
        title=run.title,
        source_kind=run.source_kind,
        source_url=run.source_url,
        thumbnail_url=(
            storage.public_url(run.thumbnail_key)
            if run.thumbnail_key and (run.source_kind != "source" or source_media)
            else None
        ),
        proof_image_url=storage.public_url(run.proof_image_key) if run.proof_image_key else None,
        source_media=source_media or [],
        author=_author_read(run.user),
        published_event_id=run.published_event_id,
        duration_s=run.duration_s,
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


def _resolve_runs_source_media_map(
    db: Session, runs: list[AssistRun], *, viewer: User | None
) -> dict[uuid.UUID, list[AssistRunMediaRead]]:
    """Batch-resolve the source media URLs and kinds of assist runs."""
    if not runs:
        return {}

    storage = get_storage()
    resolved: dict[uuid.UUID, list[AssistRunMediaRead]] = {}
    unresolved: list[AssistRun] = []
    for run in runs:
        stored = stored_source_media(run)
        if stored:
            resolved[run.id] = [
                AssistRunMediaRead(
                    url=storage.public_url(entry["key"]),
                    kind=entry["kind"],
                    source_index=entry.get("source_index", index),
                    source_url=entry.get("source_url"),
                )
                for index, entry in enumerate(stored)
            ]
        else:
            unresolved.append(run)

    if not unresolved:
        return resolved

    source_ids = {r.source_id for r in unresolved if r.source_id is not None}
    sources_by_id: dict[uuid.UUID, Source] = {}
    if source_ids:
        sources_by_id = {
            source.id: source
            for source in db.query(Source)
            .options(joinedload(Source.media))
            .filter(
                Source.id.in_(source_ids),
                visible_source_predicate(viewer, allow_removed_for_owner=True),
            )
        }

    event_ids = {
        r.published_event_id
        for r in unresolved
        if r.published_event_id is not None and r.source_id not in sources_by_id
    }
    sources_by_event: dict[uuid.UUID, Source] = {}
    if event_ids:
        is_admin = bool(viewer is not None and viewer.is_admin)
        for link in (
            db.query(EventSource)
            .options(joinedload(EventSource.source).joinedload(Source.media))
            .filter(EventSource.event_id.in_(event_ids))
            .order_by(EventSource.event_id, *event_source_order())
            .all()
        ):
            if link.event_id in sources_by_event or link.source is None:
                continue
            cand = link.source
            if is_admin or (cand.deleted_at is None and cand.hidden_at is None):
                sources_by_event[link.event_id] = cand

    for run in unresolved:
        src = sources_by_id.get(run.source_id) if run.source_id is not None else None
        if src is None and run.published_event_id is not None:
            src = sources_by_event.get(run.published_event_id)
        if src is not None and src.media is not None and src.media.kind in ("image", "video"):
            resolved[run.id] = [AssistRunMediaRead(url=src.media.storage_url, kind=src.media.kind)]
        else:
            resolved[run.id] = []
    return resolved


def build_run_list(
    db: Session, rows: list[AssistRun], *, viewer: User | None
) -> list[AssistRunListItem]:
    media_map = _resolve_runs_source_media_map(db, rows, viewer=viewer)
    return [_to_list_item(row, source_media=media_map.get(row.id)) for row in rows]
