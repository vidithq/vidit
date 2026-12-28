"""Synchronous HTTP client for an external geolocation assist provider."""

from __future__ import annotations

import base64
import binascii
import json
import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, BinaryIO
from urllib.parse import quote

import httpx

from app.config import settings
from app.errors import AssistNotConfiguredError, AssistProviderError
from app.schemas.assist import ASSIST_MAX_CLIP_RANGES
from app.services.storage import scrub_log

logger = logging.getLogger(__name__)

_SUBMIT_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=120.0, pool=10.0)
_SHOTS_TIMEOUT = httpx.Timeout(connect=10.0, read=120.0, write=60.0, pool=10.0)
_SHOTS_TIMED_OUT = "Shot detection timed out on this video."
_POLL_TIMEOUT = httpx.Timeout(connect=5.0, read=15.0, write=10.0, pool=5.0)
_RESULT_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)
_MAX_SHOT_THUMB_BYTES = 512 * 1024
_JPEG_MAGIC = b"\xff\xd8\xff"


@dataclass(frozen=True)
class ProviderSubmitResponse:
    job_id: str
    mode: str
    status: str
    created_at: datetime | None


@dataclass(frozen=True)
class ProviderJobStatus:
    job_id: str
    mode: str
    status: str
    stage: str | None
    stage_detail: str | None
    progress: float | None
    outcome: str | None
    created_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    duration_s: float | None
    error: str | None
    steps: list[dict[str, Any]] | None = None
    metrics: dict[str, Any] | None = None
    cost_usd: float | None = None
    trace: dict[str, Any] | None = None


@dataclass(frozen=True)
class ProviderJobResult:
    outcome: str
    raw_bytes: bytes | None = None
    json_body: dict[str, Any] | None = None


class AssistProviderJobNotFoundError(AssistProviderError):
    """Raised when the provider reports HTTP 404 for a previously submitted job."""


class AssistProviderBadRequestError(AssistProviderError):
    """Raised when the provider rejects a job submission with HTTP 400."""


@dataclass(frozen=True)
class ProviderCancelResponse:
    job_id: str
    status: str
    cost_usd: float | None = None


@dataclass(frozen=True)
class ProviderShot:
    index: int
    start_s: float
    end_s: float
    duration_s: float
    thumbnail_url: str


@dataclass(frozen=True)
class ProviderShotsResponse:
    duration_s: float
    shots: list[ProviderShot]


def _base_url_and_headers() -> tuple[str, dict[str, str]]:
    base_url = settings.geolocation_assist_url.strip().rstrip("/")
    secret = settings.geolocation_assist_secret.strip()
    if not base_url or not secret:
        raise AssistNotConfiguredError("Geolocation assist is not configured on this instance.")
    return base_url, {"Authorization": f"Bearer {secret}"}


def parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _parse_optional_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def _parse_shot_thumbnail_url(raw_b64: Any) -> str | None:
    if not isinstance(raw_b64, str):
        return None
    compact = "".join(raw_b64.split())
    if not compact:
        return None
    try:
        decoded = base64.b64decode(compact, validate=True)
    except (binascii.Error, ValueError):
        return None
    if not decoded or len(decoded) > _MAX_SHOT_THUMB_BYTES or not decoded.startswith(_JPEG_MAGIC):
        return None
    canonical = base64.b64encode(decoded).decode("ascii")
    return f"data:image/jpeg;base64,{canonical}"


