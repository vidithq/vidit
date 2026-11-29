"""OSA 0.5.0 JSON and ``.osa.zip`` package validation, reading, and assembly."""

from __future__ import annotations

import hashlib
import io
import json
import posixpath
import re
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import osa

from app.schemas.osa import OSA_SHA256_PATTERN
from app.services.storage import safe_storage_extension

from .errors import InvalidOsaArchiveError, InvalidOsaDocumentError, OsaArchiveTooLargeError

MAX_OSA_JSON_BYTES = 10 * 1024 * 1024
MAX_OSA_ZIP_BYTES = 100 * 1024 * 1024
MAX_OSA_ZIP_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_OSA_ZIP_FILES = 500
_MAX_ZIP_COMPRESSION_RATIO = 100
_MIN_RATIO_CHECK_BYTES = 1024 * 1024
_ZIP_MAGIC = b"PK\x03\x04"


@dataclass(frozen=True)
class ParsedOsaInput:
    """Validated OSA 0.5.0 document and any verified file bytes bundled under ``files/``."""

    document: dict[str, Any]
    files: dict[str, bytes]


def _format_validation_error(err: osa.ValidationError) -> dict[str, Any]:
    return {
        "code": str(err.validator),
        "path": [str(part) for part in err.path],
        "message": err.message,
    }


def validate_osa_document(document: Any) -> dict[str, Any]:
    """Validate ``document`` against OSA 0.5.0 and raise :class:`InvalidOsaDocumentError`."""
    errors = [_format_validation_error(err) for err in osa.iter_errors(document)]
    if errors:
        raise InvalidOsaDocumentError(errors[0]["message"], errors=errors)
    if not isinstance(document, dict):
        raise InvalidOsaDocumentError("OSA document must be a JSON object")
    return document


def read_osa_json_bytes(raw: bytes) -> ParsedOsaInput:
    """Parse and strictly validate a raw UTF-8 OSA 0.5.0 JSON document."""
    if len(raw) > MAX_OSA_JSON_BYTES:
        raise OsaArchiveTooLargeError(
            f"OSA JSON document exceeds the {MAX_OSA_JSON_BYTES} byte limit"
        )
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidOsaDocumentError(f"Malformed JSON document: {exc}") from exc
    return ParsedOsaInput(document=validate_osa_document(document), files={})


def _check_entry_name(name: str) -> None:
    if not name or name.startswith(("/", "\\")) or "\\" in name:
        raise InvalidOsaArchiveError(f"Unsafe archive entry path: {name!r}")
    if re.match(r"^[A-Za-z]:", name):
        raise InvalidOsaArchiveError(f"Unsafe archive entry path: {name!r}")
    parts = name.split("/")
    if ".." in parts:
        raise InvalidOsaArchiveError(f"Archive entry traverses parent directory: {name!r}")
    normalized = posixpath.normpath(name)
    if normalized.startswith("..") or normalized.startswith("/"):
        raise InvalidOsaArchiveError(f"Unsafe archive entry path: {name!r}")


