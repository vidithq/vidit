"""Geolocation assist orchestration: quotas, OSA packaging, provider sync, and storage."""

from __future__ import annotations

import logging
import math
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import osa
from botocore.exceptions import ClientError
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.core.constants import ALLOWED_IMAGE_TYPES
from app.core.urls import safe_link_href
from app.errors import (
    AssistAccessDeniedError,
    AssistActiveRunExistsError,
    AssistInvalidInputError,
    AssistNotConfiguredError,
    AssistProviderError,
    AssistQuotaExceededError,
    AssistResultUnavailableError,
    AssistRunNotFoundError,
    NotAuthorizedError,
)
from app.models.assist_run import AssistMode, AssistRun, AssistStatus
from app.models.source import Source
from app.models.upload import Upload
from app.models.user import User
from app.schemas.assist import (
    AssistAreaRead,
    AssistCandidateRead,
    AssistConfigRead,
    AssistLocationRead,
    AssistPointRead,
    AssistQuotaRead,
    AssistResultSummary,
    AssistRunAuthorRead,
    AssistRunCreate,
    AssistRunListItem,
    AssistRunRead,
    AssistSearchArea,
)
from app.schemas.osa import OSA_MIME_PATTERN, OSA_SHA256_PATTERN, OSA_URL_PATTERN
from app.services import assist_client
from app.services import osa as osa_service
from app.services.event_filters import owner_username_matches
from app.services.evidence_processing import (
    DERIVATIVE_CONTENT_TYPE,
    THUMBNAIL_MAX_DIM,
    EvidenceProcessingError,
    make_jpeg_derivative,
)
from app.services.osa.errors import (
    InvalidOsaArchiveError,
    InvalidOsaDocumentError,
    SourceNotExportableError,
)
from app.services.osa.export import (
    OSA_DOCUMENT_SCHEMA,
    PRODUCER_TOOL,
    PRODUCER_VERSION,
    format_instant,
)
from app.services.osa.package import (
    MAX_OSA_JSON_BYTES,
    MediaStreamError,
    OsaArchiveTooLargeError,
    iter_osa_zip,
)
from app.services.row_locks import lock_row
from app.services.storage import (
    content_type_of_key,
    derivative_key,
    get_storage,
    read_stored_bytes,
    safe_storage_extension,
    scrub_log,
    store,
    sweep_keys,
    upload_bytes_with_optional_strip,
)

logger = logging.getLogger(__name__)

_ACTIVE_STATUSES: tuple[AssistStatus, ...] = ("queued", "running")
_ENABLED_MODES: list[AssistMode] = ["geolocate", "prove"]
_VALID_STATUSES: frozenset[str] = frozenset(
    {"queued", "running", "succeeded", "failed", "cancelled"}
)


@dataclass(frozen=True)
class _PreparedAssistInput:
    osa_zip_bytes: bytes
    source_url: str | None
    source_id: uuid.UUID | None
    title: str | None
    thumbnail_bytes: bytes | None


def is_configured() -> bool:
    return bool(
        settings.geolocation_assist_url.strip() and settings.geolocation_assist_secret.strip()
    )


def _user_can_use_assist(user: User | None) -> bool:
    if not is_configured():
        return False
    allowlist = settings.geolocation_assist_allowlist
    if not allowlist:
        return True
    if user is None:
        return False
    return bool(user.is_admin or user.username.lower() in allowlist)


def _viewer_can_read_runs(viewer: User | None) -> bool:
    return not settings.geolocation_assist_allowlist or _user_can_use_assist(viewer)


def _utc_day_window(now: datetime) -> tuple[datetime, datetime]:
    day_start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return day_start, day_start + timedelta(days=1)


def _user_quota(db: Session, user: User, now: datetime) -> AssistQuotaRead:
    day_start, resets_at = _utc_day_window(now)
    rows = (
        db.query(AssistRun.mode, func.count(AssistRun.id))
        .filter(AssistRun.user_id == user.id, AssistRun.created_at >= day_start)
        .group_by(AssistRun.mode)
        .all()
    )
    mode_counts: dict[str, int] = {str(mode): int(count) for mode, count in rows}
    has_active = (
        db.query(AssistRun.id)
        .filter(AssistRun.user_id == user.id, AssistRun.status.in_(_ACTIVE_STATUSES))
        .first()
        is not None
    )
    return AssistQuotaRead(
        geolocate_used=int(mode_counts.get("geolocate", 0)),
        geolocate_limit=settings.geolocation_assist_daily_geolocate_limit,
        prove_used=int(mode_counts.get("prove", 0)),
        prove_limit=settings.geolocation_assist_daily_prove_limit,
        has_active_run=has_active,
        resets_at=resets_at,
    )


