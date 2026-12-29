"""Geolocation assist orchestration: quotas, OSA packaging, provider sync, and storage."""

from __future__ import annotations

import calendar
import hashlib
import io
import json
import logging
import math
import re
import tempfile
import uuid
import zipfile
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import osa
from botocore.exceptions import ClientError
from sqlalchemy import case, func, or_, text
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.core.constants import ALLOWED_IMAGE_TYPES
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
    AssistRun,
    AssistSourceKind,
    AssistSourceMediaKind,
    AssistStatus,
)
from app.models.event import (
    LAT_MAX,
    LAT_MIN,
    LNG_MAX,
    LNG_MIN,
    ORIGIN_ASSIST,
    STATUS_GEOLOCATED,
    Event,
)
from app.models.source import Source
from app.models.upload import Upload
from app.models.user import User
from app.schemas.admin import (
    AdminAssistAnalystStatRead,
    AdminAssistDayBucketRead,
    AdminAssistErrorStatRead,
    AdminAssistRunSummaryRead,
    AdminAssistStatsRead,
    AdminNamedCountRead,
)
from app.schemas.assist import (
    ASSIST_CONTEXT_MAX_LENGTH,
    ASSIST_MAX_MEDIA,
    AssistAreaRead,
    AssistCandidateRead,
    AssistCircleArea,
    AssistClipRange,
    AssistConfigRead,
    AssistDraftCreateRead,
    AssistIdentifiedShot,
    AssistLocationRead,
    AssistMetricsRead,
    AssistPointRead,
    AssistPolygonArea,
    AssistQuotaRead,
    AssistRelatedRunRead,
    AssistResultSummary,
    AssistRunCreate,
    AssistRunListItem,
    AssistRunRead,
    AssistSearchArea,
    AssistShotRead,
    AssistShotsRead,
    AssistShotsRequest,
    AssistStepRead,
    AssistTarget,
)
from app.schemas.osa import OSA_MIME_PATTERN, OSA_SHA256_PATTERN
from app.services import assist_client
from app.services import cases as cases_service
from app.services import osa as osa_service
from app.services.assist_reads import (
    build_run_list,
    is_configured,
    run_outcome,
    stored_source_media,
    user_can_use_assist,
    user_daily_runs_filter,
    utc_day_window,
    viewer_can_read_runs,
    visible_runs,
)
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
)
from app.services.osa.export import (
    OSA_DOCUMENT_SCHEMA,
    PRODUCER_TOOL,
    PRODUCER_VERSION,
    format_instant,
)
from app.services.osa.package import (
    MediaStreamError,
    OsaArchiveTooLargeError,
    ParsedOsaInput,
    iter_osa_zip,
)
from app.services.pagination import keyset_before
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
from app.services.tweet_ingest import assist_post_url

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
        "clips",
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
    source_index: int
    source_url: str | None = None
    storage_key: str | None = None
    data: bytes | None = None


@dataclass(frozen=True)
class _PreparedAssistInput:
    build_osa_zip: Callable[[], bytes]
    source_kind: AssistSourceKind
    source_url: str | None
    source_posted_at: datetime | None
    source_id: uuid.UUID | None
    title: str | None
    thumbnail_bytes: bytes | None
    is_video: bool = False
    source_media: tuple[_PreparedMedia, ...] = ()
    media_sha256s: tuple[str, ...] = ()


