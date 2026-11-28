"""Shared evidence-intake orchestration: proof images, and the sweep of stored objects.

Proof images stage ahead of the event write through ``POST /uploads`` with ``purpose=proof``,
and the proof HTML displays their stored URLs directly. At save time, intake promotes each
newly displayed staged proof upload owned by the caller into a ``media`` row on the event and
deletes its ``uploads`` row; any other URL on this storage layer must already belong to the
event.

Several ``media`` rows may name one stored object (a source added to another event is copied
by row, not by object), so a write never deletes an object outright: :func:`sweep_unreferenced`
deletes the ones no ``media`` row and no readable version still names, after the commit.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, NamedTuple

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.errors import CodedError
from app.models.event import Event
from app.models.media import Media
from app.models.upload import Upload
from app.schemas.media import ProofMediaCreate
from app.services import versions
from app.services.sanitize import extract_image_srcs
from app.services.storage import derivative_key, get_storage, sweep_keys

logger = logging.getLogger(__name__)


class EvidenceIntakeError(CodedError):
    """A service's own domain errors subclass it, so a caller catches one base."""

    code: str = "evidence_intake_error"
    status_code = 400


class TooManyFilesError(EvidenceIntakeError):
    code = "too_many_files"
    status_code = 422


class InvalidFileError(EvidenceIntakeError):
    code = "invalid_file"


class EvidenceProcessingFailedError(EvidenceIntakeError):
    code = "evidence_processing_failed"


class UploadNotFoundError(EvidenceIntakeError):
    """A write names an upload that does not exist, has the wrong purpose, or belongs to someone else."""

    code = "upload_not_found"


class UploadExpiredError(EvidenceIntakeError):
    """A write names an upload past its ``expires_at``: upload the file again."""

    code = "upload_expired"


class StoredObject(NamedTuple):
    """One stored file a sweep may delete: its URL, and its kind (a video has no derivatives)."""

    storage_url: str
    kind: str


def media_objects(rows: Iterable[Media]) -> list[StoredObject]:
    return [StoredObject(m.storage_url, m.kind) for m in rows]


def snapshot_objects(entries: Iterable[Mapping[str, Any]]) -> list[StoredObject]:
    """The source files a set of snapshot media fragments name (``versions.media_entry``)."""
    return [
        StoredObject(entry["storage_url"], str(entry.get("kind", "")))
        for entry in entries
        if isinstance(entry.get("storage_url"), str)
    ]


def event_objects(db: Session, event: Event) -> list[StoredObject]:
    """Every stored file the event names: its proof images, its sources' files, and the source
    files its readable history renders. Deduplicated by URL."""
    objects = media_objects(event.media)
    objects += media_objects(es.source.media for es in event.event_sources if es.source.media)
    objects += snapshot_objects(versions.referenced_source_media(db, event.id))
    return list({obj.storage_url: obj for obj in objects}.values())


def _object_keys(obj: StoredObject) -> list[str]:
    """Every storage key one object owns, derivatives included.

    Every object but a video takes its hero / thumb keys with it, whatever its role or a kind
    the snapshot lacks: a proof image stored with derivatives must not leave them behind, and
    deleting a key that does not exist is a no-op on both backends. A foreign URL resolves to no
    key and is logged and skipped.
    """
    key = get_storage().key_from_url(obj.storage_url)
    if key is None:
        logger.warning("Unrecognised storage_url %s, skipping the delete", obj.storage_url)
        return []
    if obj.kind == "video":
        return [key]
    return [key, derivative_key(key, "hero"), derivative_key(key, "thumb")]


def unreferenced(db: Session, urls: Iterable[str]) -> set[str]:
    """The URLs among ``urls`` that no ``media`` row and no readable version's source names.

    Read after the commit that dropped the rows, so a copy on another event, or a version
    that still renders the file, keeps the object.
    """
    candidates = set(urls)
    if not candidates:
        return set()
    held = set(db.scalars(select(Media.storage_url).where(Media.storage_url.in_(candidates))).all())
    held |= set(
        db.scalars(
            text(
                "SELECT DISTINCT s.value -> 'media' ->> 'storage_url' FROM event_versions v "
                "CROSS JOIN LATERAL jsonb_array_elements("
                "COALESCE(v.snapshot -> 'sources', '[]'::jsonb)) s "
                "WHERE v.redacted_at IS NULL "
                "AND s.value -> 'media' ->> 'storage_url' = ANY(:urls)"
            ),
            {"urls": sorted(candidates)},
        ).all()
    )
    return candidates - held


