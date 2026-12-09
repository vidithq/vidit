import hashlib
import logging
import os
import shutil
import tempfile
import unicodedata
from collections.abc import Callable, Iterator
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import BinaryIO, NamedTuple, Protocol
from uuid import UUID, uuid4

import boto3
from botocore.exceptions import ClientError
from fastapi import UploadFile

from app.config import settings
from app.core.constants import (
    ALLOWED_IMAGE_TYPES,
    ALLOWED_VIDEO_TYPES,
    GIF_CONTENT_TYPE,
    GIF_FRAME_CONTENT_TYPE,
)

logger = logging.getLogger(__name__)


class UploadResult(NamedTuple):
    """``sha256`` is stored on the ``Media`` row (the S3 ETag is unfit: MD5, not
    stable across copies). ``derivative_keys`` are the sibling hero and
    thumbnail keys (empty for videos); callers add them to their cleanup list
    so a failed commit sweeps them too. ``original_sha256`` is the digest of
    the bytes as received, set only when the metadata strip re-encoded them.
    """

    url: str
    sha256: str  # hex-encoded, always 64 chars
    key: str = ""
    derivative_keys: tuple[str, ...] = ()
    original_sha256: str | None = None
    mime: str | None = None


class StorageDeleteError(RuntimeError):
    """One or more keys could not be deleted.

    Carries per-key errors, since boto3 reports them in the response, not as
    an exception.
    """

    def __init__(self, errors: dict[str, str]) -> None:
        self.errors = errors
        super().__init__(
            f"Failed to delete {len(errors)} object(s): "
            + ", ".join(f"{k!r}: {v}" for k, v in list(errors.items())[:5])
            + ("…" if len(errors) > 5 else "")
        )


# Extension comes from the validated MIME, never ``file.filename`` (attacker
# controlled: a long suffix can pass S3's 1024-byte key limit, an RTL override
# can disguise it, a ``.html`` on a ``video/mp4`` lies about content).
_EXTENSION_FOR_CONTENT_TYPE = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
}


def content_type_of_key(key: str) -> str | None:
    """The allowed MIME type a key this module minted was stored as, read off its extension."""
    suffix = PurePosixPath(key).suffix
    return next((ct for ct, ext in _EXTENSION_FOR_CONTENT_TYPE.items() if ext == suffix), None)


def safe_storage_extension(content_type: str | None) -> str:
    """Canonical extension for an allowed MIME type, ``""`` for anything else."""
    if content_type is None:
        return ""
    return _EXTENSION_FOR_CONTENT_TYPE.get(content_type, "")


LOCAL_STORAGE_MOUNT_PATH = "/local-storage"
LOCAL_DEV_BASE_URL = "http://localhost:8000"
# Generated into the frontend's ``lib/api-constants.ts``.
LOCAL_STORAGE_URL_PREFIX = f"{LOCAL_DEV_BASE_URL}{LOCAL_STORAGE_MOUNT_PATH}"

# Dev/CI stand-in for the S3 POST-policy target (``main.py``, local backend only).
DEV_STAGING_UPLOAD_PATH = "/dev/staging-upload"

# Prefix for temporary archive-import staging zips, routed to ``S3_STAGING_BUCKET``
# when configured so staging objects can live outside an Object-Locked media bucket.
STAGING_KEY_PREFIX = "archive-imports/"

# Non-staging objects carry fresh UUID keys and are never overwritten in place.
IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"


class PresignedUpload(NamedTuple):
    """Browser direct upload: POST a multipart form to ``url`` with every
    ``fields`` entry ahead of the file part. Same shape for both backends."""

    url: str
    fields: dict[str, str]


def _checked_media_type(content_type: str | None, size: int, *, gif: bool = False) -> str:
    """``image`` or ``video`` for an allowed type within its size cap; raises ``ValueError``."""
    if content_type in ALLOWED_IMAGE_TYPES or (gif and content_type == GIF_CONTENT_TYPE):
        media_type, max_size, noun = "image", settings.max_image_size, "an image"
    elif content_type in ALLOWED_VIDEO_TYPES:
        media_type, max_size, noun = "video", settings.max_video_size, "a video"
    else:
        raise ValueError("Images and videos only.")
    if size > max_size:
        raise ValueError(f"{round(max_size / 2**20)} MB at most for {noun}.")
    return media_type