@dataclass(frozen=True)
class AssistRunCreation:
    run: AssistRunRead
    reused: bool = False
    reused_own_run: bool = False
    related_run: AssistRelatedRunRead | None = None
    related_own_run: bool = False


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
    day_start, resets_at = utc_day_window(now)
    # Failed runs remain counted against daily limits (no quota refund on failure).
    rows = (
        db.query(AssistRun.mode, func.count(AssistRun.id))
        .filter(AssistRun.user_id == user.id, user_daily_runs_filter(user, day_start))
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
    if not user_can_use_assist(user):
        return AssistConfigRead(enabled=False, modes=[], quota=None)
    quota = _user_quota(db, user, datetime.now(UTC)) if user is not None else None
    return AssistConfigRead(enabled=True, modes=list(_ENABLED_MODES), quota=quota)


def _enforce_quotas(db: Session, *, user: User, mode: AssistMode, now: datetime) -> None:
    day_start, _resets_at = utc_day_window(now)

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
                user_daily_runs_filter(user, day_start),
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


def check_access(user: User) -> None:
    """Validate assist configuration and account access."""
    if not is_configured():
        raise AssistNotConfiguredError("Geolocation assist is not configured on this instance.")
    if not user_can_use_assist(user):
        raise AssistAccessDeniedError("Geolocation assist is restricted on this instance.")


_SOURCE_POST_PREFIX_RE = re.compile(r"^source post(?:\s+\(@[a-z0-9_]+\))?:\s*")


def _normalize_context_for_dedup(cleaned_context: str | None) -> str | None:
    if cleaned_context is None:
        return None
    normalized = " ".join(cleaned_context.split()).strip().lower()
    normalized = _SOURCE_POST_PREFIX_RE.sub("", normalized).strip()
    return normalized or None


def _normalize_search_area_for_dedup(
    area: AssistSearchArea | Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    if area is None:
        return None
    if isinstance(area, Mapping):
        kind = area.get("kind")
        if kind == "circle":
            lat = _finite_float(area.get("lat"))
            lng = _finite_float(area.get("lng"))
            radius_m = _finite_float(area.get("radius_m"))
            if lat is None or lng is None or radius_m is None:
                return None
            return {
                "kind": "circle",
                "lat": round(lat, 5),
                "lng": round(lng, 5),
                "radius_m": round(radius_m, 1),
            }
        if kind == "polygon" and isinstance(area.get("coordinates"), list):
            return {
                "kind": "polygon",
                "coordinates": [
                    [[round(float(pos[0]), 5), round(float(pos[1]), 5)] for pos in ring]
                    for ring in area["coordinates"]
                    if isinstance(ring, list)
                ],
            }
        return None
    if area.kind == "circle":
        return {
            "kind": "circle",
            "lat": round(area.lat, 5),
            "lng": round(area.lng, 5),
            "radius_m": round(area.radius_m, 1),
        }
    return {
        "kind": "polygon",
        "coordinates": [
            [[round(pos[0], 5), round(pos[1], 5)] for pos in ring] for ring in area.coordinates
        ],
    }


def _normalize_target_for_dedup(target: AssistTarget | None) -> dict[str, float] | None:
    if target is None:
        return None
    return {"lat": round(target.lat, 5), "lng": round(target.lng, 5)}


def _normalize_clip_ranges_for_dedup(
    ranges: Sequence[AssistClipRange | Mapping[str, Any]] | None,
) -> list[list[float]] | None:
    if not ranges:
        return None
    normalized: list[list[float]] = []
    for item in ranges:
        if isinstance(item, Mapping):
            start_s = _finite_float(item.get("start_s"))
            end_s = _finite_float(item.get("end_s"))
            if start_s is not None and end_s is not None:
                normalized.append([round(start_s, 1), round(end_s, 1)])
        else:
            normalized.append([round(item.start_s, 1), round(item.end_s, 1)])
    return normalized or None


def _describe_run_differences(
    *,
    mode: AssistMode,
    media_key: str | None,
    cleaned_context: str | None,
    search_area: AssistSearchArea | None,
    target: AssistTarget | None,
    clip_ranges: list[AssistClipRange] | None,
    related: AssistRun,
) -> list[str]:
    diffs: list[str] = []
    if mode != related.mode:
        diffs.append("mode")
    if media_key != related.media_key:
        diffs.append("media")
    if _normalize_clip_ranges_for_dedup(clip_ranges) != _normalize_clip_ranges_for_dedup(
        related.clip_ranges
    ):
        diffs.append("clips")
    if mode == related.mode:
        if _normalize_search_area_for_dedup(search_area) != _normalize_search_area_for_dedup(
            related.search_area
        ):
            diffs.append("search area")
        related_target = (
            {"lat": round(related.target_lat, 5), "lng": round(related.target_lng, 5)}
            if related.target_lat is not None and related.target_lng is not None
            else None
        )
        if _normalize_target_for_dedup(target) != related_target:
            diffs.append("target")
    if _normalize_context_for_dedup(cleaned_context) != _normalize_context_for_dedup(
        related.context
    ):
        diffs.append("context")
    return diffs


def _compute_media_key(media_sha256s: tuple[str, ...]) -> str | None:
    unique = sorted(set(media_sha256s))
    if not unique:
        return None
    if len(unique) == 1:
        return unique[0]
    return hashlib.sha256(",".join(unique).encode("utf-8")).hexdigest()


def _compute_dedup_key(
    *,
    mode: AssistMode,
    media_sha256s: tuple[str, ...],
    cleaned_context: str | None,
    search_area: AssistSearchArea | None,
    target: AssistTarget | None,
    clip_ranges: list[AssistClipRange] | None,
) -> str | None:
    if not media_sha256s:
        return None
    canonical = {
        "mode": mode,
        "media": sorted(set(media_sha256s)),
        "context": _normalize_context_for_dedup(cleaned_context),
        "search_area": _normalize_search_area_for_dedup(search_area),
        "target": _normalize_target_for_dedup(target),
        "clip_ranges": _normalize_clip_ranges_for_dedup(clip_ranges),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _lock_dedup_key(db: Session, dedup_key: str) -> None:
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        lock_id = int.from_bytes(bytes.fromhex(dedup_key[:16]), "big", signed=True)
        db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": lock_id})


def _reusable_run_criteria(now: datetime) -> tuple[Any, ...]:
    active_cutoff = now - _STALE_RUN_TIMEOUT
    return (
        AssistRun.hidden_at.is_(None),
        AssistRun.user.has(User.deleted_at.is_(None)),
        or_(
            (AssistRun.status == "succeeded") & (AssistRun.outcome == "place"),
            AssistRun.status.in_(_ACTIVE_STATUSES)
            & (func.coalesce(AssistRun.started_at, AssistRun.created_at) > active_cutoff),
        ),
    )


def _find_reusable_run(db: Session, *, dedup_key: str, now: datetime) -> AssistRun | None:
    """Return an active or verified-place public run matching ``dedup_key``, if any."""
    return (
        db.query(AssistRun)
        .options(joinedload(AssistRun.user))
        .filter(AssistRun.dedup_key == dedup_key, *_reusable_run_criteria(now))
        .order_by(
            case((AssistRun.status == "succeeded", 0), else_=1),
            AssistRun.created_at.desc(),
            AssistRun.id.desc(),
        )
        .first()
    )


def _related_run_criteria(now: datetime) -> tuple[Any, ...]:
    active_cutoff = now - _STALE_RUN_TIMEOUT
    return (
        AssistRun.hidden_at.is_(None),
        AssistRun.user.has(User.deleted_at.is_(None)),
        or_(
            AssistRun.status == "succeeded",
            AssistRun.status.in_(_ACTIVE_STATUSES)
            & (func.coalesce(AssistRun.started_at, AssistRun.created_at) > active_cutoff),
        ),
    )


def _find_related_source_run(
    db: Session,
    *,
    media_key: str | None,
    source_url: str | None,
    now: datetime,
    exclude_run_id: uuid.UUID | None = None,
) -> AssistRun | None:
    """Return an active or finished public run on the same media or post URL, if any."""
    source_filters = []
    if media_key is not None:
        source_filters.append(AssistRun.media_key == media_key)
    if source_url is not None:
        source_filters.append(AssistRun.source_url == source_url)
    if not source_filters:
        return None
    query = (
        db.query(AssistRun)
        .options(joinedload(AssistRun.user))
        .filter(or_(*source_filters), *_related_run_criteria(now))
    )
    if exclude_run_id is not None:
        query = query.filter(AssistRun.id != exclude_run_id)
    return query.order_by(
        case(
            ((AssistRun.status == "succeeded") & (AssistRun.outcome == "place"), 0),
            (AssistRun.status.in_(_ACTIVE_STATUSES), 1),
            ((AssistRun.status == "succeeded") & (AssistRun.outcome == "area"), 2),
            (
                (AssistRun.status == "succeeded") & (AssistRun.outcome == "multiple_locations"),
                3,
            ),
            else_=4,
        ),
        AssistRun.created_at.desc(),
        AssistRun.id.desc(),
    ).first()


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


def _normalize_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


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


def _build_osa_from_stored_media(
    prev: AssistRun,
    stored_media: list[dict[str, Any]],
) -> tuple[bytes, bool, tuple[str, ...]] | None:
    """Rebuild an input OSA archive from persisted ``source_media`` when staging expired."""
    source_entries: list[dict[str, Any]] = []
    media_streams: dict[str, tuple[Callable[[], Iterator[bytes]], str]] = {}
    is_video = False
    for entry in stored_media:
        key = entry["key"]
        if get_storage().head_size(key) is None:
            continue
        kind = entry["kind"]
        mime = content_type_of_key(key)
        if not mime or not OSA_MIME_PATTERN.fullmatch(mime):
            mime = "image/jpeg" if kind == "image" else "video/mp4"
        try:
            raw_bytes = read_stored_bytes(key)
        except (FileNotFoundError, OSError, ValueError, ClientError):
            continue
        sha256 = hashlib.sha256(raw_bytes).hexdigest().lower()
        if sha256 in media_streams:
            continue
        if kind == "video":
            is_video = True
        media_entry: dict[str, Any] = {
            "sha256": sha256,
            "mime": mime,
            "filename": _neutral_media_filename(mime, kind),
        }
        link_url = entry.get("source_url") or prev.source_url
        links: list[dict[str, Any]] = []
        if isinstance(link_url, str) and link_url.strip():
            link_entry: dict[str, Any] = {"url": link_url.strip()}
            if prev.source_posted_at is not None:
                link_entry["posted_at"] = format_instant(
                    _normalize_utc(prev.source_posted_at) or prev.source_posted_at
                )
            links.append(link_entry)
        source_entry: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "media": media_entry,
        }
        if links:
            source_entry["links"] = links
        source_entries.append(source_entry)
        media_streams[sha256] = (_stream_storage_key(key), mime)
    if not source_entries:
        return None
    document: dict[str, Any] = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": PRODUCER_TOOL, "version": PRODUCER_VERSION},
        "created_at": format_instant(_normalize_utc(prev.created_at) or prev.created_at),
        "events": [],
        "sources": source_entries,
    }
    try:
        osa.validate(document)
    except osa.ValidationError:
        return None
    return (
        _build_zip_bytes(document, media_streams),
        is_video,
        tuple(sorted(media_streams.keys())),
    )


def _subset_osa_to_single_media(
    osa_zip_bytes: bytes,
    media_index: int,
) -> tuple[bytes, bool, tuple[str, ...]] | None:
    """Keep only the media-bearing source at ``media_index`` inside an input OSA archive."""
    try:
        parsed = osa_service.read_osa_zip_bytes(osa_zip_bytes)
    except (InvalidOsaDocumentError, InvalidOsaArchiveError, OsaArchiveTooLargeError):
        return None
    media_sources: list[dict[str, Any]] = [
        dict(src)
        for src in (parsed.document.get("sources") or ())
        if isinstance(src, Mapping) and isinstance(src.get("media"), Mapping)
    ]
    if not (0 <= media_index < len(media_sources)):
        return None
    selected = media_sources[media_index]
    media = selected["media"]
    raw_sha = media.get("sha256")
    raw_mime = media.get("mime")
    if not isinstance(raw_sha, str) or not isinstance(raw_mime, str):
        return None
    sha_low = raw_sha.strip().lower()
    data = parsed.files.get(raw_sha)
    if data is None:
        data = parsed.files.get(sha_low)
    if data is None:
        return None
    mime = raw_mime if OSA_MIME_PATTERN.fullmatch(raw_mime) else "image/jpeg"

    def _stream() -> Iterator[bytes]:
        yield data

    document: dict[str, Any] = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": PRODUCER_TOOL, "version": PRODUCER_VERSION},
        "created_at": str(parsed.document.get("created_at") or format_instant(datetime.now(UTC))),
        "events": [],
        "sources": [selected],
    }
    try:
        osa.validate(document)
    except osa.ValidationError:
        return None
    is_video = mime.lower().startswith("video/")
    return _build_zip_bytes(document, {sha_low: (_stream, mime)}), is_video, (sha_low,)


