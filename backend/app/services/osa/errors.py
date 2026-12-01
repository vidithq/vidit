"""Typed errors for OSA 0.5.0 export and import."""

from __future__ import annotations

from typing import Any

from app.errors import CodedError


class OsaError(CodedError):
    code: str = "osa_error"
    status_code = 400


class EventNotExportableError(OsaError):
    code = "event_not_exportable"
    status_code = 422


class SourceNotExportableError(OsaError):
    code = "source_not_exportable"
    status_code = 422


class NoExportableEventsError(OsaError):
    code = "no_exportable_events"
    status_code = 422


class InvalidOsaDocumentError(OsaError):
    code = "invalid_osa_document"
    status_code = 422

    def __init__(self, message: str, *, errors: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or []


class InvalidOsaArchiveError(OsaError):
    code = "invalid_osa_archive"
    status_code = 422


class OsaArchiveTooLargeError(OsaError):
    code = "osa_archive_too_large"
    status_code = 413


class OsaExportTooLargeError(OsaError):
    code = "osa_export_too_large"
    status_code = 413


class UnsupportedOsaMediaTypeError(OsaError):
    code = "unsupported_osa_media_type"
    status_code = 415


class OsaConflictNotFoundError(OsaError):
    code = "conflict_not_found"
    status_code = 404


class OsaSourceNotFoundError(OsaError):
    code = "osa_source_not_found"
    status_code = 404


class OsaImportConflictError(OsaError):
    code = "osa_import_conflict"
    status_code = 409