def validate_file(file: UploadFile) -> str:
    """A GIF counts as an image."""
    file.file.seek(0, 2)
    size = file.file.tell()
    file.file.seek(0)
    return _checked_media_type(file.content_type, size, gif=True)


def safe_local_path(root: str | Path, key: str) -> Path:
    """Resolve ``key`` under ``root``; raise ``ValueError`` if it escapes ``root``.

    CodeQL accepts this ``realpath`` + ``startswith`` guard rather than ``Path.is_relative_to``.
    """
    resolved_root = os.path.realpath(root)
    full = os.path.realpath(os.path.join(resolved_root, key))
    if not full.startswith(resolved_root + os.sep):
        raise ValueError(f"Storage key escapes the root: {key!r}")
    return Path(full)


class Storage(Protocol):
    def put(self, body: bytes | BinaryIO, key: str, content_type: str) -> None: ...
    def public_url(self, key: str) -> str: ...
    def key_from_url(self, url: str) -> str | None: ...
    def delete_many(self, keys: list[str]) -> None: ...
    def get_to_path(self, key: str, dest: Path) -> None: ...
    def iter_chunks(self, key: str, chunk_size: int = 64 * 1024) -> Iterator[bytes]: ...
    def presign_staging_upload(
        self, key: str, *, max_bytes: int, content_type: str
    ) -> PresignedUpload: ...
    def head_size(self, key: str) -> int | None: ...


class LocalStorage:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        return safe_local_path(self.root, key)

    def _path(self, key: str) -> Path:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def put(self, body: bytes | BinaryIO, key: str, content_type: str) -> None:
        self._path(key).write_bytes(body if isinstance(body, bytes) else body.read())

    def public_url(self, key: str) -> str:
        return f"{LOCAL_STORAGE_URL_PREFIX}/{key}"

    def key_from_url(self, url: str) -> str | None:
        prefix = f"{LOCAL_STORAGE_URL_PREFIX}/"
        if url.startswith(prefix):
            return url[len(prefix) :]
        return None

    def delete_many(self, keys: list[str]) -> None:
        root = Path(os.path.realpath(self.root))
        for key in keys:
            try:
                path = self._resolve(key)
            except ValueError:
                continue
            path.unlink(missing_ok=True)
            # Best-effort: remove parent dirs we just emptied, up to the root.
            parent = path.parent
            while parent != root and parent.is_dir():
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent

    def presign_staging_upload(
        self, key: str, *, max_bytes: int, content_type: str
    ) -> PresignedUpload:
        """Dev upload endpoint with S3's POST-policy field shape.

        ``max_bytes`` is unused: the dev endpoint enforces its own guard (a
        form field is client-tamperable).
        """
        del max_bytes
        return PresignedUpload(
            url=f"{LOCAL_DEV_BASE_URL}{DEV_STAGING_UPLOAD_PATH}",
            fields={"key": key, "Content-Type": content_type},
        )

    def head_size(self, key: str) -> int | None:
        try:
            path = self._resolve(key)
        except ValueError:
            return None
        return path.stat().st_size if path.is_file() else None

    def get_to_path(self, key: str, dest: Path) -> None:
        shutil.copyfile(self._resolve(key), dest)

    def iter_chunks(self, key: str, chunk_size: int = 64 * 1024) -> Iterator[bytes]:
        with self._resolve(key).open("rb") as fh:
            while chunk := fh.read(chunk_size):
                yield chunk