def _parse_optional_str(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned or None


def _extract_error_detail(resp: httpx.Response) -> str | None:
    try:
        data = resp.json()
    except ValueError:
        return None
    if isinstance(data, dict):
        detail = data.get("detail") or data.get("error")
        if isinstance(detail, str) and detail.strip():
            return detail.strip()[:240]
    return None


def _raise_for_provider_status(resp: httpx.Response, *, action: str) -> None:
    if 200 <= resp.status_code < 300:
        return
    logger.warning("Geolocation assist provider %s returned HTTP %s", action, resp.status_code)
    if resp.status_code == 404:
        raise AssistProviderJobNotFoundError(
            f"Geolocation assist provider returned HTTP 404 during {action}."
        )
    if resp.status_code == 400 and action in ("job submission", "shot detection"):
        detail = _extract_error_detail(resp)
        raise AssistProviderBadRequestError(
            detail or "Geolocation assist provider rejected the input."
        )
    raise AssistProviderError(
        f"Geolocation assist provider returned HTTP {resp.status_code} during {action}."
    )


def _decode_json_object(resp: httpx.Response, *, action: str) -> dict[str, Any]:
    try:
        data = resp.json()
    except ValueError as exc:
        raise AssistProviderError(
            f"Geolocation assist provider returned invalid JSON during {action}."
        ) from exc
    if not isinstance(data, dict):
        raise AssistProviderError(
            f"Geolocation assist provider returned an unexpected payload during {action}."
        )
    return data


def submit_job(
    request_payload: dict[str, Any],
    osa_zip_bytes: bytes,
    *,
    filename: str = "input.osa.zip",
) -> ProviderSubmitResponse:
    base_url, headers = _base_url_and_headers()
    try:
        with httpx.Client(timeout=_SUBMIT_TIMEOUT, follow_redirects=False) as client:
            resp = client.post(
                f"{base_url}/v1/jobs",
                headers=headers,
                data={"request": json.dumps(request_payload)},
                files={"osa_archive": (filename, osa_zip_bytes, "application/zip")},
            )
    except httpx.HTTPError as exc:
        logger.warning("Geolocation assist provider submit failed: %s", scrub_log(str(exc)))
        raise AssistProviderError("Could not reach the geolocation assist provider.") from exc

    _raise_for_provider_status(resp, action="job submission")
    data = _decode_json_object(resp, action="job submission")
    job_id = _parse_optional_str(data.get("job_id"))
    mode = _parse_optional_str(data.get("mode"))
    status = _parse_optional_str(data.get("status"))
    if not job_id or not mode or not status:
        raise AssistProviderError("Geolocation assist provider returned an incomplete job receipt.")
    return ProviderSubmitResponse(
        job_id=job_id,
        mode=mode,
        status=status,
        created_at=parse_datetime(data.get("created_at")),
    )


def detect_shots(
    video_file: BinaryIO | bytes,
    *,
    filename: str = "media.mp4",
    content_type: str = "video/mp4",
) -> ProviderShotsResponse:
    base_url, headers = _base_url_and_headers()
    try:
        with httpx.Client(timeout=_SHOTS_TIMEOUT, follow_redirects=False) as client:
            resp = client.post(
                f"{base_url}/v1/shots",
                headers=headers,
                files={"file": (filename, video_file, content_type)},
            )
    except httpx.ReadTimeout as exc:
        logger.warning("Geolocation assist provider shot detection timed out")
        raise AssistProviderError(_SHOTS_TIMED_OUT) from exc
    except httpx.HTTPError as exc:
        logger.warning("Geolocation assist provider shot detection failed: %s", scrub_log(str(exc)))
        raise AssistProviderError("Could not reach the geolocation assist provider.") from exc

    if resp.status_code == 504:
        logger.warning("Geolocation assist provider shot detection returned HTTP 504")
        raise AssistProviderError(_SHOTS_TIMED_OUT)
    _raise_for_provider_status(resp, action="shot detection")
    data = _decode_json_object(resp, action="shot detection")
    duration_s = _parse_optional_float(data.get("duration_s"))
    raw_shots = data.get("shots")
    if duration_s is None or duration_s < 0 or not isinstance(raw_shots, list) or not raw_shots:
        raise AssistProviderError("Geolocation assist provider returned invalid shot metadata.")

    shots: list[ProviderShot] = []
    for entry in raw_shots[:ASSIST_MAX_CLIP_RANGES]:
        if not isinstance(entry, dict):
            raise AssistProviderError("Geolocation assist provider returned an invalid shot entry.")
        raw_idx = entry.get("index")
        if isinstance(raw_idx, bool) or not isinstance(raw_idx, int) or raw_idx < 1:
            raise AssistProviderError("Geolocation assist provider returned an invalid shot index.")
        start_s = _parse_optional_float(entry.get("start_s"))
        end_s = _parse_optional_float(entry.get("end_s"))
        shot_dur = _parse_optional_float(entry.get("duration_s"))
        thumb_url = _parse_shot_thumbnail_url(entry.get("thumbnail_b64"))
        if (
            start_s is None
            or end_s is None
            or shot_dur is None
            or start_s < 0
            or end_s <= start_s
            or shot_dur <= 0
            or thumb_url is None
        ):
            raise AssistProviderError("Geolocation assist provider returned an incomplete shot.")
        shots.append(
            ProviderShot(
                index=raw_idx,
                start_s=start_s,
                end_s=end_s,
                duration_s=shot_dur,
                thumbnail_url=thumb_url,
            )
        )
    return ProviderShotsResponse(duration_s=duration_s, shots=shots)


def get_job(job_id: str) -> ProviderJobStatus:
    base_url, headers = _base_url_and_headers()
    encoded_id = quote(job_id, safe="")
    try:
        with httpx.Client(timeout=_POLL_TIMEOUT, follow_redirects=False) as client:
            resp = client.get(f"{base_url}/v1/jobs/{encoded_id}", headers=headers)
    except httpx.HTTPError as exc:
        logger.warning(
            "Geolocation assist provider status poll failed for %s: %s",
            scrub_log(job_id),
            scrub_log(str(exc)),
        )
        raise AssistProviderError("Could not reach the geolocation assist provider.") from exc

    _raise_for_provider_status(resp, action="status check")
    data = _decode_json_object(resp, action="status check")
    parsed_id = _parse_optional_str(data.get("job_id")) or job_id
    mode = _parse_optional_str(data.get("mode")) or ""
    status = _parse_optional_str(data.get("status"))
    if not status:
        raise AssistProviderError("Geolocation assist provider omitted job status.")
    trace_raw = data.get("trace")
    trace = trace_raw if isinstance(trace_raw, dict) else None
    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list) and trace is not None:
        raw_steps = trace.get("steps")
    steps = (
        [entry for entry in raw_steps if isinstance(entry, dict)]
        if isinstance(raw_steps, list)
        else None
    )
    metrics_raw = data.get("metrics")
    metrics = metrics_raw if isinstance(metrics_raw, dict) else None
    cost_usd = _parse_optional_float(data.get("cost_usd"))
    if cost_usd is None and trace is not None:
        cost_usd = _parse_optional_float(trace.get("cost_usd"))

    return ProviderJobStatus(
        job_id=parsed_id,
        mode=mode,
        status=status,
        stage=_parse_optional_str(data.get("stage")),
        stage_detail=_parse_optional_str(data.get("stage_detail")),
        progress=_parse_optional_float(data.get("progress")),
        outcome=_parse_optional_str(data.get("outcome")),
        created_at=parse_datetime(data.get("created_at")),
        started_at=parse_datetime(data.get("started_at")),
        finished_at=parse_datetime(data.get("finished_at")),
        duration_s=_parse_optional_float(data.get("duration_s")),
        error=_parse_optional_str(data.get("error")),
        steps=steps,
        metrics=metrics,
        cost_usd=cost_usd,
        trace=trace,
    )


