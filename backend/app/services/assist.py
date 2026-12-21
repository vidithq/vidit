"""Geolocation assist orchestration: quotas, OSA packaging, provider sync, and storage."""

from __future__ import annotations

import io
import ipaddress
import json
import logging
import math
import re
import tempfile
import uuid
import zipfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import osa
from botocore.exceptions import ClientError
from sqlalchemy import ColumnElement, func
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.core.constants import ALLOWED_IMAGE_TYPES
from app.core.urls import safe_link_href
from app.errors import (
    AssistAccessDeniedError,
    AssistInvalidInputError,
    AssistNotConfiguredError,
    AssistProviderError,
    AssistQuotaExceededError,
    AssistResultUnavailableError,
    AssistRunNotFoundError,
    NotAuthorizedError,
)
from app.models.assist_run import (
    AssistMode,
    AssistOutcome,
    AssistRun,
    AssistSourceMediaKind,
    AssistStatus,
)
from app.models.event import LAT_MAX, LAT_MIN, LNG_MAX, LNG_MIN, ORIGIN_ASSIST, Event
from app.models.source import EventSource, Source
from app.models.upload import Upload
from app.models.user import User
from app.schemas.admin import AdminAssistRunSummaryRead, AdminAssistStatsRead
from app.schemas.assist import (
    ASSIST_CONTEXT_MAX_LENGTH,
    ASSIST_MAX_MEDIA,
    AssistAreaRead,
    AssistCandidateRead,
    AssistCircleArea,
    AssistConfigRead,
    AssistDraftCreateRead,
    AssistLocationRead,
    AssistMetricsRead,
    AssistPointRead,
    AssistPolygonArea,
    AssistQuotaRead,
    AssistResultSummary,
    AssistRunAuthorRead,
    AssistRunCreate,
    AssistRunListItem,
    AssistRunMediaRead,
    AssistRunRead,
    AssistSearchArea,
    AssistShotRead,
    AssistShotsRead,
    AssistShotsRequest,
    AssistStepRead,
)
from app.schemas.osa import OSA_MIME_PATTERN, OSA_SHA256_PATTERN, OSA_URL_PATTERN
from app.services import assist_client
from app.services import cases as cases_service
from app.services import osa as osa_service
from app.services.case_reads import visible_source_predicate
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
    ParsedOsaInput,
    iter_osa_zip,
)
from app.services.row_locks import lock_row
from app.services.storage import (
    STAGING_KEY_PREFIX,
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
# Strict allowlist for public step.metrics keys; everything else (cost_usd, turns,
# tool_calls, usage, proxy_stats, proof_agent, error, budget_exceeded, etc.) is dropped.
_ALLOWED_STEP_METRIC_KEYS: frozenset[str] = frozenset(
    {
        "frames_kept",
        "shots",
        "candidates",
        "landmarks_matched",
        "media_kind",
        "modality",
        "sensor",
        "zones_resolved",
    }
)
_ACTIVE_RUN_COST_RESERVE_USD: dict[str, float] = {"geolocate": 2.50, "prove": 0.50}
_MAX_MERCATOR_LAT = 85.0
_STALE_RUN_TIMEOUT = timedelta(minutes=45)


@dataclass(frozen=True)
class _PreparedMedia:
    """One media file of a run input, read from ``storage_key`` or held in ``data``."""

    kind: AssistSourceMediaKind
    mime: str | None
    storage_key: str | None = None
    data: bytes | None = None


@dataclass(frozen=True)
class _PreparedAssistInput:
    osa_zip_bytes: bytes
    source_url: str | None
    source_posted_at: datetime | None
    source_id: uuid.UUID | None
    title: str | None
    thumbnail_bytes: bytes | None
    is_video: bool = False
    source_media: tuple[_PreparedMedia, ...] = ()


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


def viewer_can_read_runs(viewer: User | None) -> bool:
    return not settings.geolocation_assist_allowlist or _user_can_use_assist(viewer)


def visible_runs(viewer: User | None) -> tuple[ColumnElement[bool], ...]:
    """The runs ``viewer`` reads: a withheld run stays readable for an admin only."""
    if viewer is not None and viewer.is_admin:
        return ()
    return (AssistRun.hidden_at.is_(None),)


def _utc_day_window(now: datetime) -> tuple[datetime, datetime]:
    day_start = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return day_start, day_start + timedelta(days=1)


def _utc_month_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _monthly_budget_exhausted(db: Session, now: datetime) -> bool:
    cap = settings.geolocation_assist_monthly_budget_usd
    if cap <= 0:
        return False
    month_start = _utc_month_start(now)
    spent = (
        db.query(func.coalesce(func.sum(AssistRun.cost_usd), 0.0))
        .filter(AssistRun.created_at >= month_start, AssistRun.cost_usd.isnot(None))
        .scalar()
        or 0.0
    )
    # Reserve estimated upper-bound spend for active runs whose final cost is not recorded yet.
    active_uncosted = (
        db.query(AssistRun.mode, func.count(AssistRun.id))
        .filter(
            AssistRun.created_at >= month_start,
            AssistRun.status.in_(_ACTIVE_STATUSES),
            AssistRun.cost_usd.is_(None),
        )
        .group_by(AssistRun.mode)
        .all()
    )
    reserved = sum(
        int(count) * _ACTIVE_RUN_COST_RESERVE_USD.get(str(mode), 2.50)
        for mode, count in active_uncosted
    )
    return (float(spent) + reserved) >= cap


def _user_quota(db: Session, user: User, now: datetime) -> AssistQuotaRead:
    day_start, resets_at = _utc_day_window(now)
    # Failed runs remain counted against daily limits (no quota refund on failure).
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
        budget_exhausted=_monthly_budget_exhausted(db, now),
        resets_at=resets_at,
    )


def get_config(db: Session, user: User | None) -> AssistConfigRead:
    if not _user_can_use_assist(user):
        return AssistConfigRead(enabled=False, modes=[], quota=None)
    quota = _user_quota(db, user, datetime.now(UTC)) if user is not None else None
    return AssistConfigRead(enabled=True, modes=list(_ENABLED_MODES), quota=quota)


def _enforce_quotas(db: Session, *, user: User, mode: AssistMode, now: datetime) -> None:
    day_start, _resets_at = _utc_day_window(now)

    if _monthly_budget_exhausted(db, now):
        raise AssistQuotaExceededError(
            "Monthly geolocation assist capacity has been reached. Try again next month."
        )

    if settings.geolocation_assist_global_daily_cap > 0:
        global_count = (
            db.query(func.count(AssistRun.id)).filter(AssistRun.created_at >= day_start).scalar()
            or 0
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
                AssistRun.mode == mode,
                AssistRun.created_at >= day_start,
            )
            .scalar()
            or 0
        )
        mode_limit = (
            settings.geolocation_assist_daily_geolocate_limit
            if mode == "geolocate"
            else settings.geolocation_assist_daily_prove_limit
        )
        if user_mode_count >= mode_limit:
            raise AssistQuotaExceededError(
                f"Daily {mode} quota reached ({mode_limit} per day). Resets at 00:00 UTC."
            )


def check_can_start_run(db: Session, *, user: User, mode: AssistMode) -> None:
    """Validate configuration, access, active-run guard, and daily/monthly caps before staging media."""
    if not is_configured():
        raise AssistNotConfiguredError("Geolocation assist is not configured on this instance.")
    if not _user_can_use_assist(user):
        raise AssistAccessDeniedError("Geolocation assist is restricted on this instance.")
    _enforce_quotas(db, user=user, mode=mode, now=datetime.now(UTC))


_CONTROL_AND_BIDI_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    r"\u200b-\u200f\u202a-\u202e\u2066-\u2069\u061c\ufeff]"
)
_EXCESS_BLANK_LINES_RE = re.compile(r"\n{3,}")
_PROMPT_DELIMITER_TAG_RE = re.compile(
    r"<\|[^|\n]{0,64}\|>|</?[A-Za-z_][A-Za-z0-9_.:-]{0,64}(?:\s[^>\n]{0,120})?>"
)
_CODE_FENCE_RE = re.compile(r"```+")
_RAW_URL_RE = re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)
_INLINE_SPACES_RE = re.compile(r"[ \t]{2,}")
_INTERNAL_TELEMETRY_RE = re.compile(
    r"(?:^\s*\d+\s+turn\(s\)(?:\s*,\s*\d+\s+tool\s+call\(s\))?\s*$|"
    r"^\s*\d+\s+tool\s+call\(s\)\s*$)",
    re.IGNORECASE,
)
_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")
_PROOF_TEXT_MAX_LEN = 2000
_SUMMARY_TEXT_MAX_LEN = 1500