class S3Storage:
    def __init__(
        self,
        bucket: str,
        region: str,
        cloudfront_domain: str = "",
        aws_access_key_id: str = "",
        aws_secret_access_key: str = "",
        *,
        endpoint_url: str = "",
        staging_bucket: str = "",
        media_public_host: str = "",
        media_legacy_hosts: tuple[str, ...] = (),
    ) -> None:
        if not bucket or not region:
            raise RuntimeError(
                "S3Storage requires non-empty bucket and region (set S3_BUCKET and AWS_REGION)"
            )
        self.bucket = bucket
        self.region = region
        self.endpoint_url = endpoint_url.strip().rstrip("/")
        self.staging_bucket = staging_bucket.strip() or bucket
        self.media_public_host = (media_public_host or cloudfront_domain).strip().lower()
        self.media_legacy_hosts = tuple(h.strip().lower() for h in media_legacy_hosts if h.strip())
        client_kwargs: dict[str, str] = {"region_name": region}
        if self.endpoint_url:
            client_kwargs["endpoint_url"] = self.endpoint_url
        if aws_access_key_id and aws_secret_access_key:
            client_kwargs["aws_access_key_id"] = aws_access_key_id
            client_kwargs["aws_secret_access_key"] = aws_secret_access_key
        self.client = boto3.client("s3", **client_kwargs)

    def _bucket_for_key(self, key: str) -> str:
        if key.startswith(STAGING_KEY_PREFIX):
            return self.staging_bucket
        return self.bucket

    def _endpoint_bucket_prefix(self) -> str:
        if self.endpoint_url:
            return f"{self.endpoint_url}/{self.bucket}/"
        return f"https://{self.bucket}.s3.{self.region}.amazonaws.com/"

    def put(self, body: bytes | BinaryIO, key: str, content_type: str) -> None:
        bucket = self._bucket_for_key(key)
        cache_control = None if key.startswith(STAGING_KEY_PREFIX) else IMMUTABLE_CACHE_CONTROL
        if isinstance(body, bytes):
            put_kwargs: dict[str, str] = {"ContentType": content_type}
            if cache_control is not None:
                put_kwargs["CacheControl"] = cache_control
            self.client.put_object(
                Bucket=bucket,
                Key=key,
                Body=body,
                **put_kwargs,
            )
            return
        # Streamed: buffering a whole video per upload would OOM the single worker.
        extra_args = {"ContentType": content_type} if content_type else {}
        if cache_control is not None:
            extra_args["CacheControl"] = cache_control
        self.client.upload_fileobj(body, bucket, key, ExtraArgs=extra_args)

    def public_url(self, key: str) -> str:
        if self.media_public_host:
            return f"https://{self.media_public_host}/{key}"
        return f"{self._endpoint_bucket_prefix()}{key}"

    def key_from_url(self, url: str) -> str | None:
        candidates: list[str] = []
        if self.media_public_host:
            candidates.append(f"https://{self.media_public_host}/")
        for host in self.media_legacy_hosts:
            candidates.append(f"https://{host}/")
        candidates.append(self._endpoint_bucket_prefix())
        for prefix in candidates:
            if url.startswith(prefix):
                return url[len(prefix) :]
        return None

    def delete_many(self, keys: list[str]) -> None:
        # DeleteObjects takes up to 1000 keys and reports per-key failures in
        # ``Errors[]`` without raising; aggregate and raise once.
        if not keys:
            return
        by_bucket: dict[str, list[str]] = {}
        for key in keys:
            by_bucket.setdefault(self._bucket_for_key(key), []).append(key)
        all_errors: dict[str, str] = {}
        for bucket, bucket_keys in by_bucket.items():
            for i in range(0, len(bucket_keys), 1000):
                chunk = bucket_keys[i : i + 1000]
                response = self.client.delete_objects(
                    Bucket=bucket,
                    Delete={"Objects": [{"Key": k} for k in chunk]},
                )
                for err in response.get("Errors", []):
                    key = err.get("Key", "<unknown>")
                    code = err.get("Code", "Unknown")
                    msg = err.get("Message", "")
                    all_errors[key] = f"{code}: {msg}".strip(": ")
        if all_errors:
            raise StorageDeleteError(all_errors)

    def get_to_path(self, key: str, dest: Path) -> None:
        """Stream the object to ``dest``; staged zips (4 GB guard) cannot be buffered."""
        self.client.download_file(self._bucket_for_key(key), key, str(dest))

    def iter_chunks(self, key: str, chunk_size: int = 64 * 1024) -> Iterator[bytes]:
        response = self.client.get_object(Bucket=self._bucket_for_key(key), Key=key)
        body = response["Body"]
        try:
            yield from body.iter_chunks(chunk_size=chunk_size)
        finally:
            body.close()

    def presign_staging_upload(
        self, key: str, *, max_bytes: int, content_type: str
    ) -> PresignedUpload:
        """A POST policy, not a presigned PUT: only POST supports
        ``content-length-range``, so S3 rejects an oversize body itself.
        Conditions pin the key and content type; the 15 minute expiry bounds the grant.
        """
        post = self.client.generate_presigned_post(
            Bucket=self.staging_bucket,
            Key=key,
            Fields={"Content-Type": content_type},
            Conditions=[
                {"key": key},
                {"Content-Type": content_type},
                ["content-length-range", 1, max_bytes],
            ],
            ExpiresIn=15 * 60,
        )
        return PresignedUpload(url=post["url"], fields=dict(post["fields"]))

    def head_size(self, key: str) -> int | None:
        """The object's size in bytes, or ``None`` on a miss.

        Other errors propagate so an outage is not read as an absent object.
        """
        try:
            response = self.client.head_object(Bucket=self._bucket_for_key(key), Key=key)
        except ClientError as exc:
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            # 403 is a miss too: without s3:ListBucket, S3 answers HEAD on a
            # missing key with 403 (the runtime IAM user is object-level only).
            if status in (403, 404):
                return None
            raise
        return int(response["ContentLength"])


