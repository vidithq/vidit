"""The first layer of the two-layer upload: stage a source file or proof image before the event write.

``POST /uploads`` stores one picked file and records an ``uploads`` row (:func:`stage_upload`), so
every request carries at most one file; a GIF stores, and records, one PNG per frame. Source
uploads (``purpose='source'``) carry display derivatives and are named in a source's ``upload_id``
(:func:`take_uploads`). Proof uploads (``purpose='proof'``) accept images only, carry no display
derivatives, and are named by their ``storage_url`` inside the proof HTML
(:func:`take_proof_uploads`). A row nobody takes expires after ``UPLOAD_TTL`` and
:func:`reap_expired_uploads` deletes it with its object.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime

import httpx
from fastapi import UploadFile
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.event import Event
from app.models.media import Media, MediaKind, MediaRole
from app.models.source import Source
from app.models.upload import UPLOAD_TTL, Upload
from app.models.user import User
from app.services.event_filters import visible_events
from app.services.evidence_intake import (
    EvidenceIntakeError,
    EvidenceProcessingFailedError,
    InvalidFileError,
    StoredObject,
    UploadExpiredError,
    UploadNotFoundError,
    sweep_unreferenced,
)
from app.services.evidence_processing import EvidenceProcessingError
from app.services.row_locks import lock_row
from app.services.storage import (
    StoredFile,
    UploadResult,
    content_type_of_key,
    get_storage,
    read_stored_bytes,
    safe_original_filename,
    stored_file_count,
    sweep_keys,
    upload_proof_image,
    upload_source_bytes,
    upload_source_copy,
    upload_source_file,
    validate_bytes,
    validate_file,
)
from app.services.tweet_ingest import (
    POST_TEXT_MAX,
    MediaTooLarge,
    TweetFetchFailed,
    TweetImportError,
    chase_post,
    download_cdn_media,
    is_importable_link,
    named_post_texts,
    source_posted_at,
)
from app.services.tweet_ingest.records import expand_shortlinks

# Staged files one account may hold at once: two full event forms' worth (10 source files
# plus 10 proof images each). An abuse bound on storage held by files no event references.
MAX_PENDING_UPLOADS_PER_USER = 40


class TooManyUploadsError(EvidenceIntakeError):
    code = "too_many_uploads"
    status_code = 429


# Each refusal's status and default message; ``link_has_no_file`` always names its own.
_LINK_REFUSALS: dict[str, tuple[int, str]] = {
    "unsupported_link": (
        400,
        "Import works with an X, public Telegram, TikTok, Facebook or Bluesky post link.",
    ),
    "link_not_accessible": (
        404,
        "The post or its file is gone, restricted or unreadable without a login.",
    ),
    "link_has_no_file": (404, ""),
    "upstream_busy": (
        503,
        "The post's host or its file host is not answering. Try again in a minute.",
    ),
}


class LinkImportError(EvidenceIntakeError):
    """A post link whose file cannot be staged; ``code`` names why and sets the status."""

    instance_codes = tuple(_LINK_REFUSALS)

    def __init__(self, code: str, message: str | None = None) -> None:
        self.status_code, default = _LINK_REFUSALS[code]
        super().__init__(message or default)
        self.code = code


class ProofImageNotFoundError(EvidenceIntakeError):
    """The image is not a stored proof image of a live event you may edit."""

    code = "proof_image_not_found"
    status_code = 404


def _ensure_room(db: Session, uploader: User, now: datetime, needed: int = 1) -> None:
    pending = (
        db.query(func.count(Upload.id))
        .filter(Upload.uploader_id == uploader.id, Upload.expires_at > now)
        .scalar()
    )
    if pending + needed > MAX_PENDING_UPLOADS_PER_USER:
        raise TooManyUploadsError(
            f"You hold {pending} staged files no event uses yet; "
            f"submit or wait for them to expire before uploading more."
        )


def _record(
    db: Session,
    *,
    uploader: User,
    kind: str,
    purpose: MediaRole,
    store: Callable[[], list[StoredFile]],
    now: datetime,
    source_url: str | None = None,
    source_posted_at: datetime | None = None,
) -> list[Upload]:
    """Run ``store`` and record each file it stored as a staged row, in one commit."""
    try:
        stored = store()
    except EvidenceProcessingError as exc:
        raise EvidenceProcessingFailedError(str(exc)) from exc
    rows: list[Upload] = []
    keys: list[str] = []
    for result, original_filename in stored:
        keys += [result.key, *result.derivative_keys]
        rows.append(
            Upload(
                uploader_id=uploader.id,
                storage_key=result.key,
                kind=kind,
                purpose=purpose,
                sha256=result.sha256,
                original_sha256=result.original_sha256,
                mime=result.mime,
                original_filename=original_filename,
                source_url=source_url,
                source_posted_at=source_posted_at,
                expires_at=now + UPLOAD_TTL,
            )
        )
    db.add_all(rows)
    try:
        db.commit()
    except Exception:
        db.rollback()
        sweep_keys(keys, context="upload staging rollback")
        raise
    for row in rows:
        db.refresh(row)
    return rows


def _stage_bytes(
    db: Session,
    *,
    uploader: User,
    data: bytes,
    content_type: str,
    now: datetime,
    store: Callable[[bytes, str], UploadResult],
    name: str | None = None,
    source_url: str | None = None,
    source_posted_at: datetime | None = None,
) -> Upload:
    try:
        kind = validate_bytes(data, content_type)
    except ValueError as exc:
        raise InvalidFileError(str(exc)) from exc
    safe_name = safe_original_filename(name)
    [upload] = _record(
        db,
        uploader=uploader,
        kind=kind,
        purpose="source",
        store=lambda: [StoredFile(store(data, content_type), safe_name)],
        now=now,
        source_url=source_url,
        source_posted_at=source_posted_at,
    )
    return upload


def stage_upload(
    db: Session,
    *,
    uploader: User,
    file: UploadFile,
    purpose: MediaRole = "source",
    frame_of: uuid.UUID | None = None,
) -> list[Upload]:
    """Store one picked file and record it for a later event write; commits.

    A GIF is stored and recorded as one PNG per frame, in frame order. A ``proof`` upload
    accepts images only and skips display derivatives. ``frame_of`` names the staged video that
    the image is a frame of, and the image inherits its post.
    """
    now = datetime.now(UTC)
    try:
        kind = validate_file(file)
    except ValueError as exc:
        raise InvalidFileError(str(exc)) from exc
    if purpose == "proof" and kind != "image":
        raise InvalidFileError("A proof takes images only.")
    video: Upload | None = None
    if frame_of is not None:
        if purpose != "source" or kind != "image":
            raise InvalidFileError("A video frame is a source image.")
        video = take_uploads(db, uploader=uploader, upload_ids=[frame_of])[frame_of]
        if video.kind != "video":
            raise InvalidFileError("frame_of names a staged video.")
    try:
        count = stored_file_count(file)
    except EvidenceProcessingError as exc:
        raise EvidenceProcessingFailedError(str(exc)) from exc
    _ensure_room(db, uploader, now, count)
    return _record(
        db,
        uploader=uploader,
        kind=kind,
        purpose=purpose,
        store=lambda: (
            upload_proof_image(file, uploader.id)
            if purpose == "proof"
            else upload_source_file(file)
        ),
        now=now,
        source_url=video.source_url if video is not None else None,
        source_posted_at=video.source_posted_at if video is not None else None,
    )


def stage_source_bytes(
    db: Session,
    *,
    uploader: User,
    data: bytes,
    content_type: str,
    source_url: str,
    source_posted_at: datetime | None,
) -> Upload:
    """Stage the image or video bytes of the post ``source_url`` as a private source upload."""
    now = datetime.now(UTC)
    _ensure_room(db, uploader, now, 1)
    return _stage_bytes(
        db,
        uploader=uploader,
        data=data,
        content_type=content_type,
        now=now,
        store=upload_source_bytes,
        source_url=source_url,
        source_posted_at=source_posted_at,
    )


def stage_from_link(
    db: Session, *, uploader: User, url: str, index: int = 0, named_posts: bool = False
) -> tuple[Upload, list[MediaKind], datetime | None, str | None]:
    """Stage file ``index`` of the post ``url`` names, with its media kinds, UTC post time and
    text.

    Only a link a chaser reads is fetched (``tweet_ingest.chase_post``), and only a trusted CDN
    serves the file. ``named_posts`` appends the text of the posts the post quotes and links
    (``tweet_ingest.named_post_texts``), which costs extra upstream reads.
    """
    if not is_importable_link(url):
        raise LinkImportError("unsupported_link")
    now = datetime.now(UTC)
    _ensure_room(db, uploader, now)
    with httpx.Client(timeout=20.0, follow_redirects=False) as client:
        chased = chase_post(url, client=client)
        if chased.outcome == "transient_failure":
            raise LinkImportError("upstream_busy")
        if chased.post is None:
            raise LinkImportError("link_not_accessible")
        media = chased.post.media
        if index >= len(media):
            raise LinkImportError(
                "link_has_no_file",
                "The post serves no file." if not media else f"The post holds {len(media)} files.",
            )
        parsed = media[index]
        try:
            data = download_cdn_media(parsed, client=client)
        except MediaTooLarge as exc:
            raise InvalidFileError("The post's file is too large.") from exc
        except TweetFetchFailed as exc:
            raise LinkImportError("upstream_busy") from exc
        except TweetImportError as exc:
            raise LinkImportError("link_not_accessible") from exc
        post = chased.post
        texts = [expand_shortlinks(post.text, post.external_sources).strip()[:POST_TEXT_MAX]]
        if named_posts:
            texts += named_post_texts(
                quoted_id=post.quoted_status_id, links=post.external_sources, client=client
            )
    posted_at = source_posted_at(url, chased.post.posted_at)
    upload = _stage_bytes(
        db,
        uploader=uploader,
        data=data,
        content_type=parsed.content_type,
        now=now,
        store=upload_source_bytes,
        source_url=url,
        source_posted_at=posted_at,
    )
    raw_text = "\n\n".join(text for text in texts if text)
    raw_text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    raw_text = re.sub(
        r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\u061c\ufeff]",
        "",
        raw_text,
    )
    post_text = raw_text.strip() or None
    return upload, [item.kind for item in media], posted_at, post_text


def stage_from_proof(db: Session, *, uploader: User, event_id: uuid.UUID, url: str) -> Upload:
    """Stage a copy of the proof image ``url`` of event ``event_id`` as a source file.

    The image must be a stored proof image of a live event ``uploader`` owns. The proof keeps its
    image.
    """
    now = datetime.now(UTC)
    _ensure_room(db, uploader, now)
    proof = (
        db.query(Media)
        .join(Event, Media.event_id == Event.id)
        .filter(
            Media.event_id == event_id,
            Media.storage_url == url,
            Media.kind == "image",
            *visible_events(),
            Event.owner_id == uploader.id,
        )
        .first()
    )
    key = get_storage().key_from_url(url) if proof is not None else None
    content_type = (
        (proof.mime or content_type_of_key(key)) if proof is not None and key is not None else None
    )
    if proof is None or key is None or content_type is None:
        raise ProofImageNotFoundError(
            "This image is not a stored proof image of an event you edit."
        )
    data = read_stored_bytes(key)
    return _stage_bytes(
        db,
        uploader=uploader,
        data=data,
        content_type=content_type,
        now=now,
        store=lambda payload, ct: upload_source_copy(payload, ct, proof.original_sha256),
        name=proof.original_filename,
    )


def storage_url_of(upload: Upload) -> str:
    return get_storage().public_url(upload.storage_key)


def spend_upload(db: Session, upload: Upload) -> str:
    """The stored URL a source taking ``upload`` names, the staged row spent.

    When a live source of the uploader stores the same bytes, its object is named and the staged
    row expires, so :func:`reap_expired_uploads` sweeps the copy. ``FOR SHARE`` holds that file's
    row until the commit, so a concurrent delete sweeps after this write names the object; a row
    already locked is passed over.
    """
    stored = db.scalar(
        select(Media.storage_url)
        .join(Source, Source.id == Media.source_id)
        .where(
            Media.sha256 == upload.sha256,
            Media.kind == upload.kind,
            Source.owner_id == upload.uploader_id,
            Source.site_id.is_(None),
            Source.deleted_at.is_(None),
            Source.hidden_at.is_(None),
        )
        .order_by(Media.created_at, Media.id)
        .limit(1)
        .with_for_update(read=True, skip_locked=True, of=Media)
    )
    if stored is None:
        db.delete(upload)
        return storage_url_of(upload)
    upload.expires_at = datetime.now(UTC)
    return stored


def take_uploads(
    db: Session, *, uploader: User, upload_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, Upload]:
    """Lock the staged source rows a write references, by id.

    The row lock makes a second write naming the same upload wait, then find it gone.
    """
    ids = set(upload_ids)
    if not ids:
        return {}
    rows = {
        row.id: row
        for row in lock_row(
            db,
            Upload,
            Upload.id.in_(ids),
            Upload.uploader_id == uploader.id,
            Upload.purpose == "source",
        )
        .order_by(Upload.id)
        .all()
    }
    missing = ids - set(rows)
    if missing:
        raise UploadNotFoundError(
            "A source names an upload that does not exist: " + ", ".join(sorted(map(str, missing)))
        )
    now = datetime.now(UTC)
    expired = sorted(str(row.id) for row in rows.values() if row.expires_at <= now)
    if expired:
        raise UploadExpiredError(
            "A source names an upload that has expired; upload the file again: "
            + ", ".join(expired)
        )
    return rows


def take_proof_uploads(
    db: Session, *, uploader: User, storage_keys: Iterable[str]
) -> dict[str, Upload]:
    """Lock the staged proof rows a write's proof body displays, by storage key.

    Keys with no matching row are omitted for the caller to classify (foreign event media vs
    missing upload); matched rows past ``expires_at`` raise :class:`UploadExpiredError`.
    """
    keys = set(storage_keys)
    if not keys:
        return {}
    rows = {
        row.storage_key: row
        for row in lock_row(
            db,
            Upload,
            Upload.storage_key.in_(keys),
            Upload.uploader_id == uploader.id,
            Upload.purpose == "proof",
        )
        .order_by(Upload.id)
        .all()
    }
    now = datetime.now(UTC)
    expired = sorted(str(row.id) for row in rows.values() if row.expires_at <= now)
    if expired:
        raise UploadExpiredError(
            "A proof image names an upload that has expired; upload the file again: "
            + ", ".join(expired)
        )
    return rows


def upload_object(upload: Upload) -> StoredObject:
    return StoredObject(storage_url_of(upload), upload.kind)


def reap_expired_uploads(db: Session) -> int:
    """Delete the staged rows past ``expires_at`` and their objects; returns the row count.

    Run by the import worker every pass. Commit-then-sweep, and only objects no ``media``
    row names (an upload taken by a write has no row left, so this is a guard).
    """
    reaped = db.execute(
        delete(Upload)
        .where(Upload.expires_at <= datetime.now(UTC))
        .returning(Upload.storage_key, Upload.kind)
    ).all()
    db.commit()
    storage = get_storage()
    sweep_unreferenced(
        db,
        [StoredObject(storage.public_url(key), kind) for key, kind in reaped],
        context="expired uploads",
    )
    return len(reaped)
