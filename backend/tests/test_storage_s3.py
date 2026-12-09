from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock

import boto3
import pytest
from moto import mock_aws

from app.services import storage as storage_module
from app.services.storage import (
    IMMUTABLE_CACHE_CONTROL,
    S3Storage,
    StorageDeleteError,
    store,
)
from tests._fixtures import upload_file

REGION = "us-east-1"
BUCKET = "vidit-test-bucket"
STAGING_BUCKET = "vidit-test-staging-bucket"


@pytest.fixture
def s3_setup():
    with mock_aws():
        client = boto3.client("s3", region_name=REGION)
        client.create_bucket(Bucket=BUCKET)
        client.create_bucket(Bucket=STAGING_BUCKET)
        yield client


def test_s3_storage_streams_a_file_and_returns_s3_url(s3_setup):
    import hashlib

    backend = S3Storage(bucket=BUCKET, region=REGION)
    file = upload_file("evidence.jpg", b"image-bytes", "image/jpeg")

    result = store(backend, file.file, "uploads/abc/evidence.jpg", "image/jpeg")

    assert result.url == f"https://{BUCKET}.s3.{REGION}.amazonaws.com/uploads/abc/evidence.jpg"
    head = s3_setup.head_object(Bucket=BUCKET, Key="uploads/abc/evidence.jpg")
    assert head["ContentType"] == "image/jpeg"
    assert head["CacheControl"] == IMMUTABLE_CACHE_CONTROL
    body = s3_setup.get_object(Bucket=BUCKET, Key="uploads/abc/evidence.jpg")["Body"].read()
    assert body == b"image-bytes"
    assert result.sha256 == hashlib.sha256(b"image-bytes").hexdigest()


def test_s3_storage_puts_bytes_with_content_type(s3_setup):
    import hashlib

    backend = S3Storage(bucket=BUCKET, region=REGION)

    result = store(backend, b"raw", "seed/demo/x.png", "image/png")

    head = s3_setup.head_object(Bucket=BUCKET, Key="seed/demo/x.png")
    assert head["ContentType"] == "image/png"
    assert head["CacheControl"] == IMMUTABLE_CACHE_CONTROL
    body = s3_setup.get_object(Bucket=BUCKET, Key="seed/demo/x.png")["Body"].read()
    assert body == b"raw"
    assert result.url == f"https://{BUCKET}.s3.{REGION}.amazonaws.com/seed/demo/x.png"
    assert result.sha256 == hashlib.sha256(b"raw").hexdigest()


def test_s3_storage_public_url_uses_cloudfront_when_set(s3_setup):
    backend = S3Storage(
        bucket=BUCKET,
        region=REGION,
        cloudfront_domain="d123abc.cloudfront.net",
    )

    assert backend.public_url("uploads/x/y.jpg") == "https://d123abc.cloudfront.net/uploads/x/y.jpg"


def test_s3_storage_public_url_falls_back_to_s3_domain(s3_setup):
    backend = S3Storage(bucket=BUCKET, region=REGION)

    assert (
        backend.public_url("uploads/x/y.jpg")
        == f"https://{BUCKET}.s3.{REGION}.amazonaws.com/uploads/x/y.jpg"
    )


@pytest.mark.parametrize(
    "bucket,region",
    [("", REGION), (BUCKET, ""), ("", "")],
)
def test_s3_storage_rejects_empty_bucket_or_region(bucket, region):
    with mock_aws(), pytest.raises(RuntimeError, match="non-empty bucket and region"):
        S3Storage(bucket=bucket, region=region)


def test_s3_storage_key_from_url_inverts_public_url_with_cloudfront(s3_setup):
    backend = S3Storage(bucket=BUCKET, region=REGION, cloudfront_domain="cdn.example.com")
    key = "proof/u/abc.jpg"
    assert backend.key_from_url(backend.public_url(key)) == key


def test_s3_storage_key_from_url_inverts_public_url_without_cloudfront(s3_setup):
    backend = S3Storage(bucket=BUCKET, region=REGION)
    key = "proof/u/abc.jpg"
    assert backend.key_from_url(backend.public_url(key)) == key


def test_s3_storage_key_from_url_accepts_either_prefix_when_cloudfront_set(s3_setup):
    """Old proofs hold S3-direct URLs: accept them alongside the CDN host."""
    backend = S3Storage(bucket=BUCKET, region=REGION, cloudfront_domain="cdn.example.com")
    s3_url = f"https://{BUCKET}.s3.{REGION}.amazonaws.com/proof/u/abc.jpg"
    assert backend.key_from_url(s3_url) == "proof/u/abc.jpg"


def test_s3_storage_key_from_url_rejects_unknown_host(s3_setup):
    backend = S3Storage(bucket=BUCKET, region=REGION)
    assert backend.key_from_url("https://attacker.com/proof/u/abc.jpg") is None