@lru_cache(maxsize=4)
def _build_storage(
    backend: str,
    local_storage_dir: str,
    s3_bucket: str,
    aws_region: str,
    media_public_host: str,
    media_legacy_hosts: tuple[str, ...],
    s3_endpoint_url: str,
    s3_staging_bucket: str,
    aws_access_key_id: str,
    aws_secret_access_key: str,
) -> Storage:
    if backend == "s3":
        return S3Storage(
            bucket=s3_bucket,
            region=aws_region,
            aws_access_key_id=aws_access_key_id,
            aws_secret_access_key=aws_secret_access_key,
            endpoint_url=s3_endpoint_url,
            staging_bucket=s3_staging_bucket,
            media_public_host=media_public_host,
            media_legacy_hosts=media_legacy_hosts,
        )
    return LocalStorage(local_storage_dir)


def get_storage() -> Storage:
    return _build_storage(
        settings.storage_backend,
        settings.local_storage_dir,
        settings.s3_bucket,
        settings.aws_region,
        settings.effective_media_public_host,
        settings.media_legacy_hosts_tuple,
        settings.s3_endpoint_url,
        settings.s3_staging_bucket,
        settings.aws_access_key_id,
        settings.aws_secret_access_key,
    )


def scrub_log(value: str) -> str:
    """Strip CR/LF so a user-supplied value cannot forge log entries (``py/log-injection``).

    Every log interpolation of a user-influenced string goes through this.
    """
    return value.replace("\r", "").replace("\n", "")


def content_sha256(data: bytes) -> str:
    """The ``Media.sha256`` digest of a bytes payload (the re-import upsert compares against it)."""
    return hashlib.sha256(data).hexdigest()


def store(storage: Storage, body: bytes | BinaryIO, key: str, content_type: str) -> UploadResult:
    if isinstance(body, bytes):
        sha256 = content_sha256(body)
    else:
        # In chunks, so a video is never held in memory whole; rewound for the put.
        hasher = hashlib.sha256()
        body.seek(0)
        while chunk := body.read(64 * 1024):
            hasher.update(chunk)
        body.seek(0)
        sha256 = hasher.hexdigest()
    storage.put(body, key, content_type)
    return UploadResult(
        url=storage.public_url(key), sha256=sha256, key=key, mime=content_type or None
    )