def _clean_optional_text(value: str | None, *, max_len: int, multiline: bool = False) -> str | None:
    if value is None or not isinstance(value, str):
        return None
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    normalized = _CONTROL_AND_BIDI_RE.sub("", normalized)
    if multiline:
        lines = [line.rstrip() for line in normalized.split("\n")]
        cleaned = _EXCESS_BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()
    else:
        cleaned = " ".join(normalized.split()).strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _clean_context_text(value: str | None) -> str | None:
    """Clean analyst context and strip prompt-delimiter tags, LLM control tokens, and code fences."""
    cleaned = _clean_optional_text(value, max_len=ASSIST_CONTEXT_MAX_LENGTH * 2, multiline=True)
    if cleaned is None:
        return None
    cleaned = _CODE_FENCE_RE.sub("", cleaned)
    cleaned = _PROMPT_DELIMITER_TAG_RE.sub("", cleaned)
    lines = [_INLINE_SPACES_RE.sub(" ", line).strip() for line in cleaned.split("\n")]
    cleaned = _EXCESS_BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()
    if not cleaned:
        return None
    return cleaned[:ASSIST_CONTEXT_MAX_LENGTH]


def _clean_provider_output_text(
    value: str | None, *, max_len: int, multiline: bool = False
) -> str | None:
    """Sanitize provider text shown publicly: strip control/bidi chars and raw URLs."""
    cleaned = _clean_optional_text(value, max_len=max_len * 2, multiline=multiline)
    if cleaned is None:
        return None
    cleaned = _RAW_URL_RE.sub("", cleaned)
    if multiline:
        lines = [_INLINE_SPACES_RE.sub(" ", line).strip() for line in cleaned.split("\n")]
        cleaned = _EXCESS_BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()
    else:
        cleaned = " ".join(cleaned.split()).strip()
    if not cleaned:
        return None
    return cleaned[:max_len]


def _neutral_media_filename(mime: str | None, fallback_kind: str = "image") -> str:
    ext = (safe_storage_extension(mime) if isinstance(mime, str) and mime else None) or (
        ".mp4" if fallback_kind == "video" else ".jpg"
    )
    return f"media{ext}"