def test_s3_storage_delete_many_removes_objects(s3_setup):
    backend = S3Storage(bucket=BUCKET, region=REGION)
    backend.put(b"a", "proof/u/a.jpg", "image/jpeg")
    backend.put(b"b", "proof/u/b.jpg", "image/jpeg")

    backend.delete_many(["proof/u/a.jpg", "proof/u/b.jpg"])

    listing = s3_setup.list_objects_v2(Bucket=BUCKET).get("Contents", [])
    assert listing == []


def test_s3_storage_delete_many_handles_empty(s3_setup):
    backend = S3Storage(bucket=BUCKET, region=REGION)
    backend.delete_many([])  # must not raise on empty input


def test_s3_storage_delete_many_raises_on_per_key_failure():
    """boto3.delete_objects reports per-key failures in response['Errors'] instead of
    raising; the wrapper must raise ``StorageDeleteError`` so orphans are not silent."""
    backend = S3Storage(bucket=BUCKET, region=REGION)
    backend.client = MagicMock()
    backend.client.delete_objects.return_value = {
        "Deleted": [{"Key": "ok.jpg"}],
        "Errors": [
            {"Key": "bad.jpg", "Code": "AccessDenied", "Message": "denied"},
        ],
    }

    with pytest.raises(StorageDeleteError) as exc_info:
        backend.delete_many(["ok.jpg", "bad.jpg"])

    assert exc_info.value.errors == {"bad.jpg": "AccessDenied: denied"}


def test_s3_storage_iter_chunks_streams_and_closes_body(s3_setup):
    backend = S3Storage(bucket=BUCKET, region=REGION)
    payload = b"chunked-s3-video-bytes" * 20
    backend.put(payload, "uploads/clip.mp4", "video/mp4")

    chunks = list(backend.iter_chunks("uploads/clip.mp4", chunk_size=64))
    assert len(chunks) > 1
    assert b"".join(chunks) == payload


def test_s3_storage_custom_endpoint_url_builds_and_parses_provider_neutral_urls(monkeypatch):
    seen_kwargs: dict[str, object] = {}
    real_client = boto3.client

    def spy_client(service: str, **kwargs):
        seen_kwargs.update(kwargs)
        return real_client(service, **kwargs)

    monkeypatch.setattr(storage_module.boto3, "client", spy_client)
    backend = S3Storage(
        bucket=BUCKET,
        region="eu-west-1",
        endpoint_url="https://s3.example.com/",
        aws_access_key_id="k",
        aws_secret_access_key="s",
    )

    assert seen_kwargs["endpoint_url"] == "https://s3.example.com"
    key = "uploads/abc/clip.jpg"
    assert backend.public_url(key) == f"https://s3.example.com/{BUCKET}/{key}"
    assert backend.key_from_url(f"https://s3.example.com/{BUCKET}/{key}") == key
    assert backend.key_from_url(f"https://{BUCKET}.s3.eu-west-1.amazonaws.com/{key}") is None


def test_s3_storage_media_public_host_and_legacy_hosts(s3_setup):
    backend = S3Storage(
        bucket=BUCKET,
        region=REGION,
        cloudfront_domain="old-alias.example.com",
        media_public_host="media.example.com",
        media_legacy_hosts=("legacy-a.example.com", "legacy-b.example.com"),
        endpoint_url="https://s3.example.com",
    )

    key = "proof/u/img.jpg"
    assert backend.public_url(key) == f"https://media.example.com/{key}"
    assert backend.key_from_url(f"https://media.example.com/{key}") == key
    assert backend.key_from_url(f"https://legacy-a.example.com/{key}") == key
    assert backend.key_from_url(f"https://legacy-b.example.com/{key}") == key
    assert backend.key_from_url(f"https://s3.example.com/{BUCKET}/{key}") == key
    # Overridden cloudfront_domain is not accepted unless also listed in media_legacy_hosts.
    assert backend.key_from_url(f"https://old-alias.example.com/{key}") is None
    assert backend.key_from_url(f"https://attacker.example/{key}") is None