def sweep_keys(keys: list[str], *, context: str) -> None:
    """Best-effort delete of storage keys; every failure is logged and swallowed.

    Commit-then-sweep: call this AFTER the DB transaction settles, so a storage
    failure cannot turn a committed state into a 500 and a live key is never
    stranded under a deleted row. A failure leaves an orphan, logged for a
    manual sweep.

    ``context`` is a short log phrase, e.g. ``f"event {geo.id} hard-delete"``.
    """
    if not keys:
        return
    # ``context`` can embed user-influenced strings (source URL, title).
    context = scrub_log(context)
    try:
        get_storage().delete_many(keys)
    except StorageDeleteError as exc:
        logger.exception(
            "S3 sweep failed (%s): %d/%d object(s) failed to delete; orphans may remain",
            context,
            len(exc.errors),
            len(keys),
        )
    except Exception:
        logger.exception(
            "S3 sweep failed (%s): unexpected error; %d candidate object(s); orphans may remain",
            context,
            len(keys),
        )


def derivative_key(original_key: str, suffix: str) -> str:
    """Sibling key for a hero / thumbnail derivative, always ``.jpg``.

    ``uploads/abc/xyz.png`` + ``thumb`` gives ``uploads/abc/xyz_thumb.jpg``.
    Mirrored by `lib/mediaUrls.ts`; change both or nothing renders.
    """
    # ``PurePosixPath``: S3 keys use forward slashes on every platform.
    p = PurePosixPath(original_key)
    stem_path = p.with_suffix("")
    return f"{stem_path}_{suffix}.jpg"


def validate_bytes(data: bytes, content_type: str) -> str:
    """Type + size validation for bytes-source media; returns the media_type.

    The :func:`validate_file` twin for fetched or read-from-disk files; without
    it an unbounded image would be buffered and re-encoded on the single worker.
    Raises ``ValueError``.
    """
    return _checked_media_type(content_type, len(data))


class PreparedMedia(NamedTuple):
    """Media whose strip + derivative work is done, so one result can be uploaded to several keys."""

    cleaned: bytes
    hero: bytes | None
    thumb: bytes | None
    content_type: str
    original_sha256: str | None = None


def prepare_media(
    data: bytes, content_type: str, *, produce_derivatives: bool = True, strip: bool = True
) -> PreparedMedia:
    """Strip metadata + (optionally) build hero/thumb JPEGs.

    ``content_type`` is the stored type and, for an image, the output encoding
    (``strip_metadata`` re-encodes to it), which normalises machine-fetched
    photos (``tweet_ingest.records.PHOTO_CONTENT_TYPE``). Non-images pass
    through unstripped. ``strip=False`` keeps bytes intake already stripped, since a second
    lossy re-encode would change them and their sha256.
    """
    # Local import avoids an eager Pillow load at process start.
    from app.services.evidence_processing import (
        HERO_MAX_DIM,
        THUMBNAIL_MAX_DIM,
        make_jpeg_derivative,
        strip_metadata,
    )

    if content_type not in ALLOWED_IMAGE_TYPES:
        # Video / other: no strip, no derivatives (already buffered by the
        # caller and capped by ``validate_bytes``).
        return PreparedMedia(data, None, None, content_type)
    cleaned = strip_metadata(data, content_type) if strip else data
    original = content_sha256(data) if cleaned != data else None
    if not produce_derivatives:
        return PreparedMedia(cleaned, None, None, content_type, original)
    hero = make_jpeg_derivative(cleaned, content_type, HERO_MAX_DIM)
    thumb = make_jpeg_derivative(cleaned, content_type, THUMBNAIL_MAX_DIM)
    return PreparedMedia(cleaned, hero, thumb, content_type, original)


