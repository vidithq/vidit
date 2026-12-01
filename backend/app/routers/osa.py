"""OSA 0.5.0 export and import routes."""

from __future__ import annotations

import uuid
from collections.abc import Generator
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile
from starlette.types import Receive, Scope, Send

from app.dependencies import DB, CurrentUser, OptionalUser
from app.errors import EventNotFoundError
from app.ratelimit import authenticated_read_quota, limiter
from app.routers._filters import FiltersWithStatus
from app.schemas.osa import OsaImportResult
from app.services import osa as osa_service
from app.services.osa import (
    MAX_OSA_JSON_BYTES,
    MAX_OSA_ZIP_BYTES,
    ExportPayload,
    InvalidOsaDocumentError,
    OsaArchiveTooLargeError,
    OsaExportFormat,
    OsaSourceNotFoundError,
    UnsupportedOsaMediaTypeError,
)

router = APIRouter()


class _ClosingStreamingResponse(StreamingResponse):
    """Close the export generator however the response ends, so a client disconnect stops storage reads."""

    def __init__(self, chunks: Generator[bytes, None, None], **kwargs: Any) -> None:
        super().__init__(chunks, **kwargs)
        self._chunks = chunks

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._chunks.close()


def _export_response(payload: ExportPayload, db: Session) -> Response:
    headers = {
        "Content-Disposition": f'attachment; filename="{payload.filename}"',
    }
    if payload.chunks is not None:
        # A ``yield`` dependency exits only after the whole body is sent: close the session now so
        # a long download holds no connection, transaction or table lock. The chunks need no ORM
        # state, and ``get_db`` closing it again later is a no-op.
        db.close()
        return _ClosingStreamingResponse(
            payload.chunks,
            media_type=payload.media_type,
            headers=headers,
        )
    assert payload.content is not None
    return Response(
        content=payload.content,
        media_type=payload.media_type,
        headers=headers,
    )


@router.get("/events/osa")
@authenticated_read_quota
@limiter.limit("30/minute")
def export_events_osa(
    request: Request,
    filters: FiltersWithStatus,
    db: DB,
    current_user: OptionalUser,
    format: OsaExportFormat = Query("json"),
    bbox: str | None = Query(None),
    ids: list[uuid.UUID] | None = Query(None),
    q: str | None = Query(None, max_length=200),
    conflict_id: list[uuid.UUID] | None = Query(None),
) -> Response:
    """Export matching events as an OSA 0.5.0 JSON document or ``.osa.zip`` package."""
    payload = osa_service.export_filtered_events(
        db,
        filters=filters,
        bbox=bbox,
        ids=ids,
        q=q,
        conflict_id=conflict_id,
        viewer=current_user,
        fmt=format,
    )
    return _export_response(payload, db)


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
    """Export one event as an OSA 0.5.0 JSON document or ``.osa.zip`` package."""
    payload = osa_service.export_single_event(
        db,
        event_id=event_id,
        viewer=current_user,
        fmt=format,
    )
    if payload is None:
        raise EventNotFoundError("Event not found")
    return _export_response(payload, db)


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
    """Export one case, its events, and its collected sources as OSA 0.5.0 JSON or ZIP."""
    payload = osa_service.export_single_case(
        db,
        case_id=case_id,
        viewer=current_user,
        fmt=format,
    )
    return _export_response(payload, db)


@router.get("/sources/{source_id}/osa")
@authenticated_read_quota
@limiter.limit("60/minute")
def export_source_osa(
    request: Request,
    source_id: uuid.UUID,
    db: DB,
    current_user: OptionalUser,
    format: OsaExportFormat = Query("json"),
) -> Response:
    """Export one source as an OSA 0.5.0 JSON document or ``.osa.zip`` package."""
    payload = osa_service.export_source_osa(
        db,
        source_id=source_id,
        viewer=current_user,
        fmt=format,
    )
    if payload is None:
        raise OsaSourceNotFoundError("Source not found")
    return _export_response(payload, db)


@dataclass(frozen=True)
class _RawOsaImport:
    content_type: str
    raw: bytes | None
    filename: str | None = None
    upload_content_type: str | None = None
    form_conflict_id: str | None = None
    missing_file_part: bool = False


async def _read_upload_bounded(upload: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while chunk := await upload.read(1024 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise OsaArchiveTooLargeError(f"Uploaded file exceeds the {max_bytes} byte limit")
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_raw_osa_import(request: Request) -> _RawOsaImport:
    """Read raw body or multipart upload off the event loop before the sync DB handler runs."""
    content_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if content_type in ("application/json", "application/zip", "application/x-zip-compressed"):
        return _RawOsaImport(content_type=content_type, raw=await request.body())
    if content_type == "multipart/form-data":
        form = await request.form()
        try:
            upload = form.get("file")
            raw_conflict = form.get("conflict_id")
            form_conflict_id = raw_conflict.strip() if isinstance(raw_conflict, str) else None
            if not isinstance(upload, UploadFile):
                return _RawOsaImport(
                    content_type=content_type,
                    raw=None,
                    form_conflict_id=form_conflict_id,
                    missing_file_part=True,
                )
            raw = await _read_upload_bounded(upload, MAX_OSA_ZIP_BYTES)
            return _RawOsaImport(
                content_type=content_type,
                raw=raw,
                filename=upload.filename,
                upload_content_type=upload.content_type,
                form_conflict_id=form_conflict_id,
            )
        finally:
            await form.close()
    return _RawOsaImport(content_type=content_type, raw=None)


# Plain ``def`` so DB work stays in FastAPI's threadpool.
@router.post("/osa/import", response_model=OsaImportResult)
@limiter.limit("10/minute")
def import_osa(
    request: Request,
    db: DB,
    current_user: CurrentUser,
    payload: Annotated[_RawOsaImport, Depends(_read_raw_osa_import)],
    conflict_id: uuid.UUID | None = Query(
        None,
        description="Optional conflict UUID attached to imported events.",
    ),
) -> OsaImportResult:
    """Import an OSA 0.5.0 JSON document or ``.osa.zip`` package into your account."""
    resolved_conflict_id = conflict_id

    if payload.content_type == "application/json":
        assert payload.raw is not None
        parsed = osa_service.read_osa_json_bytes(payload.raw)
    elif payload.content_type in ("application/zip", "application/x-zip-compressed"):
        assert payload.raw is not None
        parsed = osa_service.read_osa_zip_bytes(payload.raw)
    elif payload.content_type == "multipart/form-data":
        if payload.missing_file_part or payload.raw is None:
            raise InvalidOsaDocumentError("Multipart upload must include a 'file' part")
        if resolved_conflict_id is None and payload.form_conflict_id:
            try:
                resolved_conflict_id = uuid.UUID(payload.form_conflict_id)
            except ValueError as exc:
                raise InvalidOsaDocumentError("conflict_id must be a valid UUID") from exc
        if osa_service.is_zip_payload(
            payload.raw, filename=payload.filename, content_type=payload.upload_content_type
        ):
            parsed = osa_service.read_osa_zip_bytes(payload.raw)
        else:
            if len(payload.raw) > MAX_OSA_JSON_BYTES:
                raise OsaArchiveTooLargeError(
                    f"OSA JSON document exceeds the {MAX_OSA_JSON_BYTES} byte limit"
                )
            parsed = osa_service.read_osa_json_bytes(payload.raw)
    else:
        raise UnsupportedOsaMediaTypeError(
            "Send application/json, application/zip, or multipart/form-data with a file part."
        )

    return osa_service.import_osa_payload(
        db,
        parsed=parsed,
        current_user=current_user,
        conflict_id=resolved_conflict_id,
    )