def test_s3_storage_routes_staging_keys_to_staging_bucket(s3_setup, tmp_path: Path):
    backend = S3Storage(bucket=BUCKET, region=REGION, staging_bucket=STAGING_BUCKET)
    staging_key = "archive-imports/00000000-0000-0000-0000-000000000001/archive.zip"
    media_key = "uploads/00000000-0000-0000-0000-000000000002.jpg"

    presigned = backend.presign_staging_upload(
        staging_key, max_bytes=1024, content_type="application/zip"
    )
    assert STAGING_BUCKET in presigned.url
    assert BUCKET not in presigned.url

    backend.put(b"staged-zip-bytes", staging_key, "application/zip")
    backend.put(b"media-bytes", media_key, "image/jpeg")

    assert s3_setup.list_objects_v2(Bucket=STAGING_BUCKET)["KeyCount"] == 1
    assert s3_setup.list_objects_v2(Bucket=BUCKET)["KeyCount"] == 1
    assert s3_setup.head_object(Bucket=STAGING_BUCKET, Key=staging_key).get("CacheControl") is None
    assert (
        s3_setup.head_object(Bucket=BUCKET, Key=media_key)["CacheControl"]
        == IMMUTABLE_CACHE_CONTROL
    )
    assert backend.head_size(staging_key) == len(b"staged-zip-bytes")
    assert backend.head_size(media_key) == len(b"media-bytes")

    dest = tmp_path / "downloaded.zip"
    backend.get_to_path(staging_key, dest)
    assert dest.read_bytes() == b"staged-zip-bytes"
    assert b"".join(backend.iter_chunks(staging_key, chunk_size=4)) == b"staged-zip-bytes"

    backend.delete_many([staging_key, media_key])
    assert s3_setup.list_objects_v2(Bucket=STAGING_BUCKET).get("Contents", []) == []
    assert s3_setup.list_objects_v2(Bucket=BUCKET).get("Contents", []) == []


def test_s3_storage_staging_defaults_to_primary_bucket_when_unset(s3_setup):
    backend = S3Storage(bucket=BUCKET, region=REGION)
    staging_key = "archive-imports/00000000-0000-0000-0000-000000000001/archive.zip"

    presigned = backend.presign_staging_upload(
        staging_key, max_bytes=1024, content_type="application/zip"
    )
    assert BUCKET in presigned.url
    backend.put(b"zip", staging_key, "application/zip")
    assert backend.head_size(staging_key) == 3
    backend.delete_many([staging_key])
    assert backend.head_size(staging_key) is None


def test_get_storage_passes_new_s3_settings(monkeypatch):
    monkeypatch.setattr(storage_module.settings, "storage_backend", "s3")
    monkeypatch.setattr(storage_module.settings, "s3_bucket", BUCKET)
    monkeypatch.setattr(storage_module.settings, "aws_region", REGION)
    monkeypatch.setattr(storage_module.settings, "s3_endpoint_url", "https://s3.example.com")
    monkeypatch.setattr(storage_module.settings, "s3_staging_bucket", STAGING_BUCKET)
    monkeypatch.setattr(storage_module.settings, "media_public_host", "media.example.com")
    monkeypatch.setattr(storage_module.settings, "media_legacy_hosts", "old.example.com")
    storage_module._build_storage.cache_clear()

    storage = storage_module.get_storage()
    assert isinstance(storage, S3Storage)
    assert storage.endpoint_url == "https://s3.example.com"
    assert storage.staging_bucket == STAGING_BUCKET
    assert storage.media_public_host == "media.example.com"
    assert storage.media_legacy_hosts == ("old.example.com",)


@pytest.mark.parametrize(
    "key",
    [
        "uploads/abc.jpg",
        "detected/abc.mp4",
        "proof/u/abc.png",
        "avatars/u/abc.jpg",
        "assist/run-1/thumb.jpg",
    ],
)
def test_s3_storage_sets_immutable_cache_control_on_put_object_and_upload_fileobj(key: str):
    backend = S3Storage(bucket=BUCKET, region=REGION, staging_bucket=STAGING_BUCKET)
    backend.client = MagicMock()

    backend.put(b"payload", key, "image/jpeg")
    backend.client.put_object.assert_called_once_with(
        Bucket=BUCKET,
        Key=key,
        Body=b"payload",
        ContentType="image/jpeg",
        CacheControl=IMMUTABLE_CACHE_CONTROL,
    )

    stream = BytesIO(b"streamed-payload")
    backend.put(stream, key, "video/mp4")
    backend.client.upload_fileobj.assert_called_once_with(
        stream,
        BUCKET,
        key,
        ExtraArgs={
            "ContentType": "video/mp4",
            "CacheControl": IMMUTABLE_CACHE_CONTROL,
        },
    )


def test_s3_storage_omits_cache_control_for_staging_uploads():
    backend = S3Storage(bucket=BUCKET, region=REGION, staging_bucket=STAGING_BUCKET)
    backend.client = MagicMock()
    staging_key = "archive-imports/00000000-0000-0000-0000-000000000001/archive.zip"

    backend.put(b"zip-bytes", staging_key, "application/zip")
    backend.client.put_object.assert_called_once_with(
        Bucket=STAGING_BUCKET,
        Key=staging_key,
        Body=b"zip-bytes",
        ContentType="application/zip",
    )

    stream = BytesIO(b"streamed-zip")
    backend.put(stream, staging_key, "application/zip")
    backend.client.upload_fileobj.assert_called_once_with(
        stream,
        STAGING_BUCKET,
        staging_key,
        ExtraArgs={"ContentType": "application/zip"},
    )
