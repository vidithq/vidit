"""OSA 0.5.0 JSON and ``.osa.zip`` package validation, reading, and assembly."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import posixpath
import re
import tempfile
import zipfile
import zlib
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import osa

from app.schemas.osa import OSA_SHA256_PATTERN
from app.services.storage import safe_storage_extension

from .errors import InvalidOsaArchiveError, InvalidOsaDocumentError, OsaArchiveTooLargeError

logger = logging.getLogger(__name__)

MAX_OSA_JSON_BYTES = 10 * 1024 * 1024
MAX_OSA_ZIP_BYTES = 100 * 1024 * 1024
MAX_OSA_ZIP_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_OSA_EXPORT_MEDIA_BYTES = 500 * 1024 * 1024
MAX_OSA_ZIP_FILES = 500
_MAX_ZIP_COMPRESSION_RATIO = 100
_MIN_RATIO_CHECK_BYTES = 1024 * 1024
_ZIP_CHUNK_BYTES = 64 * 1024
_ZIP_MAGIC = b"PK\x03\x04"


class MediaStreamError(Exception):
    """Raised by a media chunk iterator when a stored blob cannot be read."""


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


def _check_compression_ratio(info: zipfile.ZipInfo, size: int) -> None:
    if size >= _MIN_RATIO_CHECK_BYTES and (
        info.compress_size <= 0 or (size / info.compress_size) > _MAX_ZIP_COMPRESSION_RATIO
    ):
        raise InvalidOsaArchiveError(
            f"Archive entry {info.filename!r} exceeds the compression ratio guard"
        )


def _check_zip_safety(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    infos = archive.infolist()
    if len(infos) > MAX_OSA_ZIP_FILES:
        raise InvalidOsaArchiveError(
            f"Archive contains {len(infos)} entries (max {MAX_OSA_ZIP_FILES})"
        )
    total_uncompressed = 0
    seen_names: set[str] = set()
    file_infos: list[zipfile.ZipInfo] = []
    for info in infos:
        _check_entry_name(info.filename)
        mode = (info.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            raise InvalidOsaArchiveError(f"Symbolic links are not allowed: {info.filename!r}")
        if info.is_dir():
            continue
        if info.filename in seen_names:
            raise InvalidOsaArchiveError(f"Duplicate archive entry: {info.filename!r}")
        seen_names.add(info.filename)
        if info.file_size < 0:
            raise InvalidOsaArchiveError(f"Invalid file size in archive: {info.filename!r}")
        if info.filename == osa.PACKAGE_DOCUMENT and info.file_size > MAX_OSA_JSON_BYTES:
            raise OsaArchiveTooLargeError(
                f"{osa.PACKAGE_DOCUMENT} exceeds the {MAX_OSA_JSON_BYTES} byte limit"
            )
        _check_compression_ratio(info, info.file_size)
        total_uncompressed += info.file_size
        if total_uncompressed > MAX_OSA_ZIP_UNCOMPRESSED_BYTES:
            raise OsaArchiveTooLargeError(
                f"Archive uncompressed size exceeds {MAX_OSA_ZIP_UNCOMPRESSED_BYTES} bytes"
            )
        file_infos.append(info)
    return file_infos


def _read_member_bounded(
    archive: zipfile.ZipFile,
    info: zipfile.ZipInfo,
    *,
    running_total: int,
) -> bytes:
    """Read one archive member in chunks, enforcing caps on actual decompressed bytes."""
    chunks: list[bytes] = []
    actual_size = 0
    with archive.open(info) as src:
        while chunk := src.read(_ZIP_CHUNK_BYTES):
            actual_size += len(chunk)
            if info.filename == osa.PACKAGE_DOCUMENT and actual_size > MAX_OSA_JSON_BYTES:
                raise OsaArchiveTooLargeError(
                    f"{osa.PACKAGE_DOCUMENT} exceeds the {MAX_OSA_JSON_BYTES} byte limit"
                )
            if running_total + actual_size > MAX_OSA_ZIP_UNCOMPRESSED_BYTES:
                raise OsaArchiveTooLargeError(
                    f"Archive uncompressed size exceeds {MAX_OSA_ZIP_UNCOMPRESSED_BYTES} bytes"
                )
            _check_compression_ratio(info, actual_size)
            chunks.append(chunk)
    return b"".join(chunks)


def read_osa_zip_bytes(raw: bytes) -> ParsedOsaInput:
    """Safety-check, validate against OSA 0.5.0 package rules, and extract a ``.osa.zip``."""
    if len(raw) > MAX_OSA_ZIP_BYTES:
        raise OsaArchiveTooLargeError(f"OSA archive exceeds the {MAX_OSA_ZIP_BYTES} byte limit")
    members: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            file_infos = _check_zip_safety(archive)
            total_actual = 0
            for info in file_infos:
                data = _read_member_bounded(archive, info, running_total=total_actual)
                total_actual += len(data)
                members[info.filename] = data
    except (InvalidOsaArchiveError, OsaArchiveTooLargeError):
        raise
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
        raise InvalidOsaArchiveError("Invalid ZIP archive") from exc

    doc_bytes = members.get(osa.PACKAGE_DOCUMENT)
    if doc_bytes is None:
        msg = f"The package holds no {osa.PACKAGE_DOCUMENT}"
        raise InvalidOsaDocumentError(
            msg, errors=[{"code": "osa_package_document", "path": [], "message": msg}]
        )
    try:
        parsed_doc = json.loads(doc_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidOsaDocumentError(f"Malformed {osa.PACKAGE_DOCUMENT}: {exc}") from exc

    document = validate_osa_document(parsed_doc)
    named = {
        media["sha256"]
        for media in [source.get("media") for source in document["sources"]]
        + [
            image
            for event in document["events"]
            for image in event.get("proof", {}).get("media", [])
        ]
        if media
    }
    files: dict[str, bytes] = {}
    for name, data in members.items():
        if name == osa.PACKAGE_DOCUMENT:
            continue
        digest = name.removeprefix("files/").split(".", 1)[0] if name.startswith("files/") else ""
        if digest not in named:
            msg = f"The document names no file {name}"
            raise InvalidOsaDocumentError(
                msg, errors=[{"code": "osa_package_unnamed", "path": [], "message": msg}]
            )
        if digest in files:
            msg = f"The package holds the digest {digest} twice"
            raise InvalidOsaDocumentError(
                msg, errors=[{"code": "osa_package_duplicate", "path": [], "message": msg}]
            )
        if hashlib.sha256(data).hexdigest() != digest:
            msg = f"The bytes of {name} do not match its digest"
            raise InvalidOsaDocumentError(
                msg, errors=[{"code": "osa_package_digest", "path": [], "message": msg}]
            )
        if OSA_SHA256_PATTERN.fullmatch(digest):
            files[digest] = data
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


def _append_streamed_media_entry(
    archive: zipfile.ZipFile,
    *,
    sha256: str,
    mime: str,
    open_chunks: Callable[[], Iterator[bytes]],
    running_total: int,
    max_media_bytes: int,
) -> int:
    """Verify one media blob's digest through a temporary spool file, then stream it into ``archive``."""
    hasher = hashlib.sha256()
    item_size = 0
    with tempfile.TemporaryFile() as spool:
        chunks: Iterator[bytes] | None = None
        try:
            chunks = open_chunks()
            for chunk in chunks:
                if not chunk:
                    continue
                item_size += len(chunk)
                if running_total + item_size > max_media_bytes:
                    raise OsaArchiveTooLargeError(
                        f"OSA archive media exceeds the {max_media_bytes} byte limit"
                    )
                hasher.update(chunk)
                spool.write(chunk)
        except MediaStreamError:
            return running_total
        finally:
            close = getattr(chunks, "close", None)
            if close is not None:
                close()

        if hasher.hexdigest() != sha256:
            logger.warning("Skipping media %s during OSA zip export: sha256 mismatch", sha256)
            return running_total

        ext = safe_storage_extension(mime)
        info = zipfile.ZipInfo(f"files/{sha256}{ext}")
        info.external_attr = 0o600 << 16
        spool.seek(0)
        with archive.open(info, mode="w", force_zip64=item_size >= zipfile.ZIP64_LIMIT) as dest:
            while chunk := spool.read(_ZIP_CHUNK_BYTES):
                dest.write(chunk)
    return running_total + item_size