def sweep_unreferenced(
    db: Session,
    objects: Iterable[StoredObject],
    *,
    context: str,
    keep: set[str] | None = None,
) -> None:
    """Delete the objects nothing names any more (:func:`unreferenced`), best-effort.

    Call after the commit. ``keep`` adds URLs to hold back, such as the images a proof body
    still displays.
    """
    by_url = {obj.storage_url: obj for obj in objects if obj.storage_url not in (keep or set())}
    free = unreferenced(db, by_url)
    sweep_keys(
        [key for url in by_url if url in free for key in _object_keys(by_url[url])],
        context=context,
    )


def displayed_proof_srcs(proof: str) -> set[str]:
    """The image URLs a proof body displays."""
    return set(extract_image_srcs(proof))


def _history_pinned_srcs(db: Session, event: Event) -> set[str]:
    """The proof-image URLs this event's readable snapshots display.

    A proof image a past version still shows survives, row and object, after
    the current body drops it, so history stays renderable.

    An unpublished row (version 0) has no snapshot, so it pays no query.
    Precondition: ``services/versions.file_version`` has already bumped
    ``version_no`` and staged this write's snapshot, so the superseded
    version's images aren't swept by the same write.
    """
    if event.version_no == 0:
        return set()
    return versions.referenced_media_urls(db, event.id)


def _history_pinned_source_srcs(db: Session, event: Event) -> set[str]:
    """The source-file URLs this event's readable snapshots render."""
    if event.version_no == 0:
        return set()
    return versions.storage_urls(versions.referenced_source_media(db, event.id))


def _drop_unreferenced_proof_media(
    db: Session, event: Event, kept_srcs: set[str]
) -> list[StoredObject]:
    """Delete the ``proof`` media rows outside ``kept_srcs`` and return what they named.

    Rows only, staged in the caller's transaction; objects are swept after the
    commit, so a rollback never orphans a file a row still points at.
    """
    removed: list[StoredObject] = []
    for m in list(event.media):
        if m.storage_url in kept_srcs:
            continue
        removed.append(StoredObject(m.storage_url, m.kind))
        db.delete(m)
    return removed


def prune_unreferenced_proof_media(db: Session, event: Event) -> list[StoredObject]:
    """Drop the proof rows nothing renders any more and return what they named.

    Standalone form of the diff in :func:`attach_evidence_and_commit`, for
    ``services/versions.redact_version``, which can leave an image no readable
    version or current body points at.

    Staged, not committed: the caller commits, then sweeps.
    """
    kept = displayed_proof_srcs(event.proof) | _history_pinned_srcs(db, event)
    return _drop_unreferenced_proof_media(db, event, kept)


