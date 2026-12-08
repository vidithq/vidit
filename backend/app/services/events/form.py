"""Shared validation, field writing, and evidence persistence for event write forms."""

from __future__ import annotations

from dataclasses import dataclass

from geoalchemy2.elements import WKBElement
from sqlalchemy.orm import Session

from app.cache import points_cache
from app.models.conflict import Conflict
from app.models.event import PUBLIC_STATUSES, Event
from app.models.tag import Tag
from app.models.user import User
from app.schemas.event import EventWriteBase
from app.services import uploads
from app.services.evidence_intake import attach_evidence_and_commit
from app.services.sanitize import extract_image_srcs, sanitize_html

from .errors import ConflictRequiredError, InvalidProofError, ProofImageRequiredError
from .queries import reload_event_detail
from .sources import PlannedSource, apply_sources, check_publish_floor, plan_sources, planned_floor


@dataclass(frozen=True)
class PreparedForm:
    proof: str | None
    tags: list[Tag]
    conflicts: list[Conflict]
    sources: list[PlannedSource]
    # Whether the event the form replaces had a public status before this write.
    was_public: bool


def _sanitize_proof(proof_data: str | None) -> str | None:
    if proof_data is None:
        return None
    try:
        return sanitize_html(proof_data)
    except ValueError as exc:
        raise InvalidProofError(str(exc)) from exc


def _require_conflict(conflicts: list[Conflict]) -> None:
    if not conflicts:
        raise ConflictRequiredError("A conflict is required")


def _require_proof_image(proof: str | None) -> None:
    if proof is None or not extract_image_srcs(proof):
        raise ProofImageRequiredError("At least one proof image is required")


def _resolve_tags(db: Session, tag_ids: list) -> list[Tag]:
    return db.query(Tag).filter(Tag.id.in_(tag_ids)).order_by(Tag.name).all() if tag_ids else []


def _resolve_conflicts(db: Session, conflict_ids: list) -> list[Conflict]:
    return db.query(Conflict).filter(Conflict.id.in_(conflict_ids)).all() if conflict_ids else []


def prepare_form(
    db: Session, form: EventWriteBase, *, geo: Event | None, uploader: User, publication: bool
) -> PreparedForm:
    """Run every check of ``form`` before anything is written, ``geo`` being the event it
    replaces (None on a create).

    ``publication`` adds the floors a publish holds: a proof image, in the posted proof or else
    the stored one, and a conflict.
    """
    proof = _sanitize_proof(form.proof)
    if publication:
        _require_proof_image(proof if proof is not None or geo is None else geo.proof)
    tags = _resolve_tags(db, form.tag_ids)
    conflicts = _resolve_conflicts(db, form.conflict_ids)
    if publication:
        _require_conflict(conflicts)

    planned = plan_sources(db, geo=geo, specs=form.sources, uploader=uploader)
    check_publish_floor(planned_floor(planned))

    return PreparedForm(
        proof=proof,
        tags=tags,
        conflicts=conflicts,
        sources=planned,
        was_public=geo is not None and geo.status in PUBLIC_STATUSES,
    )


def write_form(
    db: Session,
    geo: Event,
    form: EventWriteBase,
    prepared: PreparedForm,
    coords: WKBElement | None,
) -> None:
    # The collection assignments lazy-load, which would flush a half-edited row.
    with db.no_autoflush:
        geo.title = form.title
        geo.coords = coords
        geo.occurred_date = form.occurred_date
        geo.occurred_time = form.occurred_time
        geo.tags = prepared.tags
        geo.conflicts = prepared.conflicts


def commit_form(
    db: Session,
    geo: Event,
    prepared: PreparedForm,
    *,
    uploader: User,
    sweep_context: str,
    note: str | None = None,
) -> Event:
    """Write sources onto ``geo``, promote proof images, commit, and reload detail relations."""
    event_id = geo.id
    removed, _applied_sources = apply_sources(
        db,
        geo,
        prepared.sources,
        was_public=prepared.was_public,
        actor_id=uploader.id,
        note=note,
    )
    attach_evidence_and_commit(
        db,
        event=geo,
        proof_html=prepared.proof,
        take_proof_uploads=lambda keys: uploads.take_proof_uploads(
            db, uploader=uploader, storage_keys=keys
        ),
        sweep_context=sweep_context,
        removed=removed,
    )
    if any(eid != event_id for p in prepared.sources for eid in p.spec.publish_event_ids):
        points_cache.invalidate()
    return reload_event_detail(db, event_id)