def write_osa_zip_to_temp_file(
    document: Mapping[str, Any],
    media_streams: Mapping[str, tuple[Callable[[], Iterator[bytes]], str]],
    *,
    max_media_bytes: int = MAX_OSA_EXPORT_MEDIA_BYTES,
) -> Path:
    """Stream an OSA 0.5.0 document and verified media blobs into a temporary ``.osa.zip`` on disk.

    Each media stream is verified and copied in fixed-size chunks so large exports never buffer
    full media payloads in memory. The caller owns unlinking the returned path; any failure while
    building removes the temporary file before re-raising.
    """
    doc_bytes = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".osa.zip", delete=False) as tmp:
            tmp_path = Path(tmp.name)
            with zipfile.ZipFile(tmp, mode="w", compression=zipfile.ZIP_STORED) as archive:
                archive.writestr(
                    osa.PACKAGE_DOCUMENT,
                    doc_bytes,
                    compress_type=zipfile.ZIP_DEFLATED,
                )
                total_media_bytes = 0
                for sha256, (open_chunks, mime) in sorted(media_streams.items()):
                    total_media_bytes = _append_streamed_media_entry(
                        archive,
                        sha256=sha256,
                        mime=mime,
                        open_chunks=open_chunks,
                        running_total=total_media_bytes,
                        max_media_bytes=max_media_bytes,
                    )
    except BaseException:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
    return tmp_path