def get_config(db: Session, user: User | None) -> AssistConfigRead:
    if not _user_can_use_assist(user):
        return AssistConfigRead(enabled=False, modes=[], quota=None)
    quota = _user_quota(db, user, datetime.now(UTC)) if user is not None else None
    return AssistConfigRead(enabled=True, modes=list(_ENABLED_MODES), quota=quota)


def _clean_optional_text(value: str | None, *, max_len: int) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _validate_optional_url(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if not OSA_URL_PATTERN.fullmatch(cleaned) or safe_link_href(cleaned) is None:
        raise AssistInvalidInputError("source_url must be a valid http or https URL.")
    return cleaned


def _make_thumb_jpeg(data: bytes, content_type: str | None) -> bytes | None:
    if content_type not in ALLOWED_IMAGE_TYPES:
        return None
    try:
        return make_jpeg_derivative(data, content_type, THUMBNAIL_MAX_DIM)
    except (EvidenceProcessingError, ValueError):
        return None


def _read_existing_thumb_or_build(storage_key: str, content_type: str | None) -> bytes | None:
    if content_type not in ALLOWED_IMAGE_TYPES:
        return None
    thumb_key = derivative_key(storage_key, "thumb")
    try:
        return read_stored_bytes(thumb_key)
    except (FileNotFoundError, OSError, ValueError, ClientError):
        pass
    try:
        raw = read_stored_bytes(storage_key)
    except (FileNotFoundError, OSError, ValueError, ClientError):
        return None
    return _make_thumb_jpeg(raw, content_type)


def _stream_storage_key(key: str) -> Callable[[], Iterator[bytes]]:
    storage = get_storage()

    def _open() -> Iterator[bytes]:
        try:
            yield from storage.iter_chunks(key)
        except (FileNotFoundError, OSError, ValueError, ClientError) as exc:
            raise MediaStreamError(str(exc)) from exc

    return _open


def _build_zip_bytes(
    document: Mapping[str, Any],
    media_streams: Mapping[str, tuple[Callable[[], Iterator[bytes]], str]],
) -> bytes:
    chunks = iter_osa_zip(document, media_streams)
    try:
        return b"".join(chunks)
    except MediaStreamError as exc:
        raise AssistInvalidInputError(str(exc)) from exc
    finally:
        chunks.close()


def _prepare_link_input(
    db: Session,
    *,
    user: User,
    payload: AssistRunCreate,
    now: datetime,
) -> _PreparedAssistInput:
    if payload.upload_id is None:
        raise AssistInvalidInputError("upload_id is required when source_kind is 'link'.")
    cleaned_url = _validate_optional_url(payload.source_url)
    cleaned_title = _clean_optional_text(payload.title, max_len=255)

    upload = (
        db.query(Upload)
        .filter(
            Upload.id == payload.upload_id,
            Upload.uploader_id == user.id,
            Upload.purpose == "source",
        )
        .first()
    )
    if upload is None:
        raise AssistInvalidInputError("Staged upload not found.")
    if upload.expires_at <= now:
        raise AssistInvalidInputError("Staged upload has expired; upload the file again.")

    mime = upload.mime or content_type_of_key(upload.storage_key)
    if not mime or not OSA_MIME_PATTERN.fullmatch(mime):
        mime = "image/jpeg" if upload.kind == "image" else "video/mp4"

    sha256 = (upload.sha256 or "").strip().lower()
    if not OSA_SHA256_PATTERN.fullmatch(sha256):
        raise AssistInvalidInputError("Staged upload has an invalid digest.")
    if get_storage().head_size(upload.storage_key) is None:
        raise AssistInvalidInputError("Staged upload file is missing from storage.")

    media_entry: dict[str, Any] = {"sha256": sha256, "mime": mime}
    if upload.original_sha256 and OSA_SHA256_PATTERN.fullmatch(upload.original_sha256.lower()):
        media_entry["original_sha256"] = upload.original_sha256.lower()
    if upload.original_filename and upload.original_filename.strip():
        media_entry["filename"] = upload.original_filename.strip()

    source_entry: dict[str, Any] = {"id": str(uuid.uuid4()), "media": media_entry}
    if cleaned_url is not None:
        source_entry["links"] = [{"url": cleaned_url}]
    if cleaned_title is not None:
        source_entry["title"] = cleaned_title

    document: dict[str, Any] = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": PRODUCER_TOOL, "version": PRODUCER_VERSION},
        "created_at": format_instant(now),
        "events": [],
        "sources": [source_entry],
    }
    try:
        osa.validate(document)
    except osa.ValidationError as exc:
        raise AssistInvalidInputError(str(exc)) from exc

    osa_zip_bytes = _build_zip_bytes(
        document,
        {sha256: (_stream_storage_key(upload.storage_key), mime)},
    )
    thumb_bytes = (
        _read_existing_thumb_or_build(upload.storage_key, mime) if upload.kind == "image" else None
    )
    return _PreparedAssistInput(
        osa_zip_bytes=osa_zip_bytes,
        source_url=cleaned_url,
        source_id=None,
        title=cleaned_title,
        thumbnail_bytes=thumb_bytes,
    )