def upload_prepared_media(prepared: PreparedMedia, key: str) -> UploadResult:
    """Upload prepared media to ``key``; the sha256 is of the cleaned original.

    A mid-flight failure sweeps whatever landed before re-raising, so the
    bucket never holds an original without its derivatives.
    """
    from app.services.evidence_processing import DERIVATIVE_CONTENT_TYPE

    storage = get_storage()
    if prepared.hero is None or prepared.thumb is None:
        result = store(storage, prepared.cleaned, key, prepared.content_type)
        return result._replace(original_sha256=prepared.original_sha256)

    hero_key = derivative_key(key, "hero")
    thumb_key = derivative_key(key, "thumb")
    uploaded: list[str] = []
    try:
        result = store(storage, prepared.cleaned, key, prepared.content_type)
        uploaded.append(key)
        store(storage, prepared.hero, hero_key, DERIVATIVE_CONTENT_TYPE)
        uploaded.append(hero_key)
        store(storage, prepared.thumb, thumb_key, DERIVATIVE_CONTENT_TYPE)
        uploaded.append(thumb_key)
    except Exception:
        sweep_keys(uploaded, context=f"partial upload of {key}")
        raise
    return result._replace(
        derivative_keys=(hero_key, thumb_key), original_sha256=prepared.original_sha256
    )


def upload_bytes_with_optional_strip(
    data: bytes,
    content_type: str,
    key: str,
    *,
    produce_derivatives: bool = True,
    strip: bool = True,
) -> UploadResult:
    """Validate, strip and upload media held as bytes (fetched tweet images, archive files).

    Bytes-source sibling of :func:`_upload_with_optional_strip`. Images lose
    EXIF/IPTC/XMP/ICC and get hero/thumb JPEGs (``produce_derivatives``); video
    uploads as is.
    """
    validate_bytes(data, content_type)
    prepared = prepare_media(
        data, content_type, produce_derivatives=produce_derivatives, strip=strip
    )
    return upload_prepared_media(prepared, key)


def _upload_with_optional_strip(
    file: UploadFile,
    key: str,
    *,
    produce_derivatives: bool = True,
) -> UploadResult:
    """Dispatch a multipart upload by content type.

    * **Image**: buffered (bounded by ``max_image_size``), then
      :func:`upload_bytes_with_optional_strip`. ``produce_derivatives=False``
      for proof images, which render from the raw URL (derivatives would be
      unfetched objects locked for the bucket's Object Lock retention).
    * **Video**: streamed with no strip (it needs ffmpeg and
      buffering a 95 MiB MP4 would OOM the worker) and no derivatives.
    """
    if file.content_type in ALLOWED_IMAGE_TYPES:
        content_type = file.content_type or ""
        raw = _read_upload(file)
        return upload_bytes_with_optional_strip(
            raw, content_type, key, produce_derivatives=produce_derivatives
        )
    return store(get_storage(), file.file, key, file.content_type or "")


def _read_upload(file: UploadFile) -> bytes:
    file.file.seek(0)
    return file.file.read()


class StoredFile(NamedTuple):
    """One file a picked upload stored, with the sanitised filename it is recorded under."""

    result: UploadResult
    original_filename: str | None


def stored_file_count(file: UploadFile) -> int:
    """How many files ``file`` stores as: a GIF's frame count, else 1.

    Raises ``EvidenceProcessingError`` for an unreadable GIF or one past ``MAX_GIF_FRAMES``.
    """
    if file.content_type != GIF_CONTENT_TYPE:
        return 1
    from app.services.evidence_processing import count_gif_frames

    return count_gif_frames(_read_upload(file))


def _gif_frame_filename(name: str | None, index: int, count: int) -> str | None:
    """``scan.gif`` gives ``scan-1.png``, ``scan-2.png``, or ``scan.png`` for a lone frame."""
    safe = safe_original_filename(name)
    if safe is None:
        return None
    suffix = f"-{index + 1}.png" if count > 1 else ".png"
    return PurePosixPath(safe).stem[: ORIGINAL_FILENAME_MAX_LEN - len(suffix)] + suffix


def _prepare_gif_frames(data: bytes, *, produce_derivatives: bool) -> list[PreparedMedia]:
    """Split a GIF and prepare each frame as a PNG upload.

    Every frame is prepared before any is stored, so a refused frame stores nothing. Raises
    ``EvidenceProcessingError``, also for a frame over ``max_image_size`` once encoded.
    """
    from app.services.evidence_processing import EvidenceProcessingError, split_gif

    prepared: list[PreparedMedia] = []
    for frame in split_gif(data):
        media = prepare_media(
            frame, GIF_FRAME_CONTENT_TYPE, produce_derivatives=produce_derivatives
        )
        if len(media.cleaned) > settings.max_image_size:
            raise EvidenceProcessingError(
                f"A frame of this GIF is {len(media.cleaned)} bytes as a PNG "
                f"(max {settings.max_image_size})"
            )
        # Vidit encoded the frame itself, so no client holds its bytes before the strip.
        prepared.append(media._replace(original_sha256=None))
    return prepared


