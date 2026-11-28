"""OSA 0.3.0 export and import routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query, Request, Response
from starlette.datastructures import UploadFile

from app.dependencies import DB, CurrentUser, OptionalUser
from app.ratelimit import authenticated_read_quota, limiter
from app.routers._filters import Filters
from app.schemas.osa import OsaImportResult
from app.services import osa as osa_service
from app.services.osa import (
    MAX_OSA_JSON_BYTES,
    MAX_OSA_ZIP_BYTES,
    ExportPayload,
    InvalidOsaDocumentError,
    OsaArchiveTooLargeError,
    OsaExportFormat,
    UnsupportedOsaMediaTypeError,
)

router = APIRouter()


def _export_response(payload: ExportPayload) -> Response:
    return Response(
        content=payload.content,
        media_type=payload.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{payload.filename}"',
        },
    )


@router.get("/events/osa")
@authenticated_read_quota
@limiter.limit("30/minute")
def export_events_osa(
    request: Request,
    filters: Filters,
    db: DB,
    current_user: OptionalUser,
    format: OsaExportFormat = Query("json"),
    status: list[str] | None = Query(None),
    bbox: str | None = Query(None),
    ids: list[uuid.UUID] | None = Query(None),
    q: str | None = Query(None, max_length=200),
    conflict_id: list[uuid.UUID] | None = Query(None),
) -> Response:
    """Export matching events as an OSA 0.3.0 JSON document or ``.osa.zip`` package."""
    payload = osa_service.export_filtered_events(
        db,
        filters=filters,
        status=status,
        bbox=bbox,
        ids=ids,
        q=q,
        conflict_id=conflict_id,
        viewer=current_user,
        fmt=format,
    )
    return _export_response(payload)


@router.get("/events/{event_id}/osa")
@authenticated_read_quota
@limiter.limit("60/minute")
def export_event_osa(
    request: Request,
    event_id: uuid.UUID,
    db: DB,
    current_user: OptionalUser,
    format: OsaExportFormat = Query("json"),
) -> Response:
    """Export one event as an OSA 0.3.0 JSON document or ``.osa.zip`` package."""
    payload = osa_service.export_single_event(
        db,
        event_id=event_id,
        viewer=current_user,
        fmt=format,
    )
    if payload is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return _export_response(payload)


@router.get("/cases/{case_id}/osa")
@authenticated_read_quota
@limiter.limit("30/minute")
def export_case_osa(
    request: Request,
    case_id: uuid.UUID,
    db: DB,
    current_user: OptionalUser,
    format: OsaExportFormat = Query("json"),
) -> Response:
    """Export one case, its events, and its collected sources as OSA 0.3.0 JSON or ZIP."""
    payload = osa_service.export_single_case(
        db,
        case_id=case_id,
        viewer=current_user,
        fmt=format,
    )
    return _export_response(payload)


async def _read_upload_bounded(upload: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while chunk := await upload.read(1024 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise OsaArchiveTooLargeError(f"Uploaded file exceeds the {max_bytes} byte limit")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/osa/import", response_model=OsaImportResult)
@limiter.limit("10/minute")
async def import_osa(
    request: Request,
    db: DB,
    current_user: CurrentUser,
    conflict_id: uuid.UUID | None = Query(
        None,
        description="Optional conflict UUID attached to imported events.",
    ),
) -> OsaImportResult:
    """Import an OSA 0.3.0 JSON document or ``.osa.zip`` package into your account."""
    content_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    resolved_conflict_id = conflict_id

    if content_type == "application/json":
        raw = await request.body()
        parsed = osa_service.read_osa_json_bytes(raw)
    elif content_type in ("application/zip", "application/x-zip-compressed"):
        raw = await request.body()
        parsed = osa_service.read_osa_zip_bytes(raw)
    elif content_type == "multipart/form-data":
        form = await request.form()
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise InvalidOsaDocumentError("Multipart upload must include a 'file' part")
        if resolved_conflict_id is None:
            raw_conflict = form.get("conflict_id")
            if isinstance(raw_conflict, str) and raw_conflict.strip():
                try:
                    resolved_conflict_id = uuid.UUID(raw_conflict.strip())
                except ValueError as exc:
                    raise InvalidOsaDocumentError("conflict_id must be a valid UUID") from exc
        try:
            raw = await _read_upload_bounded(upload, MAX_OSA_ZIP_BYTES)
        finally:
            await upload.close()
        if osa_service.is_zip_payload(
            raw, filename=upload.filename, content_type=upload.content_type
        ):
            parsed = osa_service.read_osa_zip_bytes(raw)
        else:
            if len(raw) > MAX_OSA_JSON_BYTES:
                raise OsaArchiveTooLargeError(
                    f"OSA JSON document exceeds the {MAX_OSA_JSON_BYTES} byte limit"
                )
            parsed = osa_service.read_osa_json_bytes(raw)
    else:
        raise UnsupportedOsaMediaTypeError(
            "Send application/json, application/zip, or multipart/form-data with a file part."
        )

    return await osa_service.import_osa_payload(
        db,
        parsed=parsed,
        current_user=current_user,
        conflict_id=resolved_conflict_id,
    )