def _extract_osa_thumbnail(document: Mapping[str, Any], files: Mapping[str, bytes]) -> bytes | None:
    for src in document.get("sources") or ():
        if not isinstance(src, Mapping):
            continue
        media = src.get("media")
        if not isinstance(media, Mapping):
            continue
        sha = media.get("sha256")
        mime = media.get("mime")
        if isinstance(sha, str) and sha in files and isinstance(mime, str):
            thumb = _make_thumb_jpeg(files[sha], mime)
            if thumb is not None:
                return thumb
    return None


def _prepare_osa_input(
    *,
    payload: AssistRunCreate,
    osa_raw_bytes: bytes | None,
    osa_filename: str | None,
    osa_content_type: str | None,
) -> _PreparedAssistInput:
    if not osa_raw_bytes:
        raise AssistInvalidInputError("An OSA archive or JSON document file is required.")

    is_zip = osa_service.is_zip_payload(
        osa_raw_bytes, filename=osa_filename, content_type=osa_content_type
    )
    try:
        if is_zip:
            parsed = osa_service.read_osa_zip_bytes(osa_raw_bytes)
        else:
            if len(osa_raw_bytes) > MAX_OSA_JSON_BYTES:
                raise OsaArchiveTooLargeError(
                    f"OSA JSON document exceeds the {MAX_OSA_JSON_BYTES} byte limit"
                )
            parsed = osa_service.read_osa_json_bytes(osa_raw_bytes)
    except (InvalidOsaDocumentError, InvalidOsaArchiveError) as exc:
        raise AssistInvalidInputError(str(exc)) from exc

    sources = parsed.document.get("sources") or []
    if not sources:
        raise AssistInvalidInputError("OSA document must contain at least one source.")

    osa_zip_bytes = osa_raw_bytes if is_zip else _build_zip_bytes(parsed.document, {})

    title = _clean_optional_text(payload.title, max_len=255)
    if title is None:
        events = parsed.document.get("events") or []
        if events and isinstance(events[0], Mapping) and isinstance(events[0].get("title"), str):
            title = _clean_optional_text(events[0]["title"], max_len=255)
    if (
        title is None
        and isinstance(sources[0], Mapping)
        and isinstance(sources[0].get("title"), str)
    ):
        title = _clean_optional_text(sources[0]["title"], max_len=255)

    source_url = _validate_optional_url(payload.source_url)
    if source_url is None and isinstance(sources[0], Mapping):
        links = sources[0].get("links") or []
        if links and isinstance(links[0], Mapping) and isinstance(links[0].get("url"), str):
            source_url = links[0]["url"].strip() or None

    thumb_bytes = _extract_osa_thumbnail(parsed.document, parsed.files)
    return _PreparedAssistInput(
        osa_zip_bytes=osa_zip_bytes,
        source_url=source_url,
        source_id=None,
        title=title,
        thumbnail_bytes=thumb_bytes,
    )


