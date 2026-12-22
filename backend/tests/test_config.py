import os
import stat
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import Settings

_REMOTE_DB = "postgresql://u:p@db.example.internal:5432/db"
_LOCAL_DB = "postgresql://u:p@localhost:5432/db"
_DEV_CORS = r"^https?://localhost:\d+$"
# A deployment: a real secret, secure cookies, S3 storage, and a database off the machine.
_DEPLOYED = {
    "JWT_SECRET": "a-real-secret",
    "COOKIE_SECURE": "true",
    "DATABASE_URL": _REMOTE_DB,
    "STORAGE_BACKEND": "s3",
    "AWS_REGION": "us-east-1",
    "S3_BUCKET": "example-bucket",
}
_ENTRYPOINT = Path(__file__).resolve().parent.parent / "entrypoint.sh"


def _settings(monkeypatch, env: dict[str, str | None]) -> Settings:
    """``Settings()`` read from ``env`` (``None`` unsets a variable), with no storage,
    email, or proxy overrides and a public ``API_URL`` unless ``env`` says otherwise."""
    for var in (
        "STORAGE_BACKEND",
        "AWS_REGION",
        "S3_BUCKET",
        "S3_ENDPOINT_URL",
        "S3_STAGING_BUCKET",
        "MEDIA_PUBLIC_HOST",
        "MEDIA_LEGACY_HOSTS",
        "EMAIL_PROVIDER",
        "EMAIL_FROM",
        "RESEND_API_KEY",
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_USERNAME",
        "SMTP_PASSWORD",
        "SMTP_USE_TLS",
        "SMTP_USE_SSL",
        "TRUSTED_PROXY_HOPS",
        "CLIENT_IP_HEADER",
        "BLUESKY_BOT_HANDLE",
        "BLUESKY_BOT_APP_PASSWORD",
        "BLUESKY_PDS_URL",
        "TELEGRAM_API_ID",
        "TELEGRAM_API_HASH",
        "TELEGRAM_SESSION",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("API_URL", "https://api.vidit.example/api/v1")
    for var, value in env.items():
        if value is None:
            monkeypatch.delenv(var, raising=False)
        else:
            monkeypatch.setenv(var, value)
    return Settings()


@pytest.mark.parametrize(
    ("env", "field", "value"),
    [
        pytest.param({}, "storage_backend", "local", id="local-storage-by-default"),
        pytest.param({}, "s3_bucket", "", id="no-bucket-by-default"),
        pytest.param(
            {"STORAGE_BACKEND": "s3", "AWS_REGION": "us-east-1", "S3_BUCKET": "example-bucket"},
            "storage_backend",
            "s3",
            id="full-s3",
        ),
        pytest.param(
            {**_DEPLOYED, "DATABASE_URL": "postgres://u:p@h:5432/db"},
            "database_url",
            "postgresql://u:p@h:5432/db",
            id="postgres-scheme-normalized",
        ),
        pytest.param(
            {**_DEPLOYED, "DATABASE_URL": "postgresql://u:p@h:5432/db"},
            "database_url",
            "postgresql://u:p@h:5432/db",
            id="postgresql-scheme-kept",
        ),
        pytest.param(
            {"JWT_SECRET": None, "DATABASE_URL": _LOCAL_DB},
            "jwt_secret",
            "changeme-in-production",
            id="default-secret-on-localhost",
        ),
        pytest.param(
            {"JWT_SECRET": None, "DATABASE_URL": "postgresql://u:p@[::1]:5432/db"},
            "jwt_secret",
            "changeme-in-production",
            id="default-secret-on-ipv6-localhost",
        ),
        pytest.param(_DEPLOYED, "jwt_secret", "a-real-secret", id="real-secret-deployed"),
        pytest.param(_DEPLOYED, "cookie_secure", True, id="secure-cookies-deployed"),
        # With allow_credentials, the dev regex would let any localhost page read the API.
        pytest.param(_DEPLOYED, "cors_origin_regex", _DEV_CORS, id="dev-cors-regex-stored"),
        pytest.param(_DEPLOYED, "effective_cors_origin_regex", "", id="dev-cors-regex-dropped"),
        pytest.param(
            {"DATABASE_URL": _LOCAL_DB},
            "effective_cors_origin_regex",
            _DEV_CORS,
            id="dev-cors-local",
        ),
        pytest.param(
            {**_DEPLOYED, "CORS_ORIGIN_REGEX": r"^https://.*\.staging\.vidit\.app$"},
            "effective_cors_origin_regex",
            r"^https://.*\.staging\.vidit\.app$",
            id="custom-cors-deployed",
        ),
        # Only the exact shipped default is dropped.
        pytest.param(
            {**_DEPLOYED, "CORS_ORIGIN_REGEX": r"^https://localhost-preview\.vidit\.app$"},
            "effective_cors_origin_regex",
            r"^https://localhost-preview\.vidit\.app$",
            id="custom-localhost-cors-deployed",
        ),
        pytest.param(
            {
                "STORAGE_BACKEND": "s3",
                "AWS_REGION": "eu-west-1",
                "S3_BUCKET": "media-bucket",
                "S3_ENDPOINT_URL": "https://s3.example.com",
                "S3_STAGING_BUCKET": "staging-bucket",
                "MEDIA_PUBLIC_HOST": "Media.Example.Com",
                "MEDIA_LEGACY_HOSTS": "old-a.example.com, OLD-B.example.com",
            },
            "effective_media_public_host",
            "media.example.com",
            id="media-public-host-normalized",
        ),
        pytest.param(
            {"MEDIA_LEGACY_HOSTS": " old-a.example.com , , OLD-B.example.com "},
            "media_legacy_hosts_tuple",
            ("old-a.example.com", "old-b.example.com"),
            id="media-legacy-hosts-parsed",
        ),
        pytest.param({}, "email_from", "", id="console-email-allows-empty-from"),
        pytest.param(
            {"EMAIL_PROVIDER": "resend", "EMAIL_FROM": "noreply@example.com"},
            "email_provider",
            "resend",
            id="resend-with-from",
        ),
        pytest.param(
            {
                "EMAIL_PROVIDER": "smtp",
                "SMTP_HOST": "smtp.example.com",
                "SMTP_PORT": "465",
                "SMTP_USE_SSL": "true",
                "EMAIL_FROM": "noreply@example.com",
            },
            "smtp_port",
            465,
            id="smtp-with-required-fields",
        ),
        pytest.param({"TRUSTED_PROXY_HOPS": "0"}, "trusted_proxy_hops", 0, id="zero-proxy-hops"),
        pytest.param(
            {"CLIENT_IP_HEADER": "X-Real-IP"},
            "client_ip_header",
            "X-Real-IP",
            id="client-ip-header",
        ),
    ],
)
def test_settings_accept(monkeypatch, env, field, value):
    assert getattr(_settings(monkeypatch, env), field) == value


@pytest.mark.parametrize(
    ("env", "message"),
    [
        pytest.param({"STORAGE_BACKEND": "s3"}, "S3_BUCKET, AWS_REGION", id="s3-without-config"),
        pytest.param(
            {"STORAGE_BACKEND": "s3", "AWS_REGION": "us-east-1"},
            "S3_BUCKET",
            id="s3-without-bucket",
        ),
        pytest.param({"S3_BUCKET": "example-bucket"}, "S3_BUCKET is set", id="bucket-without-s3"),
        pytest.param(
            {**_DEPLOYED, "STORAGE_BACKEND": "local", "S3_BUCKET": None, "AWS_REGION": None},
            "STORAGE_BACKEND=local is only for local development",
            id="local-storage-on-remote-db",
        ),
        pytest.param(
            {"COOKIE_SECURE": "true"},
            "STORAGE_BACKEND=local is only for local development",
            id="local-storage-with-secure-cookies",
        ),
        pytest.param(
            {
                "STORAGE_BACKEND": "s3",
                "AWS_REGION": "us-east-1",
                "S3_BUCKET": "example-bucket",
                "S3_ENDPOINT_URL": "s3.example.com",
            },
            "S3_ENDPOINT_URL must be an http or https URL",
            id="invalid-s3-endpoint-url",
        ),
        pytest.param(
            {"MEDIA_PUBLIC_HOST": "https://media.example.com"},
            "MEDIA_PUBLIC_HOST must be a bare hostname",
            id="media-public-host-with-scheme",
        ),
        pytest.param(
            {"MEDIA_LEGACY_HOSTS": "ok.example.com,https://bad.example.com"},
            "MEDIA_LEGACY_HOSTS entries must be bare hostnames",
            id="media-legacy-host-with-scheme",
        ),
        pytest.param(
            {"EMAIL_PROVIDER": "resend"},
            "EMAIL_PROVIDER=resend requires non-empty EMAIL_FROM",
            id="resend-without-email-from",
        ),
        pytest.param(
            {"EMAIL_PROVIDER": "smtp"},
            "EMAIL_PROVIDER=smtp requires non-empty EMAIL_FROM, SMTP_HOST",
            id="smtp-without-host-or-from",
        ),
        pytest.param(
            {"EMAIL_PROVIDER": "smtp", "EMAIL_FROM": "noreply@example.com"},
            "EMAIL_PROVIDER=smtp requires non-empty SMTP_HOST",
            id="smtp-without-host",
        ),
        pytest.param(
            {"EMAIL_PROVIDER": "smtp", "SMTP_HOST": "smtp.example.com"},
            "EMAIL_PROVIDER=smtp requires non-empty EMAIL_FROM",
            id="smtp-without-from",
        ),
        pytest.param(
            {
                "EMAIL_PROVIDER": "smtp",
                "SMTP_HOST": "smtp.example.com",
                "SMTP_PORT": "70000",
                "EMAIL_FROM": "noreply@example.com",
            },
            "SMTP_PORT must be between 1 and 65535",
            id="smtp-invalid-port",
        ),
        pytest.param(
            {"TRUSTED_PROXY_HOPS": "-1"},
            "TRUSTED_PROXY_HOPS must be 0 or greater",
            id="negative-proxy-hops",
        ),
        pytest.param(
            {"X_BOT_USER_ID": "1234567890"},
            "X_BOT_USER_ID needs X_BOT_BEARER_TOKEN",
            id="x-bot-user-id-without-bearer-token",
        ),
        pytest.param(
            {"BLUESKY_BOT_HANDLE": "bot.example.com"},
            "BLUESKY_BOT_HANDLE and BLUESKY_BOT_APP_PASSWORD must be set together",
            id="bluesky-handle-without-password",
        ),
        pytest.param(
            {"BLUESKY_BOT_APP_PASSWORD": "app-password"},
            "BLUESKY_BOT_HANDLE and BLUESKY_BOT_APP_PASSWORD must be set together",
            id="bluesky-password-without-handle",
        ),
        pytest.param(
            {"TELEGRAM_API_ID": "1", "TELEGRAM_API_HASH": "hash"},
            "TELEGRAM_API_ID, TELEGRAM_API_HASH and TELEGRAM_SESSION must be set together",
            id="telegram-without-session",
        ),
        pytest.param(
            {"TELEGRAM_API_ID": "one", "TELEGRAM_API_HASH": "hash", "TELEGRAM_SESSION": "s"},
            "TELEGRAM_API_ID must be a number",
            id="telegram-invalid-api-id",
        ),
        pytest.param(
            {"BLUESKY_PDS_URL": "not-a-url"},
            "BLUESKY_PDS_URL must be an http or https URL",
            id="bluesky-invalid-pds-url",
        ),
        pytest.param(
            {"JWT_SECRET": None, "DATABASE_URL": _REMOTE_DB},
            "JWT_SECRET must be set",
            id="default-secret-on-remote-db",
        ),
        pytest.param(
            {"JWT_SECRET": None, "DATABASE_URL": "postgresql:///db"},
            "JWT_SECRET must be set",
            id="default-secret-on-unparseable-host",
        ),
        pytest.param(
            {**_DEPLOYED, "COOKIE_SECURE": None},
            "COOKIE_SECURE must be true",
            id="remote-db-without-secure-cookies",
        ),
        pytest.param(
            {"COOKIE_SECURE": "true", "API_URL": None},
            "API_URL must name the public API",
            id="deployed-localhost-api-url",
        ),
    ],
)
def test_settings_refuse(monkeypatch, env, message):
    with pytest.raises(ValidationError, match=message):
        _settings(monkeypatch, env)


@pytest.mark.parametrize(
    ("extra_env", "expected_flags"),
    [
        pytest.param(
            {},
            ["--proxy-headers", "--forwarded-allow-ips=*"],
            id="default-behind-proxy",
        ),
        pytest.param(
            {"UVICORN_FORWARDED_ALLOW_IPS": "127.0.0.1"},
            ["--proxy-headers", "--forwarded-allow-ips=127.0.0.1"],
            id="loopback-proxy",
        ),
        pytest.param(
            {"UVICORN_FORWARDED_ALLOW_IPS": "10.0.0.0/8,172.16.0.0/12"},
            ["--proxy-headers", "--forwarded-allow-ips=10.0.0.0/8,172.16.0.0/12"],
            id="cidr-proxy-list",
        ),
        pytest.param(
            {"UVICORN_FORWARDED_ALLOW_IPS": ""},
            ["--no-proxy-headers"],
            id="empty-disables-proxy-headers",
        ),
        pytest.param(
            {"TRUSTED_PROXY_HOPS": "0"},
            ["--no-proxy-headers"],
            id="zero-hops-disables-proxy-headers",
        ),
    ],
)
def test_entrypoint_uvicorn_proxy_flags(tmp_path: Path, extra_env, expected_flags):
    stub = tmp_path / "uvicorn"
    stub.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n", encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)

    env = {"PATH": f"{tmp_path}:{os.environ.get('PATH', '/usr/bin:/bin')}", **extra_env}
    proc = subprocess.run(
        ["/bin/sh", str(_ENTRYPOINT), "api"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    argv = proc.stdout.splitlines()
    assert argv[:5] == ["app.main:app", "--host", "0.0.0.0", "--port", "8000"]
    assert argv[5:] == expected_flags