def _prepare_retry_input(
    db: Session,
    *,
    user: User,
    run_id: uuid.UUID,
    title: str | None,
    additional_upload_ids: Sequence[uuid.UUID] = (),
    retry_media_index: int | None = None,
    now: datetime | None = None,
) -> _PreparedAssistInput:
    prev = db.query(AssistRun).filter(AssistRun.id == run_id, *visible_runs(user)).first()
    if prev is None:
        raise AssistInvalidInputError("Previous assist run not found.")

    if prev.source_id is not None:
        source = db.get(Source, prev.source_id)
        if source is None or not cases_service.source_visible_to(
            db, source, user, allow_removed_for_owner=True
        ):
            raise AssistInvalidInputError("Source not found or not accessible.")

    stored_media = stored_source_media(prev)
    source_media = tuple(
        _PreparedMedia(
            kind=entry["kind"],
            mime=content_type_of_key(entry["key"]),
            storage_key=entry["key"],
            source_index=entry.get("source_index", index),
            source_url=entry.get("source_url"),
        )
        for index, entry in enumerate(stored_media)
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

    is_video = False
    media_sha256s: tuple[str, ...] = ()
    if osa_zip_bytes is None and stored_media:
        rebuilt = _build_osa_from_stored_media(prev, stored_media)
        if rebuilt is not None:
            osa_zip_bytes, is_video, media_sha256s = rebuilt
    elif osa_zip_bytes is not None:
        try:
            parsed_prev = osa_service.read_osa_zip_bytes(osa_zip_bytes)
            is_video = _osa_document_has_video(parsed_prev.document, parsed_prev.files)
            media_sha256s = _extract_osa_media_sha256s(parsed_prev.document)
            if not source_media:
                source_media = _extract_osa_source_media(parsed_prev.document, parsed_prev.files)
        except (InvalidOsaDocumentError, InvalidOsaArchiveError, OsaArchiveTooLargeError):
            is_video = False

    if osa_zip_bytes is None:
        raise AssistInvalidInputError(
            "Previous run media is no longer available; import the link again."
        )

    thumb_bytes: bytes | None = None
    if prev.thumbnail_key:
        try:
            thumb_bytes = read_stored_bytes(prev.thumbnail_key)
        except (FileNotFoundError, OSError, ValueError, ClientError):
            thumb_bytes = None

    if retry_media_index is not None:
        if not (0 <= retry_media_index < len(source_media)):
            raise AssistInvalidInputError("Selected media file was not found in the previous run.")
        subset = _subset_osa_to_single_media(osa_zip_bytes, retry_media_index)
        if subset is None and retry_media_index < len(stored_media):
            subset = _build_osa_from_stored_media(prev, [stored_media[retry_media_index]])
        if subset is None:
            raise AssistInvalidInputError(
                "Selected media file is no longer available; import the link again."
            )
        osa_zip_bytes, is_video, media_sha256s = subset
        selected = source_media[retry_media_index]
        source_media = (
            _PreparedMedia(
                kind=selected.kind,
                mime=selected.mime,
                storage_key=selected.storage_key,
                source_index=0,
                source_url=selected.source_url,
                data=selected.data,
            ),
        )
        if retry_media_index != 0:
            thumb_bytes = None

    cleaned_title = _clean_optional_text(title, max_len=255) or prev.title
    if not additional_upload_ids:
        return _PreparedAssistInput(
            build_osa_zip=lambda: osa_zip_bytes,
            source_kind=prev.source_kind,
            source_url=prev.source_url,
            source_posted_at=prev.source_posted_at,
            source_id=prev.source_id,
            title=cleaned_title,
            thumbnail_bytes=thumb_bytes,
            is_video=is_video,
            source_media=source_media,
            media_sha256s=media_sha256s,
        )

    try:
        parsed_prev = osa_service.read_osa_zip_bytes(osa_zip_bytes)
    except (InvalidOsaDocumentError, InvalidOsaArchiveError, OsaArchiveTooLargeError) as exc:
        raise AssistInvalidInputError("Previous run media archive is invalid.") from exc

    source_entries: list[dict[str, Any]] = [
        dict(s) for s in (parsed_prev.document.get("sources") or ()) if isinstance(s, Mapping)
    ]
    media_streams: dict[str, tuple[Callable[[], Iterator[bytes]], str]] = {}
    kinds: list[str] = []
    for src in source_entries:
        media = src.get("media")
        if not isinstance(media, Mapping):
            continue
        raw_sha = media.get("sha256")
        raw_mime = media.get("mime")
        if not isinstance(raw_sha, str) or not isinstance(raw_mime, str):
            continue
        sha_low = raw_sha.strip().lower()
        data = parsed_prev.files.get(raw_sha)
        if data is None:
            data = parsed_prev.files.get(sha_low)
        if data is None or sha_low in media_streams:
            continue
        mime = raw_mime if OSA_MIME_PATTERN.fullmatch(raw_mime) else "image/jpeg"

        def _bytes_stream(payload: bytes = data) -> Callable[[], Iterator[bytes]]:
            def _open() -> Iterator[bytes]:
                yield payload

            return _open

        media_streams[sha_low] = (_bytes_stream(), mime)
        kinds.append("video" if mime.lower().startswith("video/") else "image")

    merged_source_media: list[_PreparedMedia] = list(
        source_media or _extract_osa_source_media(parsed_prev.document, parsed_prev.files)
    )
    uploads = _staged_uploads(db, user=user, upload_ids=list(additional_upload_ids))
    engine_title = _clean_context_text(cleaned_title)
    for upload_id in dict.fromkeys(additional_upload_ids):
        upload, post_url = _staged_link_file(uploads, upload_id)
        upload_mime = upload.mime or content_type_of_key(upload.storage_key)
        if not upload_mime or not OSA_MIME_PATTERN.fullmatch(upload_mime):
            upload_mime = "image/jpeg" if upload.kind == "image" else "video/mp4"
        sha256 = (upload.sha256 or "").strip().lower()
        if not OSA_SHA256_PATTERN.fullmatch(sha256):
            raise AssistInvalidInputError("Staged upload has an invalid digest.")
        if sha256 in media_streams:
            continue
        if get_storage().head_size(upload.storage_key) is None:
            raise AssistInvalidInputError("Staged upload file is missing from storage.")

        media_entry: dict[str, Any] = {"sha256": sha256, "mime": upload_mime}
        if upload.original_sha256 and OSA_SHA256_PATTERN.fullmatch(upload.original_sha256.lower()):
            media_entry["original_sha256"] = upload.original_sha256.lower()
        media_entry["filename"] = _neutral_media_filename(upload_mime, upload.kind)

        link_entry: dict[str, Any] = {"url": post_url}
        if upload.source_posted_at is not None:
            link_entry["posted_at"] = format_instant(upload.source_posted_at)
        source_entry: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "media": media_entry,
            "links": [link_entry],
        }
        if engine_title is not None:
            source_entry["title"] = engine_title
        source_entries.append(source_entry)
        media_streams[sha256] = (_stream_storage_key(upload.storage_key), upload_mime)
        kinds.append(upload.kind)
        merged_source_media.append(
            _PreparedMedia(
                kind=upload.kind,
                mime=upload_mime,
                storage_key=upload.storage_key,
                source_index=len(source_entries) - 1,
                source_url=post_url if post_url != prev.source_url else None,
            )
        )

    _check_media_limits(kinds)

    document: dict[str, Any] = {
        "$schema": OSA_DOCUMENT_SCHEMA,
        "producer": {"tool": PRODUCER_TOOL, "version": PRODUCER_VERSION},
        "created_at": format_instant(now or datetime.now(UTC)),
        "events": [],
        "sources": source_entries,
    }
    try:
        osa.validate(document)
    except osa.ValidationError as exc:
        raise AssistInvalidInputError(str(exc)) from exc

    return _PreparedAssistInput(
        build_osa_zip=lambda: _build_zip_bytes(document, media_streams),
        source_kind=prev.source_kind,
        source_url=prev.source_url,
        source_posted_at=prev.source_posted_at,
        source_id=None,
        title=cleaned_title,
        thumbnail_bytes=thumb_bytes,
        is_video="video" in kinds,
        source_media=tuple(merged_source_media),
        media_sha256s=tuple(sorted(media_streams.keys())),
    )