def _check_zip_safety(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    infos = archive.infolist()
    if len(infos) > MAX_OSA_ZIP_FILES:
        raise InvalidOsaArchiveError(
            f"Archive contains {len(infos)} entries (max {MAX_OSA_ZIP_FILES})"
        )
    total_uncompressed = 0
    file_infos: list[zipfile.ZipInfo] = []
    for info in infos:
        _check_entry_name(info.filename)
        mode = (info.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            raise InvalidOsaArchiveError(f"Symbolic links are not allowed: {info.filename!r}")
        if info.is_dir():
            continue
        if info.file_size < 0:
            raise InvalidOsaArchiveError(f"Invalid file size in archive: {info.filename!r}")
        if info.filename == osa.PACKAGE_DOCUMENT and info.file_size > MAX_OSA_JSON_BYTES:
            raise OsaArchiveTooLargeError(
                f"{osa.PACKAGE_DOCUMENT} exceeds the {MAX_OSA_JSON_BYTES} byte limit"
            )
        if (
            info.file_size >= _MIN_RATIO_CHECK_BYTES
            and info.compress_size > 0
            and (info.file_size / info.compress_size) > _MAX_ZIP_COMPRESSION_RATIO
        ):
            raise InvalidOsaArchiveError(
                f"Archive entry {info.filename!r} exceeds the compression ratio guard"
            )
        total_uncompressed += info.file_size
        if total_uncompressed > MAX_OSA_ZIP_UNCOMPRESSED_BYTES:
            raise OsaArchiveTooLargeError(
                f"Archive uncompressed size exceeds {MAX_OSA_ZIP_UNCOMPRESSED_BYTES} bytes"
            )
        file_infos.append(info)
    return file_infos


def read_osa_zip_bytes(raw: bytes) -> ParsedOsaInput:
    """Safety-check, validate via ``osa.read_package``, and extract a ``.osa.zip`` archive."""
    if len(raw) > MAX_OSA_ZIP_BYTES:
        raise OsaArchiveTooLargeError(f"OSA archive exceeds the {MAX_OSA_ZIP_BYTES} byte limit")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            file_infos = _check_zip_safety(archive)
    except (InvalidOsaArchiveError, OsaArchiveTooLargeError):
        raise
    except zipfile.BadZipFile as exc:
        raise InvalidOsaArchiveError("Invalid ZIP archive") from exc

    try:
        document = osa.read_package(io.BytesIO(raw))
    except osa.ValidationError as exc:
        # Collect every schema/check error when document.osa.json itself failed validation.
        errors = [_format_validation_error(exc)]
        if not str(exc.validator).startswith("osa_package_"):
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                    parsed_doc = json.loads(archive.read(osa.PACKAGE_DOCUMENT))
                all_errors = [_format_validation_error(e) for e in osa.iter_errors(parsed_doc)]
                if all_errors:
                    errors = all_errors
            except Exception:  # noqa: BLE001
                pass
        raise InvalidOsaDocumentError(errors[0]["message"], errors=errors) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidOsaDocumentError(f"Malformed {osa.PACKAGE_DOCUMENT}: {exc}") from exc
    except zipfile.BadZipFile as exc:
        raise InvalidOsaArchiveError("Invalid ZIP archive") from exc

    files: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for info in file_infos:
            if info.filename == osa.PACKAGE_DOCUMENT:
                continue
            digest = info.filename.removeprefix("files/").split(".", 1)[0]
            if OSA_SHA256_PATTERN.fullmatch(digest):
                files[digest] = archive.read(info)
    return ParsedOsaInput(document=document, files=files)


def is_zip_payload(
    raw: bytes, *, filename: str | None = None, content_type: str | None = None
) -> bool:
    """Determine whether an uploaded payload is a ``.osa.zip`` archive rather than JSON."""
    if content_type:
        ct = content_type.split(";", 1)[0].strip().lower()
        if ct in ("application/zip", "application/x-zip-compressed"):
            return True
        if ct == "application/json":
            return False
    if filename and filename.lower().endswith(".zip"):
        return True
    return raw.startswith(_ZIP_MAGIC)


def build_osa_zip(
    document: Mapping[str, Any],
    media_bytes: Mapping[str, tuple[bytes, str]],
) -> bytes:
    """Package a validated OSA 0.5.0 document and verified media blobs into a ``.osa.zip``.

    ``media_bytes`` maps expected lowercase hex ``sha256`` to ``(data, mime)``. Entries whose
    bytes do not match their declared digest are omitted so the package stays valid.
    """
    buf = io.BytesIO()
    doc_bytes = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    with zipfile.ZipFile(buf, mode="w") as archive:
        archive.writestr(
            osa.PACKAGE_DOCUMENT,
            doc_bytes,
            compress_type=zipfile.ZIP_DEFLATED,
        )
        for sha256, (data, mime) in sorted(media_bytes.items()):
            if hashlib.sha256(data).hexdigest() != sha256:
                continue
            ext = safe_storage_extension(mime)
            archive.writestr(
                f"files/{sha256}{ext}",
                data,
                compress_type=zipfile.ZIP_STORED,
            )
    return buf.getvalue()