def _prepare_source_input(
    db: Session,
    *,
    user: User,
    payload: AssistRunCreate,
) -> _PreparedAssistInput:
    if payload.source_id is None:
        raise AssistInvalidInputError("source_id is required when source_kind is 'source'.")
    try:
        export_payload = osa_service.export_source_osa(
            db, source_id=payload.source_id, viewer=user, fmt="zip"
        )
    except SourceNotExportableError as exc:
        raise AssistInvalidInputError(str(exc)) from exc
    if export_payload is None or export_payload.chunks is None:
        raise AssistInvalidInputError("Source not found or not accessible.")

    try:
        osa_zip_bytes = b"".join(export_payload.chunks)
    except MediaStreamError as exc:
        raise AssistInvalidInputError(str(exc)) from exc
    finally:
        export_payload.chunks.close()

    source = (
        db.query(Source)
        .options(joinedload(Source.media), joinedload(Source.links))
        .filter(Source.id == payload.source_id)
        .first()
    )
    title = _clean_optional_text(payload.title, max_len=255)
    if title is None and source is not None:
        title = _clean_optional_text(source.title, max_len=255)

    source_url = _validate_optional_url(payload.source_url)
    if source_url is None and source is not None and source.links:
        source_url = source.links[0].url

    thumb_bytes: bytes | None = None
    if source is not None and source.media is not None and source.media.kind == "image":
        key = get_storage().key_from_url(source.media.storage_url)
        if key is not None:
            mime = source.media.mime or content_type_of_key(key)
            thumb_bytes = _read_existing_thumb_or_build(key, mime)

    return _PreparedAssistInput(
        osa_zip_bytes=osa_zip_bytes,
        source_url=source_url,
        source_id=payload.source_id,
        title=title,
        thumbnail_bytes=thumb_bytes,
    )


def _validate_mode_inputs(payload: AssistRunCreate) -> None:
    if payload.mode == "prove":
        if payload.target is None:
            raise AssistInvalidInputError("target coordinates are required in prove mode.")
        if payload.search_area is not None:
            raise AssistInvalidInputError("search_area is only allowed in geolocate mode.")
    elif payload.target is not None:
        raise AssistInvalidInputError("target is only allowed in prove mode.")


def _author_read(user: User) -> AssistRunAuthorRead:
    return AssistRunAuthorRead(username=user.username, avatar_url=user.avatar_url)