def attach_evidence_and_commit(
    db: Session,
    *,
    event: Event,
    proof_html: str | None,
    take_proof_uploads: Callable[[Iterable[str]], dict[str, Upload]],
    sweep_context: str,
    removed: list[StoredObject] | None = None,
    proof_media: Sequence[ProofMediaCreate] = (),
) -> None:
    """Promote staged proof images, diff kept proof rows, commit, sweep.

    ``event`` must already be flushed (its id feeds the ``Media`` FK), and its sources already
    written (``services/events/sources.apply_sources``), whose dropped files arrive in
    ``removed``. ``proof_html`` is the sanitised incoming proof HTML, or ``None`` to keep
    ``event.proof``.

    Every src this storage layer wrote (``key_from_url`` resolves it) must either belong to
    this event (a proof image, a source's file, or a source file a readable snapshot renders)
    or resolve to an unexpired staged proof upload of the caller via ``take_proof_uploads``.
    Other stored images are refused as foreign or missing before commit.

    ``max_proof_images_per_event`` caps what the final proof body displays (already-attached
    proof rows it still displays plus newly promoted proof uploads); images pinned only by
    past versions do not count.
    """
    final_proof = proof_html if proof_html is not None else event.proof
    displayed_ordered = extract_image_srcs(final_proof)
    displayed_srcs = set(displayed_ordered)

    storage = get_storage()
    own = {m.storage_url for m in event.media}
    own |= {
        es.source.media.storage_url for es in event.event_sources if es.source.media is not None
    }
    own |= _history_pinned_source_srcs(db, event)

    # Storage keys displayed by the body that are not already owned by this event.
    new_keys: dict[str, str] = {}
    for src in displayed_ordered:
        if src in own:
            continue
        key = storage.key_from_url(src)
        if key is not None:
            new_keys[key] = src

    staged = take_proof_uploads(new_keys)
    missing = [src for key, src in new_keys.items() if key not in staged]
    if missing:
        existing_media = set(
            db.scalars(select(Media.storage_url).where(Media.storage_url.in_(missing))).all()
        )
        foreign = sorted(src for src in missing if src in existing_media)
        if foreign:
            raise InvalidFileError("A proof image belongs to another event: " + ", ".join(foreign))
        raise UploadNotFoundError(
            "A proof image names an upload that does not exist: " + ", ".join(sorted(missing))
        )

    displayed_proof_rows = sum(1 for m in event.media if m.storage_url in displayed_srcs)
    new_images = len(staged)
    total_displayed = displayed_proof_rows + new_images
    if total_displayed > settings.max_proof_images_per_event:
        raise TooManyFilesError(
            f"At most {settings.max_proof_images_per_event} proof images per event; "
            f"this proof body would display {total_displayed} "
            f"({displayed_proof_rows} already uploaded, {new_images} new)"
        )

    kept_srcs = displayed_srcs | _history_pinned_srcs(db, event)
    dropped = _drop_unreferenced_proof_media(db, event, kept_srcs)
    # Flush deletes before the inserts so a same-URL re-add can't collide.
    db.flush()

    meta_by_url = {entry.storage_url: entry for entry in proof_media}
    for m in event.media:
        if m.storage_url not in displayed_srcs:
            continue
        meta = meta_by_url.get(m.storage_url)
        if meta is None:
            continue
        if "credit" in meta.model_fields_set:
            m.credit = meta.credit
        if "license" in meta.model_fields_set:
            m.license = meta.license

    for key, src in new_keys.items():
        upload = staged[key]
        meta = meta_by_url.get(src)
        db.add(
            Media(
                event_id=event.id,
                storage_url=src,
                kind="image",
                sha256=upload.sha256,
                original_sha256=upload.original_sha256,
                mime=upload.mime,
                credit=meta.credit if meta is not None else None,
                license=meta.license if meta is not None else None,
                original_filename=upload.original_filename,
            )
        )
        db.delete(upload)

    if proof_html is not None:
        event.proof = proof_html

    db.commit()

    sweep_unreferenced(
        db,
        dropped + (removed or []),
        context=f"{sweep_context} (removed files)",
        keep=displayed_proof_srcs(event.proof),
    )


def orphaned_source_media(
    db: Session, event: Event, *, dropped: Iterable[Mapping[str, Any]]
) -> list[Mapping[str, Any]]:
    """The source files of a redacted snapshot that nothing renders any more.

    The source leg of a redaction, beside :func:`prune_unreferenced_proof_media`.
    ``dropped`` is the media of the sources the snapshot held. An entry survives while another
    readable version or any ``media`` row names it (:func:`unreferenced`), or the event's proof
    body displays it; the rest are returned for sweeping. Call after the redaction is flushed.

    The proof-body keep is not redundant: a proof may cite the superseded
    source frame, and sweeping it would blank an image the published record
    renders.
    """
    entries = [entry for entry in dropped if isinstance(entry.get("storage_url"), str)]
    free = unreferenced(db, (entry["storage_url"] for entry in entries))
    free -= displayed_proof_srcs(event.proof)
    return [entry for entry in entries if entry["storage_url"] in free]


def sweep_snapshot_media(entries: Iterable[Mapping[str, Any]], *, context: str) -> None:
    """Delete the objects of snapshot media already known to be free (:func:`orphaned_source_media`)."""
    sweep_keys(
        [key for obj in snapshot_objects(entries) for key in _object_keys(obj)], context=context
    )
