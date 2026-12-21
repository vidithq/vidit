"""Optional external geolocation assist routes."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import ValidationError
from starlette.datastructures import UploadFile

from app.dependencies import DB, CurrentUser, OptionalUser
from app.errors import AssistInvalidInputError
from app.ratelimit import authenticated_read_quota, limiter
from app.schemas import USERNAME_PATTERN
from app.schemas.assist import (
    AssistConfigRead,
    AssistDraftCreateRead,
    AssistRunCreate,
    AssistRunListItem,
    AssistRunRead,
    AssistShotsRead,
    AssistShotsRequest,
)
from app.services import assist as assist_service
from app.services.osa import MAX_OSA_ZIP_BYTES, OsaArchiveTooLargeError

router = APIRouter()

_CREATE_RUN_OPENAPI_EXTRA: dict[str, Any] = {
    "requestBody": {
        "required": True,
        "content": {
            "application/json": {
                "schema": {"$ref": "#/components/schemas/AssistRunCreate"},
            },
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "properties": {
                        "request": {
                            "type": "string",
                            "description": "JSON-encoded AssistRunCreate payload.",
                        },
                        "file": {
                            "type": "string",
                            "format": "binary",
                            "description": "OSA 0.5.0 .osa.zip archive or .osa.json document.",
                        },
                    },
                    "required": ["request"],
                }
            },
        },
    }
}


@dataclass(frozen=True)
class _RawAssistRunInput:
    content_type: str
    raw_json: bytes | None = None
    form_fields: dict[str, str] | None = None
    file_bytes: bytes | None = None
    file_name: str | None = None
    file_content_type: str | None = None


async def _read_upload_bounded(upload: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while chunk := await upload.read(1024 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise OsaArchiveTooLargeError(f"Uploaded file exceeds the {max_bytes} byte limit")
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_assist_run_input(request: Request) -> _RawAssistRunInput:
    """Read raw JSON or multipart form off the event loop before the sync DB handler runs."""
    content_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if content_type == "application/json":
        return _RawAssistRunInput(content_type=content_type, raw_json=await request.body())
    if content_type == "multipart/form-data":
        form = await request.form()
        try:
            fields: dict[str, str] = {}
            file_bytes: bytes | None = None
            file_name: str | None = None
            file_content_type: str | None = None
            for key, value in form.multi_items():
                if isinstance(value, UploadFile):
                    if key == "file" and file_bytes is None:
                        file_bytes = await _read_upload_bounded(value, MAX_OSA_ZIP_BYTES)
                        file_name = value.filename
                        file_content_type = value.content_type
                elif isinstance(value, str):
                    fields[key] = value
            return _RawAssistRunInput(
                content_type=content_type,
                form_fields=fields,
                file_bytes=file_bytes,
                file_name=file_name,
                file_content_type=file_content_type,
            )
        finally:
            await form.close()
    return _RawAssistRunInput(content_type=content_type)


def _parse_create_payload(raw: _RawAssistRunInput) -> AssistRunCreate:
    data: Any
    if raw.content_type == "application/json":
        if not raw.raw_json:
            raise AssistInvalidInputError("Request body is required.")
        try:
            data = json.loads(raw.raw_json.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AssistInvalidInputError(f"Malformed JSON request body: {exc}") from exc
    elif raw.content_type == "multipart/form-data":
        fields = raw.form_fields or {}
        if "request" in fields and fields["request"].strip():
            try:
                data = json.loads(fields["request"])
            except json.JSONDecodeError as exc:
                raise AssistInvalidInputError(f"Malformed JSON in 'request' field: {exc}") from exc
        else:
            parsed: dict[str, Any] = {}
            for key in (
                "mode",
                "source_kind",
                "source_url",
                "source_posted_at",
                "upload_id",
                "source_id",
                "retry_from_run_id",
                "title",
                "context",
            ):
                val = fields.get(key)
                if val is not None and val.strip() != "":
                    parsed[key] = val
            for json_key in (
                "search_area",
                "target",
                "clip_ranges",
                "additional_upload_ids",
                "additional_upload_urls",
            ):
                val = fields.get(json_key)
                if val is not None and val.strip() != "":
                    try:
                        parsed[json_key] = json.loads(val)
                    except json.JSONDecodeError as exc:
                        raise AssistInvalidInputError(
                            f"Malformed JSON in '{json_key}' field: {exc}"
                        ) from exc
            data = parsed
    else:
        raise AssistInvalidInputError(
            "Send application/json or multipart/form-data to create a geolocation assist run."
        )

    if not isinstance(data, dict):
        raise AssistInvalidInputError("Request payload must be a JSON object.")
    try:
        return AssistRunCreate.model_validate(data)
    except ValidationError as exc:
        first_msg = exc.errors()[0]["msg"] if exc.errors() else "Invalid geolocation assist input."
        raise AssistInvalidInputError(first_msg) from exc


@router.get("/config", response_model=AssistConfigRead)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_assist_config(
    request: Request,
    db: DB,
    current_user: OptionalUser,
) -> AssistConfigRead:
    """Return whether geolocation assist is enabled, available modes, and caller quota."""
    return assist_service.get_config(db, current_user)


@router.post("/shots", response_model=AssistShotsRead)
@limiter.limit("30/minute")
def detect_assist_shots(
    request: Request,
    body: AssistShotsRequest,
    db: DB,
    current_user: CurrentUser,
) -> AssistShotsRead:
    """Detect shots in a staged video upload or Vidit source via the assist provider."""
    return assist_service.detect_shots(db, user=current_user, payload=body)


# Plain ``def`` so DB work stays in FastAPI's threadpool.
@router.post(
    "/runs",
    response_model=AssistRunRead,
    status_code=status.HTTP_201_CREATED,
    openapi_extra=_CREATE_RUN_OPENAPI_EXTRA,
)
@limiter.limit("10/minute")
def create_assist_run(
    request: Request,
    db: DB,
    current_user: CurrentUser,
    raw_input: Annotated[_RawAssistRunInput, Depends(_read_assist_run_input)],
) -> AssistRunRead:
    """Submit a geolocation assist run from a staged link upload, OSA file, or Vidit source."""
    payload = _parse_create_payload(raw_input)
    return assist_service.create_run(
        db,
        user=current_user,
        payload=payload,
        osa_raw_bytes=raw_input.file_bytes,
        osa_filename=raw_input.file_name,
        osa_content_type=raw_input.file_content_type,
    )


@router.get("/runs", response_model=list[AssistRunListItem])
@authenticated_read_quota
@limiter.limit("120/minute")
def list_assist_runs(
    request: Request,
    db: DB,
    current_user: OptionalUser,
    author: str | None = Query(None, pattern=r"^$|" + USERNAME_PATTERN),
    limit: int = Query(20, ge=1, le=50),
    offset: int = Query(0, ge=0),
) -> list[AssistRunListItem]:
    """List geolocation assist runs, newest first, optionally filtered by author."""
    return assist_service.list_runs(
        db, viewer=current_user, username=author or None, limit=limit, offset=offset
    )


@router.get("/runs/{run_id}", response_model=AssistRunRead)
@authenticated_read_quota
@limiter.limit("120/minute")
def get_assist_run(
    request: Request,
    run_id: uuid.UUID,
    db: DB,
    current_user: OptionalUser,
) -> AssistRunRead:
    """Read one geolocation assist run, syncing active runs from the provider."""
    return assist_service.get_run(db, run_id=run_id, viewer=current_user)


@router.get("/runs/{run_id}/osa")
@authenticated_read_quota
@limiter.limit("60/minute")
def download_assist_run_osa(
    request: Request,
    run_id: uuid.UUID,
    db: DB,
    current_user: OptionalUser,
) -> Response:
    """Download the persisted OSA 0.5.0 archive produced by a succeeded place run."""
    data, filename = assist_service.get_run_osa_bytes(db, run_id=run_id, viewer=current_user)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/runs/{run_id}/retry-proof", response_model=AssistRunRead, status_code=201)
@limiter.limit("10/minute")
def retry_assist_proof(
    request: Request,
    run_id: uuid.UUID,
    db: DB,
    current_user: CurrentUser,
) -> AssistRunRead:
    """Retry visual proof for an unverified candidate using the original input and analysis."""
    return assist_service.retry_proof(db, user=current_user, run_id=run_id)


@router.post("/runs/{run_id}/draft", response_model=AssistDraftCreateRead)
@limiter.limit("30/minute")
def create_assist_run_draft(
    request: Request,
    run_id: uuid.UUID,
    db: DB,
    current_user: CurrentUser,
) -> AssistDraftCreateRead:
    """Create or return the private draft event for a succeeded place assist run."""
    return assist_service.create_draft_from_run(db, user=current_user, run_id=run_id)


@router.delete("/runs/{run_id}", response_model=AssistRunRead)
@limiter.limit("30/minute")
def cancel_assist_run(
    request: Request,
    run_id: uuid.UUID,
    db: DB,
    current_user: CurrentUser,
) -> AssistRunRead:
    """Cancel a queued or running geolocation assist run owned by the caller."""
    return assist_service.cancel_run(db, user=current_user, run_id=run_id)