def _staged_link_file(
    uploads: Mapping[uuid.UUID, Upload], upload_id: uuid.UUID
) -> tuple[Upload, str]:
    """The caller's staged file and the canonical URL of the post it comes from."""
    upload = uploads.get(upload_id)
    if upload is None:
        raise AssistInvalidInputError("Staged upload not found.")
    if upload.expires_at <= datetime.now(UTC):
        raise AssistInvalidInputError("Staged upload has expired; import the link again.")
    post_url = assist_post_url(upload.source_url) if upload.source_url else None
    if post_url is None:
        raise AssistInvalidInputError(
            "Assist takes files imported from X, Telegram, TikTok or Facebook post links."
        )
    return upload, post_url


def _staged_uploads(
    db: Session, *, user: User, upload_ids: list[uuid.UUID]
) -> dict[uuid.UUID, Upload]:
    return {
        upload.id: upload
        for upload in db.query(Upload).filter(
            Upload.id.in_(upload_ids),
            Upload.uploader_id == user.id,
            Upload.purpose == "source",
        )
    }


def _prepare_link_input(
    db: Session, *, user: User, upload_ids: list[uuid.UUID], title: str | None, now: datetime
) -> _PreparedAssistInput:
    cleaned_title = _clean_optional_text(title, max_len=255)
    engine_title = _clean_context_text(cleaned_title)
    uploads = _staged_uploads(db, user=user, upload_ids=upload_ids)
    first, run_url = _staged_link_file(uploads, upload_ids[0])

    source_entries: list[dict[str, Any]] = []
    media_streams: dict[str, tuple[Callable[[], Iterator[bytes]], str]] = {}
    source_media: list[_PreparedMedia] = []
    thumb_bytes: bytes | None = None
    for index, upload_id in enumerate(dict.fromkeys(upload_ids)):
        upload, post_url = _staged_link_file(uploads, upload_id)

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

        link_entry: dict[str, Any] = {"url": post_url}
        if upload.source_posted_at is not None:
            link_entry["posted_at"] = format_instant(upload.source_posted_at)
        source_entry: dict[str, Any] = {
            "id": str(uuid.uuid4()),
            "media": media_entry,
            "links": [link_entry],
        }
        if engine_title is not None:
            source_entry["title"] = engine_title
        source_entries.append(source_entry)
        media_streams[sha256] = (_stream_storage_key(upload.storage_key), mime)

        source_media.append(
            _PreparedMedia(
                kind=upload.kind,
                mime=mime,
                storage_key=upload.storage_key,
                source_index=len(source_entries) - 1,
                source_url=post_url if post_url != run_url else None,
            )
        )
        if index == 0 and upload.kind == "image":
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
        build_osa_zip=lambda: _build_zip_bytes(document, media_streams),
        source_kind="link",
        source_url=run_url,
        source_posted_at=first.source_posted_at,
        source_id=None,
        title=cleaned_title,
        thumbnail_bytes=thumb_bytes,
        is_video=any(upload.kind == "video" for upload in uploads.values()),
        source_media=tuple(source_media),
        media_sha256s=tuple(sorted(media_streams.keys())),
    )


def _extract_osa_media_sha256s(document: Mapping[str, Any]) -> tuple[str, ...]:
    digests: set[str] = set()
    for src in document.get("sources") or ():
        if not isinstance(src, Mapping):
            continue
        media = src.get("media")
        if not isinstance(media, Mapping):
            continue
        sha = media.get("sha256")
        if isinstance(sha, str) and OSA_SHA256_PATTERN.fullmatch(sha.strip().lower()):
            digests.add(sha.strip().lower())
    return tuple(sorted(digests))


def _check_media_limits(kinds: list[str]) -> None:
    """Refuse a run input over the media limits: ``ASSIST_MAX_MEDIA`` files, one video at most."""
    if len(kinds) > ASSIST_MAX_MEDIA:
        raise AssistInvalidInputError(f"A run takes at most {ASSIST_MAX_MEDIA} media files.")
    if kinds.count("video") > 1:
        raise AssistInvalidInputError("A run takes one video at most.")