def _strip_trace_from_result_zip(raw_zip: bytes) -> bytes:
    """Remove all ``*:trace`` extensions from ``document.osa.json`` before storing a public result zip."""
    buf_in = io.BytesIO(raw_zip)
    with zipfile.ZipFile(buf_in, "r") as zin:
        if "document.osa.json" not in zin.namelist():
            return raw_zip
        doc = json.loads(zin.read("document.osa.json").decode("utf-8"))
        changed = False
        if isinstance(doc, dict):
            for ev in doc.get("events") or ():
                if isinstance(ev, dict):
                    for key in [k for k in ev if isinstance(k, str) and k.endswith(":trace")]:
                        ev.pop(key, None)
                        changed = True
        if not changed:
            return raw_zip
        buf_out = io.BytesIO()
        with zipfile.ZipFile(buf_out, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                data = (
                    json.dumps(doc, ensure_ascii=False).encode("utf-8")
                    if info.filename == "document.osa.json"
                    else zin.read(info.filename)
                )
                zout.writestr(info, data)
    return buf_out.getvalue()


def _neutralize_osa_zip_for_provider(raw_zip: bytes) -> bytes:
    """Replace user-chosen filenames and sanitize titles inside an input .osa.zip before sending."""
    buf_in = io.BytesIO(raw_zip)
    buf_out = io.BytesIO()
    with (
        zipfile.ZipFile(buf_in, "r") as zin,
        zipfile.ZipFile(buf_out, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "document.osa.json":
                doc = json.loads(data.decode("utf-8"))
                if isinstance(doc, dict):
                    for src in doc.get("sources") or ():
                        if not isinstance(src, dict):
                            continue
                        if isinstance(src.get("title"), str):
                            clean_title = _clean_context_text(src["title"])
                            if clean_title:
                                src["title"] = clean_title[:255]
                            else:
                                src.pop("title", None)
                        media = src.get("media")
                        if isinstance(media, dict):
                            mime = media.get("mime") if isinstance(media.get("mime"), str) else None
                            fallback = "video" if (mime or "").startswith("video/") else "image"
                            media["filename"] = _neutral_media_filename(mime, fallback)
                data = json.dumps(doc, ensure_ascii=False).encode("utf-8")
            zout.writestr(info, data)
    return buf_out.getvalue()


def _normalize_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _validate_optional_url(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if _CONTROL_AND_BIDI_RE.search(cleaned) or any(ch.isspace() for ch in cleaned):
        raise AssistInvalidInputError("source_url contains invalid characters.")
    if not OSA_URL_PATTERN.fullmatch(cleaned) or safe_link_href(cleaned) is None:
        raise AssistInvalidInputError("source_url must be a valid http or https URL.")
    parsed = urlparse(cleaned)
    if parsed.username is not None or parsed.password is not None:
        raise AssistInvalidInputError("source_url must not include embedded credentials.")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise AssistInvalidInputError("source_url must point to a public host.")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if "." not in host:
            raise AssistInvalidInputError("source_url must point to a public host.") from None
    else:
        if not ip.is_global:
            raise AssistInvalidInputError("source_url must point to a public host.")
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


def _prepare_retry_input(
    db: Session,
    *,
    user: User,
    payload: AssistRunCreate,
) -> _PreparedAssistInput:
    if payload.retry_from_run_id is None:
        raise AssistInvalidInputError("retry_from_run_id is required.")
    prev = (
        db.query(AssistRun)
        .filter(AssistRun.id == payload.retry_from_run_id, *visible_runs(user))
        .first()
    )
    if prev is None or prev.user_id != user.id:
        raise AssistInvalidInputError("Previous assist run not found.")

    if prev.source_id is not None:
        return _prepare_source_input(
            db,
            user=user,
            payload=payload.model_copy(update={"source_id": prev.source_id}),
        )

    osa_zip_bytes: bytes | None = None
    for key in (
        f"{STAGING_KEY_PREFIX}assist/{prev.id}/input.osa.zip",
        f"assist/{prev.id}/input.osa.zip",
        prev.result_osa_key,
    ):
        if not key:
            continue
        try:
            osa_zip_bytes = read_stored_bytes(key)
            break
        except (FileNotFoundError, OSError, ValueError, ClientError):
            continue
    if osa_zip_bytes is None:
        raise AssistInvalidInputError(
            "Previous run media is no longer available; fetch the link or upload the file again."
        )

    source_url = _validate_optional_url(payload.source_url) or prev.source_url
    if payload.source_kind == "upload" and source_url is None:
        raise AssistInvalidInputError("source_url is required when uploading media directly.")
    source_posted_at = _normalize_utc(payload.source_posted_at) or prev.source_posted_at
    title = _clean_optional_text(payload.title, max_len=255) or prev.title

    thumb_bytes: bytes | None = None
    if prev.thumbnail_key:
        try:
            thumb_bytes = read_stored_bytes(prev.thumbnail_key)
        except (FileNotFoundError, OSError, ValueError, ClientError):
            thumb_bytes = None

    is_video = False
    source_media = tuple(
        _PreparedMedia(
            kind=entry["kind"], mime=content_type_of_key(entry["key"]), storage_key=entry["key"]
        )
        for entry in _stored_source_media(prev)
    )
    try:
        parsed_prev = osa_service.read_osa_zip_bytes(osa_zip_bytes)
        is_video = _osa_document_has_video(parsed_prev.document, parsed_prev.files)
        if not source_media:
            source_media = _extract_osa_source_media(parsed_prev.document, parsed_prev.files)
    except (InvalidOsaDocumentError, InvalidOsaArchiveError, OsaArchiveTooLargeError):
        is_video = False

    return _PreparedAssistInput(
        osa_zip_bytes=osa_zip_bytes,
        source_url=source_url,
        source_posted_at=source_posted_at,
        source_id=None,
        title=title,
        thumbnail_bytes=thumb_bytes,
        is_video=is_video,
        source_media=source_media,
    )


def _prepare_upload_input(
    db: Session,
    *,
    user: User,
    payload: AssistRunCreate,
    now: datetime,
) -> _PreparedAssistInput:
    if payload.upload_id is None:
        raise AssistInvalidInputError(
            f"upload_id is required when source_kind is '{payload.source_kind}'."
        )
    cleaned_url = _validate_optional_url(payload.source_url)
    if payload.source_kind == "upload" and cleaned_url is None:
        raise AssistInvalidInputError("source_url is required when uploading media directly.")
    cleaned_title = _clean_optional_text(payload.title, max_len=255)
    posted_at = _normalize_utc(payload.source_posted_at)

    upload_ids = list(dict.fromkeys([payload.upload_id, *payload.additional_upload_ids]))
    uploads = {
        upload.id: upload
        for upload in db.query(Upload)
        .filter(
            Upload.id.in_(upload_ids),
            Upload.uploader_id == user.id,
            Upload.purpose == "source",
        )
        .all()
    }

    source_entries: list[dict[str, Any]] = []
    media_streams: dict[str, tuple[Callable[[], Iterator[bytes]], str]] = {}
    source_media: list[_PreparedMedia] = []
    thumb_bytes: bytes | None = None
    for upload_id in upload_ids:
        upload = uploads.get(upload_id)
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
        if sha256 in media_streams:
            continue
        if get_storage().head_size(upload.storage_key) is None:
            raise AssistInvalidInputError("Staged upload file is missing from storage.")

        media_entry: dict[str, Any] = {"sha256": sha256, "mime": mime}
        if upload.original_sha256 and OSA_SHA256_PATTERN.fullmatch(upload.original_sha256.lower()):
            media_entry["original_sha256"] = upload.original_sha256.lower()
        # Use a neutral MIME-derived filename so attacker-chosen filenames never enter the engine prompt.
        media_entry["filename"] = _neutral_media_filename(mime, upload.kind)

        source_entry: dict[str, Any] = {"id": str(uuid.uuid4()), "media": media_entry}
        if cleaned_url is not None:
            link_entry: dict[str, Any] = {"url": cleaned_url}
            if posted_at is not None:
                link_entry["posted_at"] = format_instant(posted_at)
            source_entry["links"] = [link_entry]
        if cleaned_title is not None:
            source_entry["title"] = cleaned_title
        source_entries.append(source_entry)
        media_streams[sha256] = (_stream_storage_key(upload.storage_key), mime)

        source_media.append(
            _PreparedMedia(kind=upload.kind, mime=mime, storage_key=upload.storage_key)
        )
        if thumb_bytes is None and upload.kind == "image":
            thumb_bytes = _read_existing_thumb_or_build(upload.storage_key, mime)

    _check_media_limits([upload.kind for upload in uploads.values()])

    document: dict[str, Any] = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": PRODUCER_TOOL, "version": PRODUCER_VERSION},
        "created_at": format_instant(now),
        "events": [],
        "sources": source_entries,
    }
    try:
        osa.validate(document)
    except osa.ValidationError as exc:
        raise AssistInvalidInputError(str(exc)) from exc

    return _PreparedAssistInput(
        osa_zip_bytes=_build_zip_bytes(document, media_streams),
        source_url=cleaned_url,
        source_posted_at=posted_at,
        source_id=None,
        title=cleaned_title,
        thumbnail_bytes=thumb_bytes,
        is_video=any(upload.kind == "video" for upload in uploads.values()),
        source_media=tuple(source_media),
    )


def _check_media_limits(kinds: list[str]) -> None:
    """Refuse a run input over the media limits: ``ASSIST_MAX_MEDIA`` files, one video at most."""
    if len(kinds) > ASSIST_MAX_MEDIA:
        raise AssistInvalidInputError(f"A run takes at most {ASSIST_MAX_MEDIA} media files.")
    if kinds.count("video") > 1:
        raise AssistInvalidInputError("A run takes one video at most.")


def _stored_source_media(run: AssistRun) -> list[dict[str, Any]]:
    return [
        entry
        for entry in run.source_media or ()
        if isinstance(entry, Mapping)
        and isinstance(entry.get("key"), str)
        and entry.get("kind") in ("image", "video")
    ]


def _extract_osa_source_media(
    document: Mapping[str, Any], files: Mapping[str, bytes]
) -> tuple[_PreparedMedia, ...]:
    """List the bundled photo and video files of the document sources, in source order."""
    found: dict[str, _PreparedMedia] = {}
    for src in document.get("sources") or ():
        if not isinstance(src, Mapping):
            continue
        media = src.get("media")
        if not isinstance(media, Mapping):
            continue
        sha = media.get("sha256")
        mime = media.get("mime")
        if isinstance(sha, str) and sha in files and sha not in found and isinstance(mime, str):
            low = mime.lower()
            if low.startswith("video/"):
                found[sha] = _PreparedMedia(kind="video", mime=mime, data=files[sha])
            elif low in ALLOWED_IMAGE_TYPES or low.startswith("image/"):
                found[sha] = _PreparedMedia(kind="image", mime=mime, data=files[sha])
    return tuple(found.values())


def _osa_document_has_video(document: Mapping[str, Any], files: Mapping[str, bytes]) -> bool:
    for src in document.get("sources") or ():
        if not isinstance(src, Mapping):
            continue
        media = src.get("media")
        if not isinstance(media, Mapping):
            continue
        sha = media.get("sha256")
        mime = media.get("mime")
        if (
            isinstance(sha, str)
            and sha in files
            and isinstance(mime, str)
            and mime.lower().startswith("video/")
        ):
            return True
    return False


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

    has_bundled_media = False
    for src in sources:
        if not isinstance(src, Mapping):
            continue
        media = src.get("media")
        if not isinstance(media, Mapping):
            continue
        sha = media.get("sha256")
        if isinstance(sha, str) and sha in parsed.files:
            has_bundled_media = True
            break
    if not has_bundled_media:
        raise AssistInvalidInputError(
            "OSA archive must include at least one bundled source photo or video."
        )

    osa_zip_bytes = _neutralize_osa_zip_for_provider(
        osa_raw_bytes if is_zip else _build_zip_bytes(parsed.document, {})
    )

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
    source_posted_at = _normalize_utc(payload.source_posted_at)
    if isinstance(sources[0], Mapping):
        links = sources[0].get("links") or []
        if links and isinstance(links[0], Mapping):
            if source_url is None and isinstance(links[0].get("url"), str):
                source_url = links[0]["url"].strip() or None
            if source_posted_at is None and isinstance(links[0].get("posted_at"), str):
                try:
                    raw_pa = links[0]["posted_at"].strip().replace("Z", "+00:00")
                    source_posted_at = _normalize_utc(datetime.fromisoformat(raw_pa))
                except ValueError:
                    pass

    thumb_bytes = _extract_osa_thumbnail(parsed.document, parsed.files)
    source_media = _extract_osa_source_media(parsed.document, parsed.files)
    _check_media_limits([media.kind for media in source_media])
    return _PreparedAssistInput(
        osa_zip_bytes=osa_zip_bytes,
        source_url=source_url,
        source_posted_at=source_posted_at,
        source_id=None,
        title=title,
        thumbnail_bytes=thumb_bytes,
        is_video=_osa_document_has_video(parsed.document, parsed.files),
        source_media=source_media,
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
        osa_zip_bytes = _neutralize_osa_zip_for_provider(b"".join(export_payload.chunks))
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
    source_posted_at = _normalize_utc(payload.source_posted_at)
    if source is not None and source.links:
        if source_url is None:
            source_url = source.links[0].url
        if source_posted_at is None and source.links[0].posted_at is not None:
            source_posted_at = _normalize_utc(source.links[0].posted_at)

    thumb_bytes: bytes | None = None
    if source is not None and source.media is not None and source.media.kind == "image":
        key = get_storage().key_from_url(source.media.storage_url)
        if key is not None:
            mime = source.media.mime or content_type_of_key(key)
            thumb_bytes = _read_existing_thumb_or_build(key, mime)

    return _PreparedAssistInput(
        osa_zip_bytes=osa_zip_bytes,
        source_url=source_url,
        source_posted_at=source_posted_at,
        source_id=payload.source_id,
        title=title,
        thumbnail_bytes=thumb_bytes,
        is_video=bool(
            source is not None and source.media is not None and source.media.kind == "video"
        ),
    )


def _validate_mode_inputs(payload: AssistRunCreate) -> None:
    if payload.mode == "prove":
        if payload.target is None:
            raise AssistInvalidInputError("target coordinates are required in prove mode.")
        if abs(payload.target.lat) > _MAX_MERCATOR_LAT:
            raise AssistInvalidInputError("target latitude must be between -85 and 85 degrees.")
        if payload.search_area is not None:
            raise AssistInvalidInputError("search_area is only allowed in geolocate mode.")
    elif payload.target is not None:
        raise AssistInvalidInputError("target is only allowed in prove mode.")

    if payload.search_area is not None:
        if payload.search_area.kind == "circle":
            if abs(payload.search_area.lat) > _MAX_MERCATOR_LAT:
                raise AssistInvalidInputError(
                    "search_area latitude must be between -85 and 85 degrees."
                )
        else:
            for ring in payload.search_area.coordinates:
                for pos in ring:
                    if abs(pos[1]) > _MAX_MERCATOR_LAT:
                        raise AssistInvalidInputError(
                            "search_area polygon latitudes must be between -85 and 85 degrees."
                        )


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def _parse_iso_optional(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return format_instant(_normalize_utc(dt) or dt)


def _sanitize_step_metric_value(value: Any) -> Any:
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, str):
        return _clean_provider_output_text(value, max_len=120)
    return None


def _sanitize_step_metrics(raw_metrics: Any) -> dict[str, Any]:
    """Recursively keep only strictly allowlisted public scalar metrics on step entries."""
    if not isinstance(raw_metrics, Mapping):
        return {}
    cleaned: dict[str, Any] = {}
    for k, v in raw_metrics.items():
        ks = str(k)
        if ks.startswith("_") or ks not in _ALLOWED_STEP_METRIC_KEYS:
            continue
        if isinstance(v, Mapping):
            nested = _sanitize_step_metrics(v)
            if nested:
                cleaned[ks] = nested
        else:
            safe_val = _sanitize_step_metric_value(v)
            if safe_val is not None:
                cleaned[ks] = safe_val
    return cleaned


def _sanitize_steps(raw_steps: Any) -> list[dict[str, Any]] | None:
    if not isinstance(raw_steps, list):
        return None
    cleaned: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_steps):
        if not isinstance(entry, Mapping):
            continue
        raw_id = entry.get("id") or entry.get("name")
        step_id = (
            _clean_optional_text(str(raw_id), max_len=64) if raw_id else None
        ) or f"step-{idx + 1}"
        raw_label = entry.get("label") or entry.get("name")
        label = (
            _clean_provider_output_text(str(raw_label), max_len=160) if raw_label else None
        ) or step_id
        raw_status = entry.get("status")
        status_str = (
            _clean_optional_text(str(raw_status), max_len=32) if raw_status else None
        ) or "completed"
        raw_stage = entry.get("stage")
        stage_str = (
            _clean_optional_text(raw_stage, max_len=24) if isinstance(raw_stage, str) else None
        )
        raw_detail = entry.get("detail")
        detail_str = (
            _clean_provider_output_text(raw_detail, max_len=240)
            if isinstance(raw_detail, str)
            else None
        )
        if detail_str and _INTERNAL_TELEMETRY_RE.fullmatch(detail_str):
            detail_str = None
        step_metrics = _sanitize_step_metrics(entry.get("metrics"))
        cleaned.append(
            {
                "id": step_id,
                "stage": stage_str,
                "label": label,
                "status": status_str,
                "started_at": _parse_iso_optional(entry.get("started_at")),
                "finished_at": _parse_iso_optional(entry.get("finished_at")),
                "duration_s": _finite_float(entry.get("duration_s")),
                "detail": detail_str,
                "metrics": step_metrics,
            }
        )
    return cleaned


def _extract_metrics(
    raw_metrics: Mapping[str, Any] | None, trace: Mapping[str, Any] | None
) -> dict[str, Any] | None:
    if not isinstance(raw_metrics, Mapping) and not isinstance(trace, Mapping):
        return None
    source_metrics = raw_metrics if isinstance(raw_metrics, Mapping) else {}
    trace_map = trace if isinstance(trace, Mapping) else {}

    engine_version = source_metrics.get("engine_version") or trace_map.get("engine_version")
    engine_version_str = (
        str(engine_version).strip()[:64]
        if isinstance(engine_version, str) and engine_version.strip()
        else None
    )

    layers_raw = source_metrics.get("imagery_layers")
    imagery_layers: list[str] = []
    if isinstance(layers_raw, list):
        imagery_layers = [str(x).strip() for x in layers_raw if isinstance(x, str) and x.strip()]
    elif isinstance(trace_map.get("imagery_sources"), list):
        layers_set: set[str] = set()
        for src_entry in trace_map.get("imagery_sources") or ():
            if isinstance(src_entry, Mapping):
                provider = src_entry.get("provider")
                if isinstance(provider, str) and provider.strip():
                    layers_set.add(provider.strip())
        imagery_layers = sorted(layers_set)

    tool_calls_raw = source_metrics.get("tool_calls")
    if tool_calls_raw is None and isinstance(trace_map.get("tools_used"), list):
        tool_calls_raw = len(trace_map["tools_used"])
    tool_calls = (
        int(tool_calls_raw)
        if isinstance(tool_calls_raw, int) and not isinstance(tool_calls_raw, bool)
        else None
    )

    landmarks_raw = source_metrics.get("landmarks_matched")
    if landmarks_raw is None and isinstance(trace_map.get("landmarks"), list):
        landmarks_raw = len(trace_map["landmarks"])
    landmarks_matched = (
        int(landmarks_raw)
        if isinstance(landmarks_raw, int) and not isinstance(landmarks_raw, bool)
        else None
    )

    raw_cam = trace_map.get("camera")
    cam: Mapping[str, Any] = raw_cam if isinstance(raw_cam, Mapping) else {}
    accuracy_m = _finite_float(
        source_metrics.get("accuracy_m")
        if source_metrics.get("accuracy_m") is not None
        else cam.get("mean_ground_residual_m")
    )
    heading = _finite_float(
        source_metrics.get("camera_heading_deg")
        if source_metrics.get("camera_heading_deg") is not None
        else trace_map.get("camera_heading_deg")
    )

    payload = {
        "engine_version": engine_version_str,
        "imagery_layers": imagery_layers,
        "tool_calls": tool_calls,
        "landmarks_matched": landmarks_matched,
        "accuracy_m": accuracy_m,
        "camera_heading_deg": heading,
    }
    if all(v is None or v == [] for v in payload.values()):
        return None
    return payload


def _apply_trace_data(
    run: AssistRun,
    *,
    raw_steps: Any = None,
    raw_metrics: Mapping[str, Any] | None = None,
    raw_cost_usd: float | None = None,
    trace: Mapping[str, Any] | None = None,
) -> None:
    steps_source = (
        raw_steps
        if raw_steps is not None
        else (trace.get("steps") if isinstance(trace, Mapping) else None)
    )
    sanitized_steps = _sanitize_steps(steps_source)
    if sanitized_steps is not None:
        run.steps = sanitized_steps

    metrics = _extract_metrics(raw_metrics, trace)
    if metrics is not None:
        run.metrics = metrics

    cost = _finite_float(raw_cost_usd)
    if cost is None and isinstance(trace, Mapping):
        cost = _finite_float(trace.get("cost_usd"))
    if cost is not None and cost >= 0:
        run.cost_usd = round(cost, 6)


def _extract_event_trace_extension(event: Mapping[str, Any]) -> Mapping[str, Any] | None:
    for key, value in event.items():
        if isinstance(key, str) and key.endswith(":trace") and isinstance(value, Mapping):
            return value
    return None


def _author_read(user: User) -> AssistRunAuthorRead:
    return AssistRunAuthorRead(username=user.username, avatar_url=user.avatar_url)


def _run_outcome(run: AssistRun) -> AssistOutcome | None:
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
        outcome=_run_outcome(run),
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
        stored = _stored_source_media(run)
        if stored:
            resolved[run.id] = [
                AssistRunMediaRead(url=storage.public_url(entry["key"]), kind=entry["kind"])
                for entry in stored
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
            .order_by(EventSource.event_id.asc(), EventSource.position.asc())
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


def _to_run_read(db: Session, run: AssistRun, *, viewer: User | None) -> AssistRunRead:
    search_area: AssistSearchArea | None = None
    if run.search_area is not None:
        if run.search_area.get("kind") == "circle":
            search_area = AssistCircleArea.model_validate(run.search_area)
        elif run.search_area.get("kind") == "polygon":
            search_area = AssistPolygonArea.model_validate(run.search_area)

    summary = (
        AssistResultSummary.model_validate(run.result_summary)
        if run.result_summary is not None
        else None
    )
    if summary and run.mode == "prove":
        summary.area = None
    steps = [AssistStepRead.model_validate(s) for s in (run.steps or []) if isinstance(s, Mapping)]
    metrics = (
        AssistMetricsRead.model_validate(run.metrics) if isinstance(run.metrics, Mapping) else None
    )
    can_cancel = bool(
        viewer is not None and run.status in _ACTIVE_STATUSES and viewer.id == run.user_id
    )
    source_media = _resolve_runs_source_media_map(db, [run], viewer=viewer).get(run.id)
    return AssistRunRead(
        **_to_list_item(run, source_media=source_media).model_dump(),
        stage=run.stage,
        stage_detail=run.stage_detail,
        progress=run.progress,
        source_id=run.source_id,
        source_posted_at=run.source_posted_at,
        context=run.context,
        search_area=search_area,
        target_lat=run.target_lat,
        target_lng=run.target_lng,
        result_summary=summary,
        steps=steps,
        metrics=metrics,
        has_osa_archive=bool(run.result_osa_key),
        can_cancel=can_cancel,
        error_message=run.error_message,
        started_at=run.started_at,
        hidden_at=run.hidden_at,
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
    if payload.additional_upload_ids and (
        payload.upload_id is None or payload.source_kind not in ("link", "upload")
    ):
        raise AssistInvalidInputError(
            "additional_upload_ids requires upload_id and source_kind 'link' or 'upload'."
        )

    now = datetime.now(UTC)
    if (
        payload.retry_from_run_id is not None
        and payload.upload_id is None
        and payload.source_id is None
    ):
        prepared = _prepare_retry_input(db, user=user, payload=payload)
    elif payload.source_kind in ("link", "upload"):
        prepared = _prepare_upload_input(db, user=user, payload=payload, now=now)
    elif payload.source_kind == "osa":
        prepared = _prepare_osa_input(
            payload=payload,
            osa_raw_bytes=osa_raw_bytes,
            osa_filename=osa_filename,
            osa_content_type=osa_content_type,
        )
    else:
        prepared = _prepare_source_input(db, user=user, payload=payload)

    if payload.clip_ranges is not None and not prepared.is_video:
        raise AssistInvalidInputError("clip_ranges is only supported for video media.")

    cleaned_context = _clean_context_text(payload.context)

    # Lock the user row to prevent concurrent submits from bypassing the active-run or daily caps.
    lock_row(db, User, User.id == user.id).first()
    _enforce_quotas(db, user=user, mode=payload.mode, now=now)

    run_id = uuid.uuid4()
    uploaded_keys: list[str] = []
    thumbnail_key: str | None = None
    source_media: list[dict[str, Any]] = []
    storage = get_storage()
    # Route transitory input packages to S3_STAGING_BUCKET (7-day expiry, outside Object Lock).
    input_osa_key = f"{STAGING_KEY_PREFIX}assist/{run_id}/input.osa.zip"
    store(storage, prepared.osa_zip_bytes, input_osa_key, "application/zip")
    uploaded_keys.append(input_osa_key)
    if prepared.thumbnail_bytes is not None:
        thumbnail_key = f"assist/{run_id}/thumb.jpg"
        store(storage, prepared.thumbnail_bytes, thumbnail_key, DERIVATIVE_CONTENT_TYPE)
        uploaded_keys.append(thumbnail_key)
    for position, media in enumerate(prepared.source_media if prepared.source_id is None else ()):
        media_mime = media.mime or ("video/mp4" if media.kind == "video" else "image/jpeg")
        media_ext = safe_storage_extension(media_mime) or (
            ".mp4" if media.kind == "video" else ".jpg"
        )
        suffix = "" if position == 0 else f"_{position + 1}"
        dest_media_key = f"assist/{run_id}/source{suffix}{media_ext}"
        copied = False
        if media.storage_key is not None:
            try:
                with tempfile.TemporaryDirectory(prefix="vidit_assist_src_") as td:
                    tmp_path = Path(td) / f"source{media_ext}"
                    storage.get_to_path(media.storage_key, tmp_path)
                    with tmp_path.open("rb") as fh:
                        storage.put(fh, dest_media_key, media_mime)
                copied = True
            except (FileNotFoundError, OSError, ValueError, ClientError):
                copied = False
        elif media.data is not None:
            store(storage, media.data, dest_media_key, media_mime)
            copied = True
        if copied:
            source_media.append({"key": dest_media_key, "kind": media.kind})
            uploaded_keys.append(dest_media_key)

    run = AssistRun(
        id=run_id,
        user_id=user.id,
        mode=payload.mode,
        status="queued",
        source_kind=payload.source_kind,
        source_url=prepared.source_url,
        source_posted_at=prepared.source_posted_at,
        source_id=prepared.source_id,
        title=prepared.title,
        context=cleaned_context,
        search_area=(
            payload.search_area.model_dump(mode="json") if payload.search_area is not None else None
        ),
        target_lat=payload.target.lat if payload.target is not None else None,
        target_lng=payload.target.lng if payload.target is not None else None,
        thumbnail_key=thumbnail_key,
        source_media=source_media or None,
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
    if payload.clip_ranges is not None:
        provider_request["clip_ranges"] = [
            {"start_s": r.start_s, "end_s": r.end_s} for r in payload.clip_ranges
        ]

    try:
        receipt = assist_client.submit_job(provider_request, prepared.osa_zip_bytes)
    except assist_client.AssistProviderBadRequestError as exc:
        db.delete(run)
        db.commit()
        sweep_keys(uploaded_keys, context=f"assist run {run_id} submit bad request")
        raise AssistInvalidInputError(str(exc)) from exc
    except Exception:
        # Release the reserved slot and quota if provider submission itself failed before queueing.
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
    return _to_run_read(db, run, viewer=user)


def detect_shots(
    db: Session,
    *,
    user: User,
    payload: AssistShotsRequest,
) -> AssistShotsRead:
    """Detect shots in a staged video upload or Vidit source via the assist provider."""
    if not is_configured():
        raise AssistNotConfiguredError("Geolocation assist is not configured on this instance.")
    if not _user_can_use_assist(user):
        raise AssistAccessDeniedError("Geolocation assist is restricted on this instance.")

    now = datetime.now(UTC)
    storage = get_storage()
    if payload.upload_id is not None:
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
        if upload.kind != "video":
            raise AssistInvalidInputError("Shot detection requires a video file.")
        storage_key = upload.storage_key
        mime = upload.mime or content_type_of_key(storage_key) or "video/mp4"
    else:
        assert payload.source_id is not None
        source = (
            db.query(Source)
            .options(joinedload(Source.media))
            .filter(Source.id == payload.source_id)
            .first()
        )
        if source is None or not cases_service.source_visible_to(
            db, source, user, allow_removed_for_owner=True
        ):
            raise AssistInvalidInputError("Source not found or not accessible.")
        if source.media is None or source.media.kind != "video":
            raise AssistInvalidInputError("Shot detection requires a video source.")
        resolved_key = storage.key_from_url(source.media.storage_url)
        if resolved_key is None:
            raise AssistInvalidInputError("Source video file is missing from storage.")
        storage_key = resolved_key
        mime = source.media.mime or content_type_of_key(storage_key) or "video/mp4"

    size = storage.head_size(storage_key)
    if size is None:
        raise AssistInvalidInputError("Video file is missing from storage.")
    if size > settings.max_video_size:
        raise AssistInvalidInputError("Video exceeds maximum allowed size.")

    filename = _neutral_media_filename(mime, "video")
    with tempfile.TemporaryDirectory() as tmp:
        video_path = Path(tmp) / filename
        try:
            storage.get_to_path(storage_key, video_path)
        except (FileNotFoundError, OSError, ValueError, ClientError) as exc:
            raise AssistInvalidInputError("Video file is missing from storage.") from exc
        with video_path.open("rb") as fh:
            try:
                res = assist_client.detect_shots(fh, filename=filename, content_type=mime)
            except assist_client.AssistProviderBadRequestError as exc:
                raise AssistInvalidInputError(str(exc)) from exc

    return AssistShotsRead(
        duration_s=res.duration_s,
        shots=[
            AssistShotRead(
                index=shot.index,
                start_s=shot.start_s,
                end_s=shot.end_s,
                duration_s=shot.duration_s,
                thumbnail_url=shot.thumbnail_url,
            )
            for shot in res.shots
        ],
    )


def _parse_place_result(
    run: AssistRun, raw_zip: bytes
) -> tuple[
    AssistResultSummary,
    str | None,
    str | None,
    str | None,
    list[str],
    Mapping[str, Any] | None,
]:
    """Validate and store a ``place`` .osa.zip result, returning summary, title, keys, cleanup, trace."""
    parsed = osa_service.read_osa_zip_bytes(raw_zip)
    events = parsed.document.get("events") or []
    if not events or not isinstance(events[0], Mapping):
        raise InvalidOsaDocumentError("Place result archive contains no event.")

    event = events[0]
    event_trace = _extract_event_trace_extension(event)
    event_title = (
        _clean_provider_output_text(event.get("title"), max_len=255)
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
                _clean_optional_text(loc_raw.get("confidence"), max_len=32)
                if isinstance(loc_raw.get("confidence"), str)
                else None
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
        _clean_provider_output_text(raw_proof_text, max_len=_PROOF_TEXT_MAX_LEN, multiline=True)
        if isinstance(raw_proof_text, str)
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
        label = (
            _clean_provider_output_text(raw_label, max_len=160)
            if isinstance(raw_label, str)
            else None
        )
        raw_conf = pt.get("confidence")
        confidence = (
            _clean_optional_text(raw_conf, max_len=32) if isinstance(raw_conf, str) else None
        )
        if role == "camera" and camera is None:
            camera = AssistPointRead(lat=lat, lng=lng, label=label, confidence=confidence)
        elif role == "landmark":
            landmarks.append(AssistPointRead(lat=lat, lng=lng, label=label, confidence=confidence))
        elif role == "candidate":
            candidates.append(AssistCandidateRead(lat=lat, lng=lng, label=label))

    storage = get_storage()
    stored_keys: list[str] = []
    osa_key = f"assist/{run.id}/result.osa.zip"
    cleaned_zip = _strip_trace_from_result_zip(raw_zip)
    store(storage, cleaned_zip, osa_key, "application/zip")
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
            break

        if run.thumbnail_key is None:
            for src in parsed.document.get("sources") or ():
                if not isinstance(src, Mapping):
                    continue
                src_media = src.get("media")
                if not isinstance(src_media, Mapping):
                    continue
                src_sha = src_media.get("sha256")
                src_mime = src_media.get("mime")
                if (
                    isinstance(src_sha, str)
                    and src_sha in parsed.files
                    and isinstance(src_mime, str)
                    and src_mime in ALLOWED_IMAGE_TYPES
                ):
                    thumb_bytes = _make_thumb_jpeg(parsed.files[src_sha], src_mime)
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
    return summary, event_title, osa_key, proof_image_key, stored_keys, event_trace


def _parse_candidates(raw: Any) -> list[AssistCandidateRead]:
    candidates: list[AssistCandidateRead] = []
    if not isinstance(raw, list):
        return candidates
    seen = set()
    for cand in raw:
        if not isinstance(cand, Mapping):
            continue
        lat = _finite_float(cand.get("lat"))
        lng = _finite_float(cand.get("lng"))
        if (
            lat is None
            or lng is None
            or not (LAT_MIN <= lat <= LAT_MAX and LNG_MIN <= lng <= LNG_MAX)
        ):
            continue
        if (lat, lng) in seen:
            continue
        raw_label = cand.get("label")
        label = (
            _clean_provider_output_text(raw_label, max_len=160)
            if isinstance(raw_label, str)
            else None
        )
        reason = cand.get("rejection_reason")
        candidates.append(
            AssistCandidateRead(
                lat=lat,
                lng=lng,
                label=label,
                rejection_reason=_clean_provider_output_text(reason, max_len=400)
                if isinstance(reason, str)
                else None,
            )
        )
        seen.add((lat, lng))
    return candidates


def _parse_json_result(body: Mapping[str, Any]) -> AssistResultSummary:
    raw_text = body.get("text")
    text = (
        _clean_provider_output_text(raw_text, max_len=_SUMMARY_TEXT_MAX_LEN, multiline=True)
        if isinstance(raw_text, str)
        else None
    )
    area: AssistAreaRead | None = None
    area_raw = body.get("area")
    if isinstance(area_raw, Mapping):
        lat = _finite_float(area_raw.get("lat"))
        lng = _finite_float(area_raw.get("lng"))
        radius_m = _finite_float(area_raw.get("radius_m"))
        if (
            lat is not None
            and LAT_MIN <= lat <= LAT_MAX
            and lng is not None
            and LNG_MIN <= lng <= LNG_MAX
            and radius_m is not None
            and radius_m > 0
        ):
            area = AssistAreaRead(lat=lat, lng=lng, radius_m=radius_m)

    next_check = body.get("next_check")
    return AssistResultSummary(
        text=text,
        next_check=_clean_provider_output_text(next_check, max_len=400)
        if isinstance(next_check, str)
        else None,
        area=area,
        candidates=_parse_candidates(body.get("candidates")),
    )


def _strip_trace_extensions_for_draft(document: dict[str, Any], run: AssistRun) -> dict[str, Any]:
    """Clean internal trace extensions and fill missing title or posted_at before draft import."""
    doc = dict(document)
    events = [dict(ev) if isinstance(ev, Mapping) else ev for ev in (doc.get("events") or [])]
    if events and isinstance(events[0], dict):
        ev0 = events[0]
        for key in [k for k in ev0 if isinstance(k, str) and k.endswith(":trace")]:
            ev0.pop(key, None)
        if run.title and (not isinstance(ev0.get("title"), str) or not ev0["title"].strip()):
            ev0["title"] = run.title
        if run.source_posted_at is not None and not ev0.get("time"):
            ev0["time"] = [
                {
                    "role": "posted",
                    "value": format_instant(
                        _normalize_utc(run.source_posted_at) or run.source_posted_at
                    ),
                }
            ]
    doc["events"] = events

    if run.source_posted_at is not None:
        sources = [dict(s) if isinstance(s, Mapping) else s for s in (doc.get("sources") or [])]
        if sources and isinstance(sources[0], dict):
            links = [
                dict(lk) if isinstance(lk, Mapping) else lk
                for lk in (sources[0].get("links") or [])
            ]
            if links and isinstance(links[0], dict) and not links[0].get("posted_at"):
                links[0]["posted_at"] = format_instant(
                    _normalize_utc(run.source_posted_at) or run.source_posted_at
                )
                sources[0]["links"] = links
        doc["sources"] = sources
    return doc


def _ensure_draft_for_run(db: Session, run_id: uuid.UUID) -> uuid.UUID:
    """Idempotently create a private draft event from a succeeded ``place`` run's OSA archive."""
    locked = lock_row(db, AssistRun, AssistRun.id == run_id).first()
    if locked is None:
        raise AssistRunNotFoundError("Assist run not found.")
    if locked.status != "succeeded" or locked.outcome != "place" or not locked.result_osa_key:
        raise AssistResultUnavailableError(
            "A succeeded place result archive is required to create a draft event."
        )

    if locked.published_event_id is not None:
        existing = (
            db.query(Event.id)
            .filter(Event.id == locked.published_event_id, Event.deleted_at.is_(None))
            .first()
        )
        if existing is not None:
            return locked.published_event_id

    owner = db.get(User, locked.user_id)
    if owner is None:
        raise AssistRunNotFoundError("Run owner not found.")

    try:
        raw_zip = read_stored_bytes(locked.result_osa_key)
    except (FileNotFoundError, OSError, ValueError, ClientError) as exc:
        raise AssistResultUnavailableError("OSA archive file is not available.") from exc

    parsed = osa_service.read_osa_zip_bytes(raw_zip)
    cleaned_doc = _strip_trace_extensions_for_draft(parsed.document, locked)
    cleaned_parsed = ParsedOsaInput(document=cleaned_doc, files=parsed.files)

    result = osa_service.import_osa_payload(
        db,
        parsed=cleaned_parsed,
        current_user=owner,
        force_draft=True,
        reuse_source_id=locked.source_id,
        origin=ORIGIN_ASSIST,
    )
    event_ids = result.draft_event_ids or result.created_event_ids
    if not event_ids:
        # Handle re-import where the same event UUID already existed for this owner.
        events = cleaned_doc.get("events") or []
        if events and isinstance(events[0], Mapping) and isinstance(events[0].get("id"), str):
            osa_uuid = uuid.UUID(events[0]["id"])
            existing_by_osa = (
                db.query(Event.id)
                .filter(
                    Event.owner_id == owner.id,
                    Event.osa_id == osa_uuid,
                    Event.deleted_at.is_(None),
                )
                .first()
            )
            if existing_by_osa is not None:
                event_ids = [existing_by_osa[0]]
    if not event_ids:
        raise AssistResultUnavailableError(
            "Could not create a draft event from the result archive."
        )

    event_id = event_ids[0]
    locked_again = lock_row(db, AssistRun, AssistRun.id == run_id).first()
    if locked_again is not None:
        locked_again.published_event_id = event_id
        db.commit()
    return event_id


def _sync_active_run(db: Session, run: AssistRun) -> bool:
    """Poll provider state for one active run. Returns True iff the run became terminal."""
    if run.status not in _ACTIVE_STATUSES or not run.provider_job_id or not is_configured():
        return False
    try:
        provider_status = assist_client.get_job(run.provider_job_id)
    except assist_client.AssistProviderJobNotFoundError:
        run.status = "failed"
        run.error_message = "Geolocation assist job expired or was not found on the provider."
        run.finished_at = datetime.now(UTC)
        db.commit()
        return True
    except AssistProviderError as exc:
        logger.warning(
            "Unable to sync assist run %s from provider: %s",
            run.id,
            scrub_log(str(exc)),
        )
        return False

    run.stage = _clean_optional_text(provider_status.stage, max_len=24)
    cleaned_stage_detail = _clean_provider_output_text(provider_status.stage_detail, max_len=240)
    run.stage_detail = (
        None
        if cleaned_stage_detail and _INTERNAL_TELEMETRY_RE.fullmatch(cleaned_stage_detail)
        else cleaned_stage_detail
    )
    run.progress = provider_status.progress
    if provider_status.started_at is not None:
        run.started_at = provider_status.started_at
    if provider_status.duration_s is not None:
        run.duration_s = provider_status.duration_s

    _apply_trace_data(
        run,
        raw_steps=provider_status.steps,
        raw_metrics=provider_status.metrics,
        raw_cost_usd=provider_status.cost_usd,
        trace=provider_status.trace,
    )

    if provider_status.status == "queued":
        run.status = "queued"
        db.commit()
        return False

    if provider_status.status == "running":
        run.status = "running"
        db.commit()
        return False

    if provider_status.status == "failed":
        run.status = "failed"
        run.error_message = _clean_optional_text(provider_status.error, max_len=1000)
        run.finished_at = provider_status.finished_at or datetime.now(UTC)
        db.commit()
        return True

    if provider_status.status == "cancelled":
        run.status = "cancelled"
        run.error_message = _clean_optional_text(provider_status.error, max_len=1000)
        run.finished_at = provider_status.finished_at or datetime.now(UTC)
        db.commit()
        return True

    if provider_status.status != "succeeded":
        db.commit()
        return False

    try:
        result = assist_client.get_job_result(run.provider_job_id)
    except assist_client.AssistProviderJobNotFoundError:
        run.status = "failed"
        run.error_message = "Geolocation assist result expired before it could be fetched."
        run.finished_at = provider_status.finished_at or datetime.now(UTC)
        db.commit()
        return True
    except AssistProviderError as exc:
        logger.warning(
            "Unable to fetch assist result for run %s: %s",
            run.id,
            scrub_log(str(exc)),
        )
        return False

    stored_keys: list[str] = []
    fallback_trace: Mapping[str, Any] | None = None
    try:
        if result.outcome == "place" and result.raw_bytes is not None:
            summary, event_title, osa_key, proof_key, keys, event_trace = _parse_place_result(
                run, result.raw_bytes
            )
            fallback_trace = event_trace
            stored_keys = keys
            trace = provider_status.trace or event_trace or {}
            summary.candidates.extend(
                c for c in _parse_candidates(trace.get("candidates")) if c.rejection_reason
            )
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
            if isinstance(result.json_body.get("trace"), Mapping):
                fallback_trace = result.json_body["trace"]
            if result.outcome != "area" or run.mode == "prove":
                summary.area = None
            run.outcome = "area" if summary.area else "none"
            run.result_summary = summary.model_dump(mode="json")
        else:
            run.status = "failed"
            run.error_message = "Provider returned an invalid result payload."
            run.finished_at = provider_status.finished_at or datetime.now(UTC)
            db.commit()
            return True
    except (InvalidOsaDocumentError, InvalidOsaArchiveError, OsaArchiveTooLargeError) as exc:
        sweep_keys(stored_keys, context=f"assist run {run.id} invalid place result")
        run.status = "failed"
        run.error_message = f"Provider returned an invalid OSA archive: {exc}"
        run.finished_at = provider_status.finished_at or datetime.now(UTC)
        db.commit()
        return True

    if fallback_trace is None and run.steps is None and run.provider_job_id:
        fallback_trace = assist_client.get_job_trace(run.provider_job_id)
    if fallback_trace is not None:
        _apply_trace_data(
            run,
            raw_steps=provider_status.steps,
            raw_metrics=provider_status.metrics,
            raw_cost_usd=provider_status.cost_usd,
            trace=provider_status.trace or fallback_trace,
        )

    run.status = "succeeded"
    run.finished_at = provider_status.finished_at or datetime.now(UTC)
    try:
        db.commit()
    except Exception:
        db.rollback()
        sweep_keys(stored_keys, context=f"assist run {run.id} result commit rollback")
        raise

    # Automatically create the private draft event once a place result lands.
    if run.outcome == "place" and run.published_event_id is None:
        try:
            draft_id = _ensure_draft_for_run(db, run.id)
            db.refresh(run)
            run.published_event_id = draft_id
        except Exception as exc:
            db.rollback()
            logger.warning(
                "Auto-draft creation failed for assist run %s: %s",
                run.id,
                scrub_log(str(exc)),
            )
    return True


def reap_stale_runs(db: Session, *, max_age: timedelta = _STALE_RUN_TIMEOUT) -> int:
    """Fail active assist runs stuck past ``max_age`` so users are never locked out."""
    cutoff = datetime.now(UTC) - max_age
    stale_ids = (
        db.query(AssistRun.id)
        .filter(
            AssistRun.status.in_(_ACTIVE_STATUSES),
            func.coalesce(AssistRun.started_at, AssistRun.created_at) <= cutoff,
        )
        .all()
    )
    reaped = 0
    now = datetime.now(UTC)
    for (run_id,) in stale_ids:
        locked = (
            db.query(AssistRun)
            .filter(AssistRun.id == run_id, AssistRun.status.in_(_ACTIVE_STATUSES))
            .with_for_update(skip_locked=True)
            .first()
        )
        if locked is None:
            continue
        locked.status = "failed"
        locked.error_message = "Run timed out before completing."
        locked.finished_at = now
        db.commit()
        reaped += 1
    return reaped


def sync_active_runs(db: Session, *, limit: int = 20) -> int:
    """Sync active assist runs from the worker; returns only terminal transition count."""
    if not is_configured():
        return 0
    transitions = reap_stale_runs(db)
    rows = (
        db.query(AssistRun.id)
        .filter(
            AssistRun.status.in_(_ACTIVE_STATUSES),
            AssistRun.provider_job_id.isnot(None),
        )
        .order_by(AssistRun.created_at.asc())
        .limit(limit)
        .all()
    )
    for (run_id,) in rows:
        locked = (
            db.query(AssistRun)
            .filter(AssistRun.id == run_id, AssistRun.status.in_(_ACTIVE_STATUSES))
            .with_for_update(skip_locked=True)
            .first()
        )
        if locked is None:
            continue
        if _sync_active_run(db, locked):
            transitions += 1
    return transitions


def create_draft_from_run(db: Session, *, user: User, run_id: uuid.UUID) -> AssistDraftCreateRead:
    """Create or return the private draft event for a succeeded ``place`` assist run."""
    run = db.query(AssistRun).filter(AssistRun.id == run_id, *visible_runs(user)).first()
    if run is None:
        raise AssistRunNotFoundError("Assist run not found.")
    if run.user_id != user.id:
        raise NotAuthorizedError("Only the run author can create a draft from this run.")
    event_id = _ensure_draft_for_run(db, run_id)
    return AssistDraftCreateRead(event_id=event_id)


def get_run(db: Session, *, run_id: uuid.UUID, viewer: User | None) -> AssistRunRead:
    if not viewer_can_read_runs(viewer):
        raise AssistRunNotFoundError("Assist run not found.")
    run = (
        db.query(AssistRun)
        .options(joinedload(AssistRun.user))
        .filter(AssistRun.id == run_id, *visible_runs(viewer))
        .first()
    )
    if run is None:
        raise AssistRunNotFoundError("Assist run not found.")
    if run.status in _ACTIVE_STATUSES and run.provider_job_id and is_configured():
        locked = (
            db.query(AssistRun)
            .filter(AssistRun.id == run_id, AssistRun.status.in_(_ACTIVE_STATUSES))
            .with_for_update(skip_locked=True)
            .first()
        )
        if locked is not None:
            _sync_active_run(db, locked)
            db.refresh(run)
    return _to_run_read(db, run, viewer=viewer)


def list_runs(
    db: Session,
    *,
    viewer: User | None = None,
    username: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[AssistRunListItem]:
    if not viewer_can_read_runs(viewer):
        return []
    query = db.query(AssistRun).options(joinedload(AssistRun.user)).filter(*visible_runs(viewer))
    if username:
        query = query.filter(AssistRun.user.has(owner_username_matches(username)))
    rows = (
        query.order_by(AssistRun.created_at.desc(), AssistRun.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return build_run_list(db, rows, viewer=viewer)


def build_run_list(
    db: Session, rows: list[AssistRun], *, viewer: User | None
) -> list[AssistRunListItem]:
    media_map = _resolve_runs_source_media_map(db, rows, viewer=viewer)
    return [_to_list_item(row, source_media=media_map.get(row.id)) for row in rows]


def _cancel_running_steps(run: AssistRun, *, finished_at: datetime) -> None:
    # A local cancel stops provider syncs, so the stored snapshot would keep its running step.
    if not run.steps:
        return
    steps: list[dict[str, Any]] = []
    for step in run.steps:
        if step.get("status") == "running":
            step = {**step, "status": "cancelled", "finished_at": format_instant(finished_at)}
            started_at = step.get("started_at")
            if step.get("duration_s") is None and isinstance(started_at, str):
                elapsed = (finished_at - datetime.fromisoformat(started_at)).total_seconds()
                step["duration_s"] = round(max(0.0, elapsed), 3)
        steps.append(step)
    run.steps = steps


def cancel_run(db: Session, *, user: User, run_id: uuid.UUID) -> AssistRunRead:
    run = (
        db.query(AssistRun)
        .options(joinedload(AssistRun.user))
        .filter(AssistRun.id == run_id)
        .first()
    )
    if run is None:
        raise AssistRunNotFoundError("Assist run not found.")
    if run.user_id != user.id:
        raise NotAuthorizedError("Only the run author can cancel this run.")
    if run.status == "cancelled":
        return _to_run_read(db, run, viewer=user)
    if run.status not in _ACTIVE_STATUSES:
        raise AssistInvalidInputError("Only queued or running runs can be cancelled.")

    if run.provider_job_id and is_configured():
        try:
            cancel_resp = assist_client.cancel_job(run.provider_job_id)
            if cancel_resp.cost_usd is not None and cancel_resp.cost_usd >= 0:
                run.cost_usd = round(cancel_resp.cost_usd, 6)
            elif run.cost_usd is None:
                try:
                    final_status = assist_client.get_job(run.provider_job_id)
                    if final_status.cost_usd is not None and final_status.cost_usd >= 0:
                        run.cost_usd = round(final_status.cost_usd, 6)
                except AssistProviderError:
                    pass
        except assist_client.AssistProviderJobNotFoundError:
            pass
        except AssistProviderError as exc:
            logger.warning(
                "Provider cancel failed for assist run %s; marking cancelled locally: %s",
                run.id,
                scrub_log(str(exc)),
            )

    run.status = "cancelled"
    run.finished_at = datetime.now(UTC)
    _cancel_running_steps(run, finished_at=run.finished_at)
    db.commit()
    return _to_run_read(db, run, viewer=user)


def get_run_osa_bytes(
    db: Session, *, run_id: uuid.UUID, viewer: User | None = None
) -> tuple[bytes, str]:
    if not viewer_can_read_runs(viewer):
        raise AssistRunNotFoundError("Assist run not found.")
    run = db.query(AssistRun).filter(AssistRun.id == run_id, *visible_runs(viewer)).first()
    if run is None:
        raise AssistRunNotFoundError("Assist run not found.")
    if run.outcome != "place" or not run.result_osa_key:
        raise AssistResultUnavailableError("No OSA archive is available for this run.")
    try:
        data = read_stored_bytes(run.result_osa_key)
    except (FileNotFoundError, OSError, ValueError, ClientError) as exc:
        raise AssistResultUnavailableError("OSA archive file is not available.") from exc
    return data, f"assist-{run.id}.osa.zip"


def admin_assist_stats(db: Session) -> AdminAssistStatsRead:
    """Aggregate live, UTC-day, and UTC-month geolocation assist counts and spend for admins."""
    now = datetime.now(UTC)
    day_start, _resets_at = _utc_day_window(now)
    month_start = _utc_month_start(now)

    active_runs = (
        db.query(func.count(AssistRun.id)).filter(AssistRun.status.in_(_ACTIVE_STATUSES)).scalar()
        or 0
    )

    today_rows = (
        db.query(
            AssistRun.mode,
            func.count(AssistRun.id),
            func.coalesce(func.sum(AssistRun.cost_usd), 0.0),
        )
        .filter(AssistRun.created_at >= day_start)
        .group_by(AssistRun.mode)
        .all()
    )
    today_geolocate = 0
    today_prove = 0
    today_spend = 0.0
    for mode, count, spend in today_rows:
        if mode == "geolocate":
            today_geolocate = int(count)
        elif mode == "prove":
            today_prove = int(count)
        today_spend += float(spend or 0.0)

    month_rows = (
        db.query(
            AssistRun.mode,
            AssistRun.status,
            AssistRun.outcome,
            func.count(AssistRun.id),
            func.coalesce(func.sum(AssistRun.cost_usd), 0.0),
            func.count(AssistRun.cost_usd),
        )
        .filter(AssistRun.created_at >= month_start)
        .group_by(AssistRun.mode, AssistRun.status, AssistRun.outcome)
        .all()
    )
    month_total = 0
    month_geolocate = 0
    month_prove = 0
    month_place = 0
    month_area = 0
    month_none = 0
    month_failed = 0
    month_cancelled = 0
    month_spend = 0.0
    month_costed = 0
    for mode, status_val, outcome, count, spend, costed in month_rows:
        n = int(count)
        month_total += n
        if mode == "geolocate":
            month_geolocate += n
        elif mode == "prove":
            month_prove += n
        if status_val == "succeeded":
            if outcome == "place":
                month_place += n
            elif mode == "geolocate" and outcome == "area":
                month_area += n
            else:
                month_none += n
        elif status_val == "failed":
            month_failed += n
        elif status_val == "cancelled":
            month_cancelled += n
        month_spend += float(spend or 0.0)
        month_costed += int(costed or 0)

    recent_rows = (
        db.query(AssistRun)
        .options(joinedload(AssistRun.user))
        .order_by(AssistRun.created_at.desc(), AssistRun.id.desc())
        .limit(20)
        .all()
    )
    recent = [
        AdminAssistRunSummaryRead(
            id=row.id,
            mode=row.mode,
            status=row.status,
            outcome=_run_outcome(row),
            title=row.title,
            author_username=row.user.username if row.user is not None else "unknown",
            cost_usd=round(float(row.cost_usd), 4) if row.cost_usd is not None else None,
            duration_s=row.duration_s,
            published_event_id=row.published_event_id,
            created_at=row.created_at,
        )
        for row in recent_rows
    ]

    budget = float(settings.geolocation_assist_monthly_budget_usd)
    return AdminAssistStatsRead(
        enabled=is_configured(),
        allowed_usernames=sorted(settings.geolocation_assist_allowlist),
        daily_geolocate_limit=settings.geolocation_assist_daily_geolocate_limit,
        daily_prove_limit=settings.geolocation_assist_daily_prove_limit,
        monthly_budget_usd=budget,
        budget_exhausted=budget > 0 and month_spend >= budget,
        active_runs=int(active_runs),
        today_geolocate_runs=today_geolocate,
        today_prove_runs=today_prove,
        today_spend_usd=round(today_spend, 4),
        month_total_runs=month_total,
        month_geolocate_runs=month_geolocate,
        month_prove_runs=month_prove,
        month_place_runs=month_place,
        month_area_runs=month_area,
        month_none_runs=month_none,
        month_failed_runs=month_failed,
        month_cancelled_runs=month_cancelled,
        month_spend_usd=round(month_spend, 4),
        month_avg_cost_usd=round(month_spend / month_costed, 4) if month_costed > 0 else None,
        recent_runs=recent,
    )