def _to_list_item(run: AssistRun) -> AssistRunListItem:
    storage = get_storage()
    return AssistRunListItem(
        id=run.id,
        mode=run.mode,
        status=run.status,
        outcome=run.outcome,
        title=run.title,
        source_kind=run.source_kind,
        source_url=run.source_url,
        thumbnail_url=storage.public_url(run.thumbnail_key) if run.thumbnail_key else None,
        author=_author_read(run.user),
        published_event_id=run.published_event_id,
        duration_s=run.duration_s,
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


def _to_run_read(run: AssistRun, *, viewer: User | None) -> AssistRunRead:
    storage = get_storage()
    search_area: AssistSearchArea | None = None
    if run.search_area is not None:
        if run.search_area.get("kind") == "circle":
            from app.schemas.assist import AssistCircleArea

            search_area = AssistCircleArea.model_validate(run.search_area)
        elif run.search_area.get("kind") == "polygon":
            from app.schemas.assist import AssistPolygonArea

            search_area = AssistPolygonArea.model_validate(run.search_area)

    summary = (
        AssistResultSummary.model_validate(run.result_summary)
        if run.result_summary is not None
        else None
    )
    can_cancel = bool(
        viewer is not None
        and run.status in _ACTIVE_STATUSES
        and (viewer.id == run.user_id or viewer.is_admin)
    )
    return AssistRunRead(
        **_to_list_item(run).model_dump(),
        stage=run.stage,
        stage_detail=run.stage_detail,
        progress=run.progress,
        source_id=run.source_id,
        context=run.context,
        search_area=search_area,
        target_lat=run.target_lat,
        target_lng=run.target_lng,
        result_summary=summary,
        proof_image_url=storage.public_url(run.proof_image_key) if run.proof_image_key else None,
        has_osa_archive=bool(run.result_osa_key),
        can_cancel=can_cancel,
        error_message=run.error_message,
        started_at=run.started_at,
    )


def create_run(
    db: Session,
    *,
    user: User,
    payload: AssistRunCreate,
    osa_raw_bytes: bytes | None = None,
    osa_filename: str | None = None,
    osa_content_type: str | None = None,
) -> AssistRunRead:
    if not is_configured():
        raise AssistNotConfiguredError("Geolocation assist is not configured on this instance.")
    if not _user_can_use_assist(user):
        raise AssistAccessDeniedError("Geolocation assist is restricted on this instance.")
    _validate_mode_inputs(payload)

    now = datetime.now(UTC)
    if payload.source_kind == "link":
        prepared = _prepare_link_input(db, user=user, payload=payload, now=now)
    elif payload.source_kind == "osa":
        prepared = _prepare_osa_input(
            payload=payload,
            osa_raw_bytes=osa_raw_bytes,
            osa_filename=osa_filename,
            osa_content_type=osa_content_type,
        )
    else:
        prepared = _prepare_source_input(db, user=user, payload=payload)

    cleaned_context = _clean_optional_text(payload.context, max_len=4000)

    # Lock the user row to prevent concurrent submits from bypassing the active-run or daily caps.
    lock_row(db, User, User.id == user.id).first()
    day_start, _resets_at = _utc_day_window(now)

    active_exists = (
        db.query(AssistRun.id)
        .filter(AssistRun.user_id == user.id, AssistRun.status.in_(_ACTIVE_STATUSES))
        .first()
        is not None
    )
    if active_exists:
        raise AssistActiveRunExistsError(
            "You already have an active geolocation assist run. Wait for it to finish or cancel it."
        )

    global_count = (
        db.query(func.count(AssistRun.id)).filter(AssistRun.created_at >= day_start).scalar() or 0
    )
    if global_count >= settings.geolocation_assist_global_daily_cap:
        raise AssistQuotaExceededError(
            "Daily geolocation assist capacity has been reached. Try again after 00:00 UTC."
        )

    if not user.is_admin:
        user_mode_count = (
            db.query(func.count(AssistRun.id))
            .filter(
                AssistRun.user_id == user.id,
                AssistRun.mode == payload.mode,
                AssistRun.created_at >= day_start,
            )
            .scalar()
            or 0
        )
        mode_limit = (
            settings.geolocation_assist_daily_geolocate_limit
            if payload.mode == "geolocate"
            else settings.geolocation_assist_daily_prove_limit
        )
        if user_mode_count >= mode_limit:
            raise AssistQuotaExceededError(
                f"Daily {payload.mode} quota reached ({mode_limit} per day). Resets at 00:00 UTC."
            )

    run_id = uuid.uuid4()
    uploaded_keys: list[str] = []
    thumbnail_key: str | None = None
    if prepared.thumbnail_bytes is not None:
        thumbnail_key = f"assist/{run_id}/thumb.jpg"
        store(get_storage(), prepared.thumbnail_bytes, thumbnail_key, DERIVATIVE_CONTENT_TYPE)
        uploaded_keys.append(thumbnail_key)

    run = AssistRun(
        id=run_id,
        user_id=user.id,
        mode=payload.mode,
        status="queued",
        source_kind=payload.source_kind,
        source_url=prepared.source_url,
        source_id=prepared.source_id,
        title=prepared.title,
        context=cleaned_context,
        search_area=(
            payload.search_area.model_dump(mode="json") if payload.search_area is not None else None
        ),
        target_lat=payload.target.lat if payload.target is not None else None,
        target_lng=payload.target.lng if payload.target is not None else None,
        thumbnail_key=thumbnail_key,
    )
    db.add(run)
    try:
        db.commit()
    except Exception:
        db.rollback()
        sweep_keys(uploaded_keys, context=f"assist run {run_id} insert rollback")
        raise

    provider_request: dict[str, Any] = {"mode": payload.mode}
    if cleaned_context is not None:
        provider_request["context"] = cleaned_context
    if payload.search_area is not None:
        provider_request["search_area"] = payload.search_area.model_dump(mode="json")
    if payload.target is not None:
        provider_request["target"] = payload.target.model_dump(mode="json")

    try:
        receipt = assist_client.submit_job(provider_request, prepared.osa_zip_bytes)
    except Exception:
        # Release the reserved slot and quota if provider submission fails.
        db.delete(run)
        db.commit()
        sweep_keys(uploaded_keys, context=f"assist run {run_id} submit failure")
        raise

    run.provider_job_id = receipt.job_id[:128]
    if receipt.status in _VALID_STATUSES:
        run.status = receipt.status  # type: ignore[assignment]
    db.commit()
    db.refresh(run)
    run.user = user
    return _to_run_read(run, viewer=user)


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def _parse_place_result(
    run: AssistRun, raw_zip: bytes
) -> tuple[AssistResultSummary, str | None, str | None, str | None, list[str]]:
    """Validate and store a ``place`` .osa.zip result, returning summary, title, keys, and cleanup list."""
    parsed = osa_service.read_osa_zip_bytes(raw_zip)
    events = parsed.document.get("events") or []
    if not events or not isinstance(events[0], Mapping):
        raise InvalidOsaDocumentError("Place result archive contains no event.")

    event = events[0]
    event_title = (
        _clean_optional_text(event.get("title"), max_len=255)
        if isinstance(event.get("title"), str)
        else None
    )

    location: AssistLocationRead | None = None
    loc_raw = event.get("location")
    if isinstance(loc_raw, Mapping):
        lat = _finite_float(loc_raw.get("lat"))
        lng = _finite_float(loc_raw.get("lng"))
        if lat is not None and lng is not None:
            radius_m = _finite_float(loc_raw.get("radius_m"))
            confidence = (
                loc_raw.get("confidence") if isinstance(loc_raw.get("confidence"), str) else None
            )
            location = AssistLocationRead(
                lat=lat,
                lng=lng,
                radius_m=radius_m,
                confidence=confidence,
            )

    raw_proof = event.get("proof")
    proof_raw: Mapping[str, Any] = raw_proof if isinstance(raw_proof, Mapping) else {}
    raw_proof_text = proof_raw.get("text")
    proof_text = (
        raw_proof_text.strip()
        if isinstance(raw_proof_text, str) and raw_proof_text.strip()
        else None
    )

    camera: AssistPointRead | None = None
    landmarks: list[AssistPointRead] = []
    candidates: list[AssistCandidateRead] = []
    for pt in proof_raw.get("points") or ():
        if not isinstance(pt, Mapping):
            continue
        lat = _finite_float(pt.get("lat"))
        lng = _finite_float(pt.get("lng"))
        role = pt.get("role")
        if lat is None or lng is None or not isinstance(role, str):
            continue
        raw_label = pt.get("label")
        label = raw_label.strip() if isinstance(raw_label, str) and raw_label.strip() else None
        raw_conf = pt.get("confidence")
        confidence = raw_conf if isinstance(raw_conf, str) else None
        if role == "camera" and camera is None:
            camera = AssistPointRead(lat=lat, lng=lng, label=label, confidence=confidence)
        elif role == "landmark":
            landmarks.append(AssistPointRead(lat=lat, lng=lng, label=label, confidence=confidence))
        elif role == "candidate":
            candidates.append(AssistCandidateRead(lat=lat, lng=lng, label=label))

    storage = get_storage()
    stored_keys: list[str] = []
    osa_key = f"assist/{run.id}/result.osa.zip"
    store(storage, raw_zip, osa_key, "application/zip")
    stored_keys.append(osa_key)

    proof_image_key: str | None = None
    try:
        for media_item in proof_raw.get("media") or ():
            if not isinstance(media_item, Mapping):
                continue
            sha = media_item.get("sha256")
            if not isinstance(sha, str) or sha not in parsed.files:
                continue
            mime = media_item.get("mime")
            content_type = (
                mime if isinstance(mime, str) and mime in ALLOWED_IMAGE_TYPES else "image/jpeg"
            )
            ext = safe_storage_extension(content_type) or ".jpg"
            proof_key = f"assist/{run.id}/proof{ext}"
            try:
                upload_bytes_with_optional_strip(
                    parsed.files[sha], content_type, proof_key, produce_derivatives=False
                )
            except (EvidenceProcessingError, ValueError) as exc:
                logger.warning(
                    "Skipping invalid proof image in assist run %s: %s",
                    run.id,
                    scrub_log(str(exc)),
                )
                continue
            proof_image_key = proof_key
            stored_keys.append(proof_key)

            if run.thumbnail_key is None:
                thumb_bytes = _make_thumb_jpeg(parsed.files[sha], content_type)
                if thumb_bytes is not None:
                    thumb_key = f"assist/{run.id}/thumb.jpg"
                    store(storage, thumb_bytes, thumb_key, DERIVATIVE_CONTENT_TYPE)
                    stored_keys.append(thumb_key)
            break
    except Exception:
        sweep_keys(stored_keys, context=f"assist run {run.id} place result rollback")
        raise

    summary = AssistResultSummary(
        location=location,
        camera=camera,
        landmarks=landmarks,
        proof_text=proof_text,
        candidates=candidates,
    )
    return summary, event_title, osa_key, proof_image_key, stored_keys


def _parse_json_result(body: Mapping[str, Any]) -> AssistResultSummary:
    raw_text = body.get("text")
    text = raw_text.strip() if isinstance(raw_text, str) and raw_text.strip() else None
    area: AssistAreaRead | None = None
    area_raw = body.get("area")
    if isinstance(area_raw, Mapping):
        lat = _finite_float(area_raw.get("lat"))
        lng = _finite_float(area_raw.get("lng"))
        radius_m = _finite_float(area_raw.get("radius_m"))
        if lat is not None and lng is not None and radius_m is not None and radius_m > 0:
            area = AssistAreaRead(lat=lat, lng=lng, radius_m=radius_m)

    candidates: list[AssistCandidateRead] = []
    for cand in body.get("candidates") or ():
        if not isinstance(cand, Mapping):
            continue
        lat = _finite_float(cand.get("lat"))
        lng = _finite_float(cand.get("lng"))
        if lat is None or lng is None:
            continue
        raw_label = cand.get("label")
        label = raw_label.strip() if isinstance(raw_label, str) and raw_label.strip() else None
        candidates.append(AssistCandidateRead(lat=lat, lng=lng, label=label))

    return AssistResultSummary(text=text, area=area, candidates=candidates)


def _sync_active_run(db: Session, run: AssistRun) -> None:
    if run.status not in _ACTIVE_STATUSES or not run.provider_job_id or not is_configured():
        return
    try:
        provider_status = assist_client.get_job(run.provider_job_id)
    except AssistProviderError as exc:
        logger.warning(
            "Unable to sync assist run %s from provider: %s",
            run.id,
            scrub_log(str(exc)),
        )
        return

    run.stage = provider_status.stage[:24] if provider_status.stage else None
    run.stage_detail = provider_status.stage_detail[:240] if provider_status.stage_detail else None
    run.progress = provider_status.progress
    if provider_status.started_at is not None:
        run.started_at = provider_status.started_at
    if provider_status.duration_s is not None:
        run.duration_s = provider_status.duration_s

    if provider_status.status == "queued":
        run.status = "queued"
        db.commit()
        return

    if provider_status.status == "running":
        run.status = "running"
        db.commit()
        return

    if provider_status.status == "failed":
        run.status = "failed"
        run.error_message = provider_status.error
        run.finished_at = provider_status.finished_at or datetime.now(UTC)
        db.commit()
        return

    if provider_status.status == "cancelled":
        run.status = "cancelled"
        run.error_message = provider_status.error
        run.finished_at = provider_status.finished_at or datetime.now(UTC)
        db.commit()
        return

    if provider_status.status != "succeeded":
        db.commit()
        return

    try:
        result = assist_client.get_job_result(run.provider_job_id)
    except AssistProviderError as exc:
        logger.warning(
            "Unable to fetch assist result for run %s: %s",
            run.id,
            scrub_log(str(exc)),
        )
        return

    stored_keys: list[str] = []
    try:
        if result.outcome == "place" and result.raw_bytes is not None:
            summary, event_title, osa_key, proof_key, keys = _parse_place_result(
                run, result.raw_bytes
            )
            stored_keys = keys
            run.outcome = "place"
            run.result_summary = summary.model_dump(mode="json")
            run.result_osa_key = osa_key
            if proof_key is not None:
                run.proof_image_key = proof_key
            if run.thumbnail_key is None and f"assist/{run.id}/thumb.jpg" in keys:
                run.thumbnail_key = f"assist/{run.id}/thumb.jpg"
            if event_title and not run.title:
                run.title = event_title
        elif result.outcome in ("area", "none") and result.json_body is not None:
            summary = _parse_json_result(result.json_body)
            run.outcome = result.outcome  # type: ignore[assignment]
            run.result_summary = summary.model_dump(mode="json")
        else:
            run.status = "failed"
            run.error_message = "Provider returned an invalid result payload."
            run.finished_at = provider_status.finished_at or datetime.now(UTC)
            db.commit()
            return
    except (InvalidOsaDocumentError, InvalidOsaArchiveError, OsaArchiveTooLargeError) as exc:
        sweep_keys(stored_keys, context=f"assist run {run.id} invalid place result")
        run.status = "failed"
        run.error_message = f"Provider returned an invalid OSA archive: {exc}"
        run.finished_at = provider_status.finished_at or datetime.now(UTC)
        db.commit()
        return

    run.status = "succeeded"
    run.finished_at = provider_status.finished_at or datetime.now(UTC)
    try:
        db.commit()
    except Exception:
        db.rollback()
        sweep_keys(stored_keys, context=f"assist run {run.id} result commit rollback")
        raise


def get_run(db: Session, *, run_id: uuid.UUID, viewer: User | None) -> AssistRunRead:
    if not _viewer_can_read_runs(viewer):
        raise AssistRunNotFoundError("Assist run not found.")
    run = (
        db.query(AssistRun)
        .options(joinedload(AssistRun.user))
        .filter(AssistRun.id == run_id)
        .first()
    )
    if run is None:
        raise AssistRunNotFoundError("Assist run not found.")
    _sync_active_run(db, run)
    return _to_run_read(run, viewer=viewer)


def list_runs(
    db: Session,
    *,
    viewer: User | None = None,
    username: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[AssistRunListItem]:
    if not _viewer_can_read_runs(viewer):
        return []
    query = db.query(AssistRun).options(joinedload(AssistRun.user))
    if username:
        query = query.filter(AssistRun.user.has(owner_username_matches(username)))
    rows = (
        query.order_by(AssistRun.created_at.desc(), AssistRun.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return [_to_list_item(row) for row in rows]


def cancel_run(db: Session, *, user: User, run_id: uuid.UUID) -> AssistRunRead:
    run = (
        db.query(AssistRun)
        .options(joinedload(AssistRun.user))
        .filter(AssistRun.id == run_id)
        .first()
    )
    if run is None:
        raise AssistRunNotFoundError("Assist run not found.")
    if run.user_id != user.id and not user.is_admin:
        raise NotAuthorizedError("Only the run author or an admin can cancel this run.")
    if run.status == "cancelled":
        return _to_run_read(run, viewer=user)
    if run.status not in _ACTIVE_STATUSES:
        raise AssistInvalidInputError("Only queued or running runs can be cancelled.")

    if run.provider_job_id and is_configured():
        try:
            assist_client.cancel_job(run.provider_job_id)
        except AssistProviderError as exc:
            logger.warning(
                "Provider cancel failed for assist run %s; marking cancelled locally: %s",
                run.id,
                scrub_log(str(exc)),
            )

    run.status = "cancelled"
    run.finished_at = datetime.now(UTC)
    db.commit()
    return _to_run_read(run, viewer=user)


def get_run_osa_bytes(
    db: Session, *, run_id: uuid.UUID, viewer: User | None = None
) -> tuple[bytes, str]:
    if not _viewer_can_read_runs(viewer):
        raise AssistRunNotFoundError("Assist run not found.")
    run = db.query(AssistRun).filter(AssistRun.id == run_id).first()
    if run is None:
        raise AssistRunNotFoundError("Assist run not found.")
    if run.outcome != "place" or not run.result_osa_key:
        raise AssistResultUnavailableError("No OSA archive is available for this run.")
    try:
        data = read_stored_bytes(run.result_osa_key)
    except (FileNotFoundError, OSError, ValueError, ClientError) as exc:
        raise AssistResultUnavailableError("OSA archive file is not available.") from exc
    return data, f"assist-{run.id}.osa.zip"