def _upload_picked(
    file: UploadFile,
    key_for: Callable[[str | None], str],
    *,
    produce_derivatives: bool = True,
) -> list[StoredFile]:
    """Store a picked file as itself, or a GIF as one PNG per frame, in frame order.

    ``key_for`` mints the key of each stored file from its content type. A failed frame
    upload sweeps the frames stored before it.
    """
    if file.content_type != GIF_CONTENT_TYPE:
        result = _upload_with_optional_strip(
            file, key_for(file.content_type), produce_derivatives=produce_derivatives
        )
        return [StoredFile(result, safe_original_filename(file.filename))]
    raw = _read_upload(file)
    frames = _prepare_gif_frames(raw, produce_derivatives=produce_derivatives)
    stored: list[StoredFile] = []
    try:
        for index, frame in enumerate(frames):
            result = upload_prepared_media(frame, key_for(GIF_FRAME_CONTENT_TYPE))
            stored.append(
                StoredFile(result, _gif_frame_filename(file.filename, index, len(frames)))
            )
    except Exception:
        sweep_keys(
            [s.result.key for s in stored] + [k for s in stored for k in s.result.derivative_keys],
            context="GIF frame upload",
        )
        raise
    return stored


def _source_file_key(content_type: str | None) -> str:
    """It names no event: one stored object may serve several sources (a copy)."""
    return f"uploads/{uuid4()}{safe_storage_extension(content_type)}"


def upload_source_file(file: UploadFile) -> list[StoredFile]:
    """One stored file, or one per frame of a GIF."""
    return _upload_picked(file, _source_file_key)


def upload_source_bytes(data: bytes, content_type: str) -> UploadResult:
    return upload_bytes_with_optional_strip(data, content_type, _source_file_key(content_type))


def upload_prepared_source(prepared: PreparedMedia) -> UploadResult:
    return upload_prepared_media(prepared, _source_file_key(prepared.content_type))


def upload_source_copy(
    data: bytes, content_type: str, original_sha256: str | None = None
) -> UploadResult:
    """A new object under ``uploads/``: the proof's own object stays where it is, under the
    bucket's Object Lock retention. The bytes land as they are, already stripped at intake, so
    the copy keeps the proof's sha256 and ``original_sha256``, and gains the hero and thumbnail a
    source image has.
    """
    validate_bytes(data, content_type)
    prepared = prepare_media(data, content_type, strip=False)
    return upload_prepared_media(
        prepared._replace(original_sha256=original_sha256), _source_file_key(content_type)
    )


def read_stored_bytes(key: str) -> bytes:
    """The whole object at ``key``. Only for objects bounded by the file limits."""
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "object"
        get_storage().get_to_path(key, dest)
        return dest.read_bytes()


def detected_media_key(content_type: str) -> str:
    """S3 key for a machine detection's media, under ``detected/`` to separate it from ``uploads/``.

    It names no event: the detections of one post cite one stored object. A bot-opened request
    stores footage under ``uploads/`` like a manual one."""
    return f"detected/{uuid4()}{safe_storage_extension(content_type)}"


def proof_image_key(user_id: UUID, content_type: str | None) -> str:
    """Storage key for a proof image under the uploader's prefix."""
    return f"proof/{user_id}/{uuid4()}{safe_storage_extension(content_type)}"


def upload_proof_bytes(
    data: bytes, content_type: str, user_id: UUID, *, strip: bool = True
) -> UploadResult:
    """Validate, strip, and upload proof image bytes with no derivatives."""
    return upload_bytes_with_optional_strip(
        data,
        content_type,
        proof_image_key(user_id, content_type),
        produce_derivatives=False,
        strip=strip,
    )