def _extract_osa_source_media(
    document: Mapping[str, Any], files: Mapping[str, bytes]
) -> tuple[_PreparedMedia, ...]:
    """List the bundled photo and video files of the document sources, in source order."""
    found: dict[str, _PreparedMedia] = {}
    for index, src in enumerate(document.get("sources") or ()):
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
                found[sha] = _PreparedMedia(
                    kind="video", mime=mime, data=files[sha], source_index=index
                )
            elif low in ALLOWED_IMAGE_TYPES or low.startswith("image/"):
                found[sha] = _PreparedMedia(
                    kind="image", mime=mime, data=files[sha], source_index=index
                )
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
    sources = document.get("sources") or []
    media = sources[0].get("media") if sources and isinstance(sources[0], Mapping) else None
    if isinstance(media, Mapping):
        sha, mime = media.get("sha256"), media.get("mime")
        if isinstance(sha, str) and sha in files and isinstance(mime, str):
            return _make_thumb_jpeg(files[sha], mime)
    return None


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
    dt = assist_client.parse_datetime(value)
    return format_instant(dt) if dt else None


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
    [item] = build_run_list(db, [run], viewer=viewer)
    return AssistRunRead(
        **item.model_dump(),
        stage=run.stage,
        stage_detail=run.stage_detail,
        progress=run.progress,
        source_id=run.source_id,
        source_posted_at=run.source_posted_at,
        context=run.context,
        search_area=search_area,
        clip_ranges=(
            [AssistClipRange.model_validate(r) for r in run.clip_ranges]
            if run.clip_ranges is not None
            else None
        ),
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


def retry_proof(db: Session, *, user: User, run_id: uuid.UUID) -> AssistRunRead:
    prev = db.query(AssistRun).filter(AssistRun.id == run_id, *visible_runs(user)).first()
    if prev is None or prev.user_id != user.id:
        raise AssistInvalidInputError("Previous assist run not found.")
    until = assist_client.parse_datetime((prev.result_summary or {}).get("proof_retry_until"))
    if (
        prev.status != "succeeded"
        or prev.outcome != "none"
        or not prev.provider_job_id
        or not until
        or until <= datetime.now(UTC)
    ):
        raise AssistInvalidInputError("Proof retry is unavailable or has expired.")
    payload = AssistRunCreate.model_validate(
        {
            "retry_from_run_id": prev.id,
            "mode": prev.mode,
            "context": prev.context,
            "search_area": prev.search_area,
            "target": {"lat": prev.target_lat, "lng": prev.target_lng}
            if prev.mode == "prove"
            else None,
            "clip_ranges": prev.clip_ranges,
        }
    )
    return create_run(db, user=user, payload=payload, proof_retry_of=prev.provider_job_id)


def create_run_or_reuse(
    db: Session,
    *,
    user: User,
    payload: AssistRunCreate,
    proof_retry_of: str | None = None,
) -> AssistRunCreation:
    check_access(user)
    _validate_mode_inputs(payload)

    now = datetime.now(UTC)
    if payload.upload_id is not None:
        prepared = _prepare_link_input(
            db,
            user=user,
            upload_ids=[payload.upload_id, *payload.additional_upload_ids],
            title=payload.title,
            now=now,
        )
    else:
        assert payload.retry_from_run_id is not None
        prepared = _prepare_retry_input(
            db,
            user=user,
            run_id=payload.retry_from_run_id,
            title=payload.title,
            additional_upload_ids=payload.additional_upload_ids,
            retry_media_index=payload.retry_media_index,
            now=now,
        )

    if payload.clip_ranges is not None and not prepared.is_video:
        raise AssistInvalidInputError("clip_ranges is only supported for video media.")

    cleaned_context = _clean_context_text(payload.context)
    media_key = _compute_media_key(prepared.media_sha256s)
    dedup_key = _compute_dedup_key(
        mode=payload.mode,
        media_sha256s=prepared.media_sha256s,
        cleaned_context=cleaned_context,
        search_area=payload.search_area,
        target=payload.target,
        clip_ranges=payload.clip_ranges,
    )

    # Lock order: dedup advisory lock first, user row lock second.
    if dedup_key is not None:
        _lock_dedup_key(db, dedup_key)
        existing = _find_reusable_run(db, dedup_key=dedup_key, now=now)
        if existing is not None:
            return AssistRunCreation(
                run=_to_run_read(db, existing, viewer=user),
                reused=True,
                reused_own_run=existing.user_id == user.id,
            )

    related_row = _find_related_source_run(
        db,
        media_key=media_key,
        source_url=prepared.source_url,
        now=now,
        exclude_run_id=payload.retry_from_run_id,
    )
    related_read = (
        AssistRelatedRunRead(
            id=related_row.id,
            mode=related_row.mode,
            status=related_row.status,
            outcome=run_outcome(related_row),
            author_username=related_row.user.username,
            differences=_describe_run_differences(
                mode=payload.mode,
                media_key=media_key,
                cleaned_context=cleaned_context,
                search_area=payload.search_area,
                target=payload.target,
                clip_ranges=payload.clip_ranges,
                related=related_row,
            ),
        )
        if related_row is not None
        else None
    )
    related_own_run = related_row is not None and related_row.user_id == user.id

    # Lock the user row to prevent concurrent submits from bypassing daily caps.
    lock_row(db, User, User.id == user.id).first()
    _enforce_quotas(db, user=user, mode=payload.mode, now=now)

    osa_zip_bytes = prepared.build_osa_zip()
    clip_ranges = (
        [r.model_dump(mode="json") for r in payload.clip_ranges]
        if payload.clip_ranges is not None
        else None
    )
    run_id = uuid.uuid4()
    uploaded_keys: list[str] = []
    thumbnail_key: str | None = None
    source_media: list[dict[str, Any]] = []
    storage = get_storage()
    # Route transitory input packages to S3_STAGING_BUCKET (7-day expiry, outside Object Lock).
    input_osa_key = f"{STAGING_KEY_PREFIX}assist/{run_id}/input.osa.zip"
    store(storage, osa_zip_bytes, input_osa_key, "application/zip")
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
            entry: dict[str, Any] = {
                "key": dest_media_key,
                "kind": media.kind,
                "source_index": media.source_index,
            }
            if media.source_url:
                entry["source_url"] = media.source_url
            source_media.append(entry)
            uploaded_keys.append(dest_media_key)

    run = AssistRun(
        id=run_id,
        user_id=user.id,
        mode=payload.mode,
        status="queued",
        source_kind=prepared.source_kind,
        source_url=prepared.source_url,
        source_posted_at=prepared.source_posted_at,
        source_id=prepared.source_id,
        title=prepared.title,
        context=cleaned_context,
        search_area=(
            payload.search_area.model_dump(mode="json") if payload.search_area is not None else None
        ),
        clip_ranges=clip_ranges,
        target_lat=payload.target.lat if payload.target is not None else None,
        target_lng=payload.target.lng if payload.target is not None else None,
        dedup_key=dedup_key,
        media_key=media_key,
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
    if proof_retry_of:
        provider_request["proof_retry_of"] = proof_retry_of
    if cleaned_context is not None:
        provider_request["context"] = cleaned_context
    if payload.search_area is not None:
        provider_request["search_area"] = payload.search_area.model_dump(mode="json")
    if payload.target is not None:
        provider_request["target"] = payload.target.model_dump(mode="json")
    # A proof retry reuses the provider's stored ranges, and the provider rejects them if resent.
    if clip_ranges is not None and not proof_retry_of:
        provider_request["clip_ranges"] = clip_ranges

    try:
        receipt = assist_client.submit_job(provider_request, osa_zip_bytes)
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
    run_read = _to_run_read(db, run, viewer=user)
    if related_read is not None:
        run_read = run_read.model_copy(update={"related_run": related_read})
    return AssistRunCreation(
        run=run_read,
        reused=False,
        related_run=related_read,
        related_own_run=related_own_run,
    )


def create_run(
    db: Session,
    *,
    user: User,
    payload: AssistRunCreate,
    proof_retry_of: str | None = None,
) -> AssistRunRead:
    return create_run_or_reuse(db, user=user, payload=payload, proof_retry_of=proof_retry_of).run


def detect_shots(
    db: Session,
    *,
    user: User,
    payload: AssistShotsRequest,
) -> AssistShotsRead:
    """Detect shots in a staged video or a previous run's video via the assist provider."""
    if not is_configured():
        raise AssistNotConfiguredError("Geolocation assist is not configured on this instance.")
    if not user_can_use_assist(user):
        raise AssistAccessDeniedError("Geolocation assist is restricted on this instance.")

    storage = get_storage()
    storage_key: str | None = None
    raw_video: bytes | None = None
    mime = "video/mp4"

    if payload.upload_id is not None:
        uploads = _staged_uploads(db, user=user, upload_ids=[payload.upload_id])
        upload, _post_url = _staged_link_file(uploads, payload.upload_id)
        if upload.kind != "video":
            raise AssistInvalidInputError("Shot detection requires a video file.")
        storage_key = upload.storage_key
        mime = upload.mime or content_type_of_key(storage_key) or "video/mp4"
    else:
        assert payload.run_id is not None
        prev = (
            db.query(AssistRun).filter(AssistRun.id == payload.run_id, *visible_runs(user)).first()
        )
        if prev is None:
            raise AssistInvalidInputError("Previous assist run not found.")
        if prev.source_id is not None:
            source = db.get(Source, prev.source_id)
            if source is None or not cases_service.source_visible_to(
                db, source, user, allow_removed_for_owner=True
            ):
                raise AssistInvalidInputError("Source not found or not accessible.")
        video_entry = next(
            (entry for entry in stored_source_media(prev) if entry["kind"] == "video"),
            None,
        )
        if video_entry is not None:
            storage_key = video_entry["key"]
            mime = content_type_of_key(storage_key) or "video/mp4"
        else:
            for key in (
                f"{STAGING_KEY_PREFIX}assist/{prev.id}/input.osa.zip",
                f"assist/{prev.id}/input.osa.zip",
                prev.result_osa_key,
            ):
                if not key:
                    continue
                try:
                    raw_zip = read_stored_bytes(key)
                    parsed = osa_service.read_osa_zip_bytes(raw_zip)
                except (
                    FileNotFoundError,
                    OSError,
                    ValueError,
                    ClientError,
                    InvalidOsaDocumentError,
                    InvalidOsaArchiveError,
                    OsaArchiveTooLargeError,
                ):
                    continue
                extracted = next(
                    (
                        media
                        for media in _extract_osa_source_media(parsed.document, parsed.files)
                        if media.kind == "video" and media.data is not None
                    ),
                    None,
                )
                if extracted is not None:
                    raw_video = extracted.data
                    mime = extracted.mime or "video/mp4"
                    break
        if storage_key is None and raw_video is None:
            raise AssistInvalidInputError("Shot detection requires a video file.")

    filename = _neutral_media_filename(mime, "video")
    with tempfile.TemporaryDirectory() as tmp:
        video_path = Path(tmp) / filename
        if storage_key is not None:
            size = storage.head_size(storage_key)
            if size is None:
                raise AssistInvalidInputError("Video file is missing from storage.")
            if size > settings.max_video_size:
                raise AssistInvalidInputError("Video exceeds maximum allowed size.")
            try:
                storage.get_to_path(storage_key, video_path)
            except (FileNotFoundError, OSError, ValueError, ClientError) as exc:
                raise AssistInvalidInputError("Video file is missing from storage.") from exc
        else:
            assert raw_video is not None
            if len(raw_video) > settings.max_video_size:
                raise AssistInvalidInputError("Video exceeds maximum allowed size.")
            video_path.write_bytes(raw_video)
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

        if run.thumbnail_key is None and not run.source_media:
            thumb_bytes = _extract_osa_thumbnail(parsed.document, parsed.files)
            if thumb_bytes is not None:
                thumb_key = f"assist/{run.id}/thumb.jpg"
                store(storage, thumb_bytes, thumb_key, DERIVATIVE_CONTENT_TYPE)
                stored_keys.append(thumb_key)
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


_VALID_CANDIDATE_STATUSES: frozenset[str] = frozenset({"lead", "inconclusive", "ruled_out"})


def _parse_candidates(raw: Any) -> list[AssistCandidateRead]:
    candidates: list[AssistCandidateRead] = []
    if not isinstance(raw, list):
        return candidates
    seen: set[tuple[float, float]] = set()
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
        key = (round(lat, 5), round(lng, 5))
        if key in seen:
            continue
        raw_label = cand.get("label")
        label = (
            _clean_provider_output_text(raw_label, max_len=160)
            if isinstance(raw_label, str)
            else None
        )
        raw_status = cand.get("status")
        status: str | None = (
            raw_status
            if isinstance(raw_status, str) and raw_status in _VALID_CANDIDATE_STATUSES
            else None
        )
        raw_reason = cand.get("reason")
        legacy_reason = cand.get("rejection_reason")
        if raw_reason is None and legacy_reason is not None:
            raw_reason = legacy_reason
            if status is None and isinstance(legacy_reason, str) and legacy_reason.strip():
                status = "ruled_out"
        reason = (
            _clean_provider_output_text(raw_reason, max_len=350)
            if isinstance(raw_reason, str)
            else None
        )
        candidates.append(
            AssistCandidateRead(
                lat=lat,
                lng=lng,
                label=label,
                status=status,  # type: ignore[arg-type]
                reason=reason,
            )
        )
        seen.add(key)
        if len(candidates) >= 6:
            break
    return candidates


def _parse_clip_range(raw: Any) -> AssistClipRange | None:
    if not isinstance(raw, Mapping):
        return None
    start_s = _finite_float(raw.get("start_s"))
    end_s = _finite_float(raw.get("end_s"))
    if start_s is None or end_s is None or start_s < 0 or end_s <= start_s:
        return None
    return AssistClipRange(start_s=round(start_s, 3), end_s=round(end_s, 3))


def _parse_shots(raw: Any) -> list[AssistIdentifiedShot]:
    if not isinstance(raw, list):
        return []
    shots: list[AssistIdentifiedShot] = []
    for item in raw[:8]:
        if not isinstance(item, Mapping):
            continue
        raw_label = item.get("label")
        label = (
            _clean_provider_output_text(raw_label, max_len=160)
            if isinstance(raw_label, str)
            else None
        )
        if not label:
            continue
        media_index: int | None = None
        raw_idx = item.get("media_index")
        if isinstance(raw_idx, int) and not isinstance(raw_idx, bool) and raw_idx >= 0:
            media_index = raw_idx
        start_s: float | None = None
        end_s: float | None = None
        raw_start = _finite_float(item.get("start_s"))
        raw_end = _finite_float(item.get("end_s"))
        if raw_start is not None and raw_end is not None and raw_start >= 0 and raw_end > raw_start:
            start_s = round(raw_start, 2)
            end_s = round(raw_end, 2)
        shots.append(
            AssistIdentifiedShot(
                label=label,
                media_index=media_index,
                start_s=start_s,
                end_s=end_s,
            )
        )
    return shots


def _parse_clues(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    clues: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        cleaned = _clean_provider_output_text(item, max_len=240)
        if cleaned:
            clues.append(cleaned)
        if len(clues) >= 4:
            break
    return clues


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
    blocker = body.get("blocker")
    return AssistResultSummary(
        text=text,
        clues=_parse_clues(body.get("clues")),
        blocker=_clean_provider_output_text(blocker, max_len=300)
        if isinstance(blocker, str)
        else None,
        next_check=_clean_provider_output_text(next_check, max_len=450)
        if isinstance(next_check, str)
        else None,
        analyzed_clip=_parse_clip_range(body.get("analyzed_clip")),
        shots=_parse_shots(body.get("shots")),
        area=area,
        candidates=_parse_candidates(body.get("candidates")),
        proof_retry_until=assist_client.parse_datetime(body.get("proof_retry_until")),
        landmarks=[
            AssistPointRead(lat=point.lat, lng=point.lng, label=point.label)
            for point in _parse_candidates(body.get("landmarks"))
        ],
    )


def _strip_trace_extensions_for_draft(document: dict[str, Any], run: AssistRun) -> dict[str, Any]:
    """Clean internal trace extensions and fill missing title, posted_at, or clips before draft import."""
    doc = dict(document)
    sources = [dict(s) if isinstance(s, Mapping) else s for s in (doc.get("sources") or [])]
    video_source_ids = {
        str(s["id"])
        for s in sources
        if isinstance(s, dict)
        and isinstance(s.get("id"), str)
        and isinstance(s.get("media"), Mapping)
        and isinstance(s["media"].get("mime"), str)
        and s["media"]["mime"].lower().startswith("video/")
    }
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
        if run.clip_ranges and isinstance(ev0.get("sources"), list):
            clips = [
                {"start_s": round(float(c["start_s"]), 3), "end_s": round(float(c["end_s"]), 3)}
                for c in run.clip_ranges
                if isinstance(c, Mapping)
                and _finite_float(c.get("start_s")) is not None
                and _finite_float(c.get("end_s")) is not None
            ]
            if clips:
                cited_sources = [
                    dict(ref) if isinstance(ref, Mapping) else ref for ref in ev0["sources"]
                ]
                for ref in cited_sources:
                    if (
                        isinstance(ref, dict)
                        and not ref.get("clips")
                        and (
                            ref.get("id") in video_source_ids
                            or (not video_source_ids and len(cited_sources) == 1)
                        )
                    ):
                        ref["clips"] = clips
                        break
                ev0["sources"] = cited_sources
    doc["events"] = events

    if run.source_posted_at is not None:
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
                c
                for c in _parse_candidates(trace.get("candidates"))
                if c.status == "ruled_out" or c.reason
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
        elif (
            result.outcome in ("area", "multiple_locations", "none")
            and result.json_body is not None
        ):
            summary = _parse_json_result(result.json_body)
            if isinstance(result.json_body.get("trace"), Mapping):
                fallback_trace = result.json_body["trace"]
            if result.outcome != "area" or run.mode == "prove":
                summary.area = None
            if result.outcome == "multiple_locations":
                run.outcome = "multiple_locations"
            else:
                summary.shots = []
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


def _percentile(sorted_values: list[float], fraction: float) -> float | None:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return round(sorted_values[0], 1)
    idx = (len(sorted_values) - 1) * fraction
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(sorted_values[lo], 1)
    return round(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (idx - lo), 1)


def _normalize_error_message(raw: str | None) -> str:
    if not raw or not raw.strip():
        return "Unknown error"
    collapsed = " ".join(raw.split())
    return collapsed[:160]


def _serialize_admin_assist_run(
    row: AssistRun,
    *,
    published_event_status: str | None = None,
) -> AdminAssistRunSummaryRead:
    status_lit = (
        published_event_status
        if published_event_status in ("draft", "geolocated", "closed")
        else None
    )
    return AdminAssistRunSummaryRead(
        id=row.id,
        mode=row.mode,
        status=row.status,
        outcome=run_outcome(row),
        source_kind=row.source_kind,
        title=row.title,
        author_username=row.user.username if row.user is not None else "unknown",
        cost_usd=round(float(row.cost_usd), 4) if row.cost_usd is not None else None,
        duration_s=row.duration_s,
        published_event_id=row.published_event_id if status_lit is not None else None,
        published_event_status=status_lit,  # type: ignore[arg-type]
        error_message=row.error_message,
        created_at=row.created_at,
    )


def list_admin_assist_runs(
    db: Session,
    *,
    limit: int,
    cursor: tuple[datetime, uuid.UUID] | None = None,
    status: str | None = None,
    mode: str | None = None,
    outcome: str | None = None,
    author: str | None = None,
) -> list[AssistRun]:
    """Keyset-paged assist runs across all accounts, newest first."""
    query = db.query(AssistRun).options(joinedload(AssistRun.user))
    if status == "active":
        query = query.filter(AssistRun.status.in_(_ACTIVE_STATUSES))
    elif status is not None:
        query = query.filter(AssistRun.status == status)
    if mode is not None:
        query = query.filter(AssistRun.mode == mode)
    if outcome is not None:
        if outcome == "none":
            query = query.filter(
                AssistRun.status == "succeeded",
                (AssistRun.outcome == "none")
                | ((AssistRun.mode == "prove") & (AssistRun.outcome == "area")),
            )
        elif outcome == "area":
            query = query.filter(
                AssistRun.status == "succeeded",
                AssistRun.mode == "geolocate",
                AssistRun.outcome == "area",
            )
        else:
            query = query.filter(AssistRun.status == "succeeded", AssistRun.outcome == outcome)
    if author and author.strip():
        query = query.filter(
            AssistRun.user.has(User.username.icontains(author.strip(), autoescape=True))
        )
    if cursor is not None:
        query = query.filter(keyset_before((AssistRun.created_at, AssistRun.id), cursor))
    return query.order_by(AssistRun.created_at.desc(), AssistRun.id.desc()).limit(limit + 1).all()


def serialize_admin_assist_runs(
    db: Session, rows: list[AssistRun]
) -> list[AdminAssistRunSummaryRead]:
    event_ids = {row.published_event_id for row in rows if row.published_event_id is not None}
    event_statuses: dict[uuid.UUID, str] = {}
    if event_ids:
        event_statuses = {
            ev_id: ev_status
            for ev_id, ev_status in db.query(Event.id, Event.status)
            .filter(Event.id.in_(event_ids), Event.deleted_at.is_(None))
            .all()
        }
    return [
        _serialize_admin_assist_run(
            row,
            published_event_status=(
                event_statuses.get(row.published_event_id)
                if row.published_event_id is not None
                else None
            ),
        )
        for row in rows
    ]


def admin_assist_stats(db: Session, *, days: int = 30) -> AdminAssistStatsRead:
    """Aggregate live, UTC-day, UTC-month, and rolling-window assist telemetry for admins."""
    now = datetime.now(UTC)
    day_start, _resets_at = utc_day_window(now)
    month_start = _utc_month_start(now)
    hourly = days == 1
    if hourly:
        current_hour = now.replace(minute=0, second=0, microsecond=0)
        window_start = current_hour - timedelta(hours=23)
        prev_window_start = window_start - timedelta(hours=24)
    else:
        window_start = day_start - timedelta(days=days - 1)
        prev_window_start = window_start - timedelta(days=days)

    def _bucket_key(stamp: datetime) -> str:
        utc_dt = stamp.astimezone(UTC)
        return utc_dt.strftime("%Y-%m-%dT%H:00:00Z") if hourly else utc_dt.date().isoformat()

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
    first_costed_at = (
        db.query(func.min(AssistRun.created_at))
        .filter(AssistRun.created_at >= month_start, AssistRun.cost_usd.isnot(None))
        .scalar()
    )
    month_total = 0
    month_geolocate = 0
    month_prove = 0
    month_place = 0
    month_area = 0
    month_multiple_locations = 0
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
            elif outcome == "multiple_locations":
                month_multiple_locations += n
            else:
                month_none += n
        elif status_val == "failed":
            month_failed += n
        elif status_val == "cancelled":
            month_cancelled += n
        month_spend += float(spend or 0.0)
        month_costed += int(costed or 0)

    # Single read across the current and previous windows for series, percentiles, analysts, errors.
    window_rows = (
        db.query(
            AssistRun.mode,
            AssistRun.status,
            AssistRun.outcome,
            AssistRun.source_kind,
            AssistRun.cost_usd,
            AssistRun.duration_s,
            AssistRun.published_event_id,
            Event.status,
            Event.deleted_at,
            AssistRun.error_message,
            AssistRun.created_at,
            User.username,
        )
        .outerjoin(User, AssistRun.user_id == User.id)
        .outerjoin(Event, AssistRun.published_event_id == Event.id)
        .filter(AssistRun.created_at >= prev_window_start)
        .all()
    )

    daily_raw: dict[str, dict[str, Any]] = {}
    bucket_count = 24 if hourly else days
    for offset in range(bucket_count):
        step = timedelta(hours=offset) if hourly else timedelta(days=offset)
        day_key = _bucket_key(window_start + step)
        daily_raw[day_key] = {
            "total": 0,
            "place": 0,
            "area": 0,
            "multiple_locations": 0,
            "none": 0,
            "failed": 0,
            "cancelled": 0,
            "spend": 0.0,
            "costed": 0,
            "dur_sum": 0.0,
            "dur_count": 0,
        }

    period_total = 0
    period_geolocate = 0
    period_prove = 0
    period_place = 0
    period_area = 0
    period_multiple_locations = 0
    period_none = 0
    period_failed = 0
    period_cancelled = 0
    period_published = 0
    period_spend = 0.0
    period_costed = 0
    period_place_spend = 0.0
    period_place_costed = 0
    period_durations: list[float] = []

    prev_total = 0
    prev_place = 0
    prev_area = 0
    prev_multiple_locations = 0
    prev_none = 0
    prev_failed = 0
    prev_spend = 0.0
    prev_costed = 0
    prev_durations: list[float] = []

    analyst_acc: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "run_count": 0,
            "geolocate_runs": 0,
            "prove_runs": 0,
            "place_runs": 0,
            "failed_runs": 0,
            "published_runs": 0,
            "spend_usd": 0.0,
            "dur_sum": 0.0,
            "dur_count": 0,
        }
    )
    source_kind_counts: dict[str, int] = defaultdict(int)
    error_acc: dict[str, dict[str, Any]] = {}

    for (
        mode,
        status_val,
        outcome,
        source_kind,
        cost_usd,
        duration_s,
        published_event_id,
        event_status,
        event_deleted_at,
        error_message,
        created_at,
        username,
    ) in window_rows:
        norm_outcome = "none" if mode == "prove" and outcome == "area" else outcome
        if created_at < window_start:
            prev_total += 1
            if status_val == "succeeded":
                if norm_outcome == "place":
                    prev_place += 1
                elif norm_outcome == "area":
                    prev_area += 1
                elif norm_outcome == "multiple_locations":
                    prev_multiple_locations += 1
                else:
                    prev_none += 1
            elif status_val == "failed":
                prev_failed += 1
            if cost_usd is not None:
                prev_spend += float(cost_usd)
                prev_costed += 1
            if duration_s is not None and duration_s >= 0:
                prev_durations.append(float(duration_s))
            continue

        is_published = (
            published_event_id is not None
            and event_status == STATUS_GEOLOCATED
            and event_deleted_at is None
        )
        period_total += 1
        if mode == "geolocate":
            period_geolocate += 1
        elif mode == "prove":
            period_prove += 1
        if is_published:
            period_published += 1
        source_kind_counts[source_kind] += 1

        day_key = _bucket_key(created_at)
        bucket = daily_raw.get(day_key)
        if bucket is not None:
            bucket["total"] += 1

        analyst_name = username or "unknown"
        astat = analyst_acc[analyst_name]
        astat["run_count"] += 1
        if mode == "geolocate":
            astat["geolocate_runs"] += 1
        elif mode == "prove":
            astat["prove_runs"] += 1
        if is_published:
            astat["published_runs"] += 1

        if status_val == "succeeded":
            if norm_outcome == "place":
                period_place += 1
                astat["place_runs"] += 1
                if bucket is not None:
                    bucket["place"] += 1
                if cost_usd is not None:
                    period_place_spend += float(cost_usd)
                    period_place_costed += 1
            elif norm_outcome == "area":
                period_area += 1
                if bucket is not None:
                    bucket["area"] += 1
            elif norm_outcome == "multiple_locations":
                period_multiple_locations += 1
                if bucket is not None:
                    bucket["multiple_locations"] += 1
            else:
                period_none += 1
                if bucket is not None:
                    bucket["none"] += 1
        elif status_val == "failed":
            period_failed += 1
            astat["failed_runs"] += 1
            if bucket is not None:
                bucket["failed"] += 1
            err_key = _normalize_error_message(error_message)
            existing = error_acc.get(err_key)
            if existing is None:
                error_acc[err_key] = {"count": 1, "last_seen_at": created_at}
            else:
                existing["count"] += 1
                if created_at > existing["last_seen_at"]:
                    existing["last_seen_at"] = created_at
        elif status_val == "cancelled":
            period_cancelled += 1
            if bucket is not None:
                bucket["cancelled"] += 1

        if cost_usd is not None:
            cost_val = float(cost_usd)
            period_spend += cost_val
            period_costed += 1
            astat["spend_usd"] += cost_val
            if bucket is not None:
                bucket["spend"] += cost_val
                bucket["costed"] += 1

        if duration_s is not None and duration_s >= 0:
            dur_val = float(duration_s)
            period_durations.append(dur_val)
            astat["dur_sum"] += dur_val
            astat["dur_count"] += 1
            if bucket is not None:
                bucket["dur_sum"] += dur_val
                bucket["dur_count"] += 1

    period_durations.sort()
    prev_durations.sort()
    period_finished = (
        period_place + period_area + period_multiple_locations + period_none + period_failed
    )
    prev_finished = prev_place + prev_area + prev_multiple_locations + prev_none + prev_failed

    daily_series = [
        AdminAssistDayBucketRead(
            date=day_key,
            total_runs=b["total"],
            place_runs=b["place"],
            area_runs=b["area"],
            multiple_locations_runs=b["multiple_locations"],
            none_runs=b["none"],
            failed_runs=b["failed"],
            cancelled_runs=b["cancelled"],
            spend_usd=round(b["spend"], 4),
            avg_cost_usd=round(b["spend"] / b["costed"], 4) if b["costed"] > 0 else None,
            avg_duration_s=round(b["dur_sum"] / b["dur_count"], 1) if b["dur_count"] > 0 else None,
        )
        for day_key, b in daily_raw.items()
    ]

    top_analysts = [
        AdminAssistAnalystStatRead(
            username=uname,
            run_count=a["run_count"],
            geolocate_runs=a["geolocate_runs"],
            prove_runs=a["prove_runs"],
            place_runs=a["place_runs"],
            failed_runs=a["failed_runs"],
            published_runs=a["published_runs"],
            spend_usd=round(a["spend_usd"], 4),
            avg_duration_s=round(a["dur_sum"] / a["dur_count"], 1) if a["dur_count"] > 0 else None,
        )
        for uname, a in sorted(
            analyst_acc.items(),
            key=lambda kv: (-kv[1]["run_count"], -kv[1]["spend_usd"], kv[0]),
        )[:10]
    ]

    by_source_kind = [
        AdminNamedCountRead(key=k, count=v)
        for k, v in sorted(source_kind_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    top_errors = [
        AdminAssistErrorStatRead(
            message=msg,
            count=info["count"],
            last_seen_at=info["last_seen_at"],
        )
        for msg, info in sorted(
            error_acc.items(),
            key=lambda kv: (-kv[1]["count"], -kv[1]["last_seen_at"].timestamp()),
        )[:8]
    ]

    recent_rows = (
        db.query(AssistRun)
        .options(joinedload(AssistRun.user))
        .order_by(AssistRun.created_at.desc(), AssistRun.id.desc())
        .limit(20)
        .all()
    )
    recent = serialize_admin_assist_runs(db, recent_rows)

    days_in_month = calendar.monthrange(now.year, now.month)[1]
    month_end = month_start + timedelta(days=days_in_month)
    remaining_days = max((month_end - now).total_seconds() / 86400.0, 0.0)
    if month_spend > 0:
        first_day_start = (
            first_costed_at.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
            if first_costed_at is not None
            else month_start
        )
        active_start = max(month_start, first_day_start)
        active_days = max((now - active_start).total_seconds() / 86400.0, 1.0)
        projected_spend = round(month_spend + (month_spend / active_days) * remaining_days, 2)
    else:
        projected_spend = 0.0

    budget = float(settings.geolocation_assist_monthly_budget_usd)
    return AdminAssistStatsRead(
        enabled=is_configured(),
        allowed_usernames=sorted(settings.geolocation_assist_allowlist),
        daily_geolocate_limit=settings.geolocation_assist_daily_geolocate_limit,
        daily_prove_limit=settings.geolocation_assist_daily_prove_limit,
        monthly_budget_usd=budget,
        budget_exhausted=_monthly_budget_exhausted(db, now),
        active_runs=int(active_runs),
        today_geolocate_runs=today_geolocate,
        today_prove_runs=today_prove,
        today_spend_usd=round(today_spend, 4),
        month_total_runs=month_total,
        month_geolocate_runs=month_geolocate,
        month_prove_runs=month_prove,
        month_place_runs=month_place,
        month_area_runs=month_area,
        month_multiple_locations_runs=month_multiple_locations,
        month_none_runs=month_none,
        month_failed_runs=month_failed,
        month_cancelled_runs=month_cancelled,
        month_spend_usd=round(month_spend, 4),
        month_avg_cost_usd=round(month_spend / month_costed, 4) if month_costed > 0 else None,
        month_projected_spend_usd=projected_spend,
        window_days=days,
        period_total_runs=period_total,
        period_geolocate_runs=period_geolocate,
        period_prove_runs=period_prove,
        period_place_runs=period_place,
        period_area_runs=period_area,
        period_multiple_locations_runs=period_multiple_locations,
        period_none_runs=period_none,
        period_failed_runs=period_failed,
        period_cancelled_runs=period_cancelled,
        period_published_runs=period_published,
        period_spend_usd=round(period_spend, 4),
        period_avg_cost_usd=round(period_spend / period_costed, 4) if period_costed > 0 else None,
        period_cost_per_place_usd=(
            round(period_spend / period_place, 4)
            if period_place > 0 and period_costed > 0
            else None
        ),
        period_place_avg_cost_usd=(
            round(period_place_spend / period_place_costed, 4) if period_place_costed > 0 else None
        ),
        period_avg_duration_s=(
            round(sum(period_durations) / len(period_durations), 1) if period_durations else None
        ),
        period_median_duration_s=_percentile(period_durations, 0.5),
        period_p90_duration_s=_percentile(period_durations, 0.9),
        period_place_rate=round(period_place / period_finished, 4) if period_finished > 0 else None,
        period_failure_rate=(
            round(period_failed / period_finished, 4) if period_finished > 0 else None
        ),
        prev_period_total_runs=prev_total,
        prev_period_spend_usd=round(prev_spend, 4),
        prev_period_avg_cost_usd=round(prev_spend / prev_costed, 4) if prev_costed > 0 else None,
        prev_period_cost_per_place_usd=(
            round(prev_spend / prev_place, 4) if prev_place > 0 and prev_costed > 0 else None
        ),
        prev_period_median_duration_s=_percentile(prev_durations, 0.5),
        prev_period_place_rate=round(prev_place / prev_finished, 4) if prev_finished > 0 else None,
        prev_period_failure_rate=(
            round(prev_failed / prev_finished, 4) if prev_finished > 0 else None
        ),
        daily_series=daily_series,
        top_analysts=top_analysts,
        by_source_kind=by_source_kind,
        top_errors=top_errors,
        recent_runs=recent,
    )