def get_job_trace(job_id: str) -> dict[str, Any] | None:
    """Fetch the optional provider trace payload for a job, returning None if unavailable."""
    base_url, headers = _base_url_and_headers()
    encoded_id = quote(job_id, safe="")
    try:
        with httpx.Client(timeout=_POLL_TIMEOUT, follow_redirects=False) as client:
            resp = client.get(f"{base_url}/v1/jobs/{encoded_id}/trace", headers=headers)
    except httpx.HTTPError as exc:
        logger.warning(
            "Geolocation assist provider trace fetch failed for %s: %s",
            scrub_log(job_id),
            scrub_log(str(exc)),
        )
        return None
    if resp.status_code == 404 or not (200 <= resp.status_code < 300):
        return None
    try:
        data = resp.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def get_job_result(job_id: str) -> ProviderJobResult:
    base_url, headers = _base_url_and_headers()
    encoded_id = quote(job_id, safe="")
    try:
        with httpx.Client(timeout=_RESULT_TIMEOUT, follow_redirects=False) as client:
            resp = client.get(f"{base_url}/v1/jobs/{encoded_id}/result", headers=headers)
    except httpx.HTTPError as exc:
        logger.warning(
            "Geolocation assist provider result fetch failed for %s: %s",
            scrub_log(job_id),
            scrub_log(str(exc)),
        )
        raise AssistProviderError("Could not fetch geolocation assist result.") from exc

    _raise_for_provider_status(resp, action="result fetch")
    header_outcome = (resp.headers.get("x-assist-outcome") or "").strip().lower()
    content_type = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()

    if (
        content_type
        in (
            "application/zip",
            "application/x-zip-compressed",
        )
        or header_outcome == "place"
    ):
        outcome = (
            header_outcome
            if header_outcome in ("place", "area", "multiple_locations", "none")
            else "place"
        )
        return ProviderJobResult(outcome=outcome, raw_bytes=resp.content, json_body=None)

    data = _decode_json_object(resp, action="result fetch")
    outcome = _parse_optional_str(data.get("outcome")) or header_outcome
    if outcome not in ("area", "multiple_locations", "none"):
        raise AssistProviderError("Geolocation assist provider returned an unknown result outcome.")
    return ProviderJobResult(outcome=outcome, raw_bytes=None, json_body=data)


def cancel_job(job_id: str) -> ProviderCancelResponse:
    base_url, headers = _base_url_and_headers()
    encoded_id = quote(job_id, safe="")
    try:
        with httpx.Client(timeout=_POLL_TIMEOUT, follow_redirects=False) as client:
            resp = client.delete(f"{base_url}/v1/jobs/{encoded_id}", headers=headers)
    except httpx.HTTPError as exc:
        logger.warning(
            "Geolocation assist provider cancel failed for %s: %s",
            scrub_log(job_id),
            scrub_log(str(exc)),
        )
        raise AssistProviderError("Could not cancel geolocation assist job.") from exc

    _raise_for_provider_status(resp, action="cancellation")
    data = _decode_json_object(resp, action="cancellation")
    cost_usd = _parse_optional_float(data.get("cost_usd"))
    if cost_usd is None and isinstance(data.get("trace"), dict):
        cost_usd = _parse_optional_float(data["trace"].get("cost_usd"))
    return ProviderCancelResponse(
        job_id=_parse_optional_str(data.get("job_id")) or job_id,
        status=_parse_optional_str(data.get("status")) or "cancelled",
        cost_usd=cost_usd,
    )