def upload_proof_image(file: UploadFile, user_id: UUID) -> list[StoredFile]:
    """Inline image embedded in a proof body, under a per-user prefix; a GIF stores one per frame.

    Always an image (intake rejects the rest). Skips derivatives: the image
    renders from the raw URL, so hero/thumb would be unfetched objects locked
    for the bucket's Object Lock retention.
    """
    return _upload_picked(file, lambda ct: proof_image_key(user_id, ct), produce_derivatives=False)


# Objects under this prefix are profile pictures this codebase minted; it
# marks a key as ours to delete.
AVATAR_KEY_PREFIX = "avatars/"


def avatar_key_of(url: str | None) -> str | None:
    """The avatar key ``url`` addresses, or ``None``.

    Asked before any picture delete: only our own bucket and the ``avatars/``
    prefix qualify, so other objects are left alone.
    """
    if not url:
        return None
    key = get_storage().key_from_url(url)
    if key is None or not key.startswith(AVATAR_KEY_PREFIX):
        return None
    return key


def avatar_key(owner_id: UUID) -> str:
    """Storage key for the next profile picture of an analyst or an organization, always ``.jpg``."""
    return f"{AVATAR_KEY_PREFIX}{owner_id}/{uuid4()}.jpg"


def upload_avatar_image(data: bytes, content_type: str | None, owner_id: UUID) -> UploadResult:
    """Store one profile picture for an analyst or an organization. Images only (nothing would resize a video).

    Raises ``ValueError``; the service maps it to a 422.
    """
    resolved_type = content_type or ""
    if resolved_type not in ALLOWED_IMAGE_TYPES:
        raise ValueError("Images only.")
    validate_bytes(data, resolved_type)
    from app.services.evidence_processing import (
        MAX_AVATAR_DECODED_PIXELS,
        THUMBNAIL_MAX_DIM,
        make_jpeg_derivative,
    )

    # Single-pass decode, EXIF transpose, metadata clear, resize, and JPEG encode; no siblings
    # because avatars render at 44 px or smaller and Object Lock retains every written object.
    rendered = make_jpeg_derivative(
        data,
        resolved_type,
        THUMBNAIL_MAX_DIM,
        max_pixels=MAX_AVATAR_DECODED_PIXELS,
    )
    return store(get_storage(), rendered, avatar_key(owner_id), "image/jpeg")


# 255: common filesystem-name max (NTFS / ext4), above any camera filename.
ORIGINAL_FILENAME_MAX_LEN = 255

# Rejected in a stored filename: ``Cc`` (control chars) and ``Cf`` (format
# chars: RTL overrides, zero-width joiners, BOM), used to disguise an
# extension (``image.j[U+202E]gpj`` renders as ``image.jpg``) or smuggle
# markers past log parsers. By category, since new Unicode revisions add
# format chars a fixed list would miss.
_BAD_UNICODE_CATEGORIES = frozenset({"Cc", "Cf"})


def safe_original_filename(name: str | None) -> str | None:
    """Sanitise the attacker-controlled multipart ``filename`` before persisting.

    It surfaces on the public ``MediaRead`` API, so a future renderer could
    expose stored XSS; this is defence in depth beside output-escaping.

    * Strip directory components (both slash kinds).
    * Reject every ``_BAD_UNICODE_CATEGORIES`` codepoint.
    * Cap at ``ORIGINAL_FILENAME_MAX_LEN``.
    * Return ``None`` when empty so the column stays NULL, not ``""``.

    HTML / URL chars (``< > & " '``) pass through: output-escaping is their
    defence, and stripping would corrupt names containing ``&``.
    """
    if not name:
        return None
    # Backslash-aware: ``Path.name`` on POSIX wouldn't strip ``..\\..\\foo.jpg``.
    name = name.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name:
        return None
    if any(unicodedata.category(c) in _BAD_UNICODE_CATEGORIES for c in name):
        return None
    return name[:ORIGINAL_FILENAME_MAX_LEN]
