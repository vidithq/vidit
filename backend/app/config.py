import math
from typing import Literal
from urllib.parse import urlparse

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings

from app.core.terms import TermsDocument, read_terms_document

DEFAULT_JWT_SECRET = "changeme-in-production"
DEFAULT_CORS_ORIGIN_REGEX = r"^https?://localhost:\d+$"
DEFAULT_RESET_LINK_TTL_MINUTES = 15
DEFAULT_X_BOT_HANDLE = "viditbot"
LOCAL_DB_HOSTS = {"localhost", "127.0.0.1", "::1"}


class Settings(BaseSettings):
    database_url: str = "postgresql://vision:vision@localhost:5432/vision"
    jwt_secret: str = DEFAULT_JWT_SECRET
    jwt_expire_minutes: int = 60 * 24 * 7  # 7 days
    storage_backend: Literal["s3", "local"] = "local"
    aws_region: str = ""
    s3_bucket: str = ""
    # Optional custom S3-compatible endpoint (e.g. https://s3.example.com).
    # Empty uses boto3's default AWS endpoint for ``aws_region``.
    s3_endpoint_url: str = ""
    # Optional separate bucket for temporary archive-import staging objects
    # (``archive-imports/``). Empty defaults to ``s3_bucket``.
    s3_staging_bucket: str = ""
    # Bare hostname serving media over HTTPS (no scheme, no path).
    media_public_host: str = ""
    # Optional comma-separated bare hostnames accepted alongside
    # ``media_public_host`` during a media-host transition.
    media_legacy_hosts: str = ""
    aws_access_key_id: str = ""
    aws_secret_access_key: str = ""
    local_storage_dir: str = ".local-storage"
    max_image_size: int = 10 * 1024 * 1024  # 10 MB
    # 95 MiB, not 100: a max-size video plus multipart overhead stays under a
    # 100 MB reverse-proxy or CDN request body cap.
    max_video_size: int = 95 * 1024 * 1024
    # Per-event cap on inline proof images displayed in a proof body.
    max_proof_images_per_event: int = 10
    # Approval requests one analyst may send in a trailing 24 hours, resolved ones included, so
    # declining and asking again does not lift the cap.
    approval_request_daily_cap: int = 20
    cors_origins: str = "http://localhost:3000,http://localhost:3001,http://localhost:3002"
    # Extra origin regex OR'd with `cors_origins`. The default allows every
    # `localhost:<port>` for concurrent dev frontends and is dropped on a
    # non-local deployment (see `effective_cors_origin_regex`): with
    # `allow_credentials=True` it would let any localhost page read
    # authenticated responses. An operator-set pattern is always honoured.
    cors_origin_regex: str = DEFAULT_CORS_ORIGIN_REGEX
    # Cookie auth: SameSite=none + Secure when frontend and backend are on
    # different registrable domains; lax + insecure is enough locally.
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    cookie_domain: str = ""  # empty → host-only cookie (recommended)
    # Master switch for the shared slowapi limiter (app/ratelimit.py). Limits are
    # per-endpoint decorators with no global floor; set false in backend/.env to
    # silence them all during local dev.
    rate_limit_enabled: bool = True
    # Level of the ``app.*`` loggers (``observability.configure_logging``).
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    # Trusted proxy hops in front of the backend. The rate-limit key
    # (``app.ratelimit.rate_limit_key``) picks the ``X-Forwarded-For`` entry at
    # ``-trusted_proxy_hops``: 1 for one reverse proxy in front of the backend,
    # plus one per extra trusted proxy. Set 0 when no reverse proxy sits in
    # front so ``X-Forwarded-For`` is ignored and ``request.client.host`` is
    # read directly.
    trusted_proxy_hops: int = 1
    # Header the edge proxy overwrites with the client IP on every request, for
    # a proxy that overwrites ``X-Forwarded-For`` instead of appending to it.
    # Takes precedence over ``trusted_proxy_hops`` when set. Empty: unused.
    client_ip_header: str = ""

    # Transactional email. `console` logs instead of sending; `resend` needs
    # RESEND_API_KEY and EMAIL_FROM; `smtp` needs SMTP_HOST and EMAIL_FROM.
    email_provider: Literal["console", "resend", "smtp"] = "console"
    resend_api_key: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    email_from: str = ""
    email_from_name: str = "Vidit"

    # Notification emails sent in any trailing 24 hours, in total and per
    # recipient. Auth emails are sent inline and never counted against these
    # caps, reserving sending quota headroom for them.
    notification_email_daily_cap: int = 50
    notification_email_daily_cap_per_user: int = 10
    # Notification emails one actor's actions queue in any trailing 24 hours,
    # so one analyst cannot spend the total cap on everyone else's behalf.
    notification_email_daily_cap_per_actor: int = 10

    # Recipient of the "new content report" notification. Unset sends nothing
    # (reports still queue for the admin console). One address: fan-out is the
    # mail provider's job.
    report_notify_email: str | None = None

    # Public frontend origin for links in emails: absolute URL, no trailing slash.
    frontend_url: str = "http://localhost:3000"
    # Public API base, the value of the frontend's ``NEXT_PUBLIC_API_URL``: the
    # one-click ``List-Unsubscribe`` URL of a notification email posts to it.
    api_url: str = "http://localhost:8000/api/v1"

    # Reset token TTL (minutes). Short to bound the value of an intercepted
    # email. The registration confirmation TTL is in services/registration.py.
    password_reset_token_minutes: int = DEFAULT_RESET_LINK_TTL_MINUTES

    # Markdown file of the instance's Terms of Service, its version in the front matter. Empty:
    # the instance has no terms and asks nobody to accept any.
    terms_file: str = ""

    # Comma-separated emails auto-promoted to is_admin on login/register. Empty
    # promotes nobody.
    admin_emails: str = ""

    # X API (docs/ingestion.md). Every read of an X post needs the app's bearer
    # token; empty means no X post can be imported. Reading mentions also needs
    # the bot's numeric user id (stored to skip a lookup per run); empty means
    # the worker skips the catch-up. Replies need all four OAuth 1.0a credentials;
    # empty means mentions are processed but nothing is posted.
    x_bot_bearer_token: str = ""
    x_bot_user_id: str = ""
    # The bot's handle, stripped from stored proof text. Configurable so a
    # staging bot or rename cannot leak the tag into proofs.
    x_bot_handle: str = DEFAULT_X_BOT_HANDLE
    x_api_consumer_key: str = ""
    x_api_consumer_secret: str = ""
    x_bot_access_token: str = ""
    x_bot_access_token_secret: str = ""
    # Whether the X Account Activity webhook is live in this deployment. While
    # false, a mention the catch-up queues raises no gap warning.
    x_webhook_enabled: bool = False
    # Whether the X API v2 filtered stream runs in the worker. When true, the
    # worker streams linked and guarded public mentions in real time and limits
    # catch-up pulls to linked accounts via recent search instead of /mentions.
    x_stream_enabled: bool = False
    # Billed-spend ceilings on replies. Anyone can tag the bot and each reply is
    # billed, so the window posts at most this many replies (success + failure),
    # in total and per author; past a ceiling the detection still lands but the
    # reply is skipped and logged. The window is the trailing hour read from the
    # ledger, not per pass (the worker drains every few seconds).
    bot_max_replies_per_hour: int = 40
    bot_max_replies_per_author_per_hour: int = 10
    # Separate trailing-hour ceiling for one-time ``no_account`` replies so a
    # burst of non-linked mentions cannot spend the linked-analyst reply budget.
    bot_max_no_account_replies_per_hour: int = 10

    # Bluesky bot (docs/ingestion.md). Polling mentions and posting replies require
    # both the bot handle and an App Password; leaving both empty disables the bot.
    bluesky_bot_handle: str = ""
    bluesky_bot_app_password: str = ""
    bluesky_pds_url: str = "https://bsky.social"

    # Optional Telegram account (docs/ingestion.md) that reads the media the public embed
    # withholds. ``scripts/create_telegram_session.py`` prints the session, which grants full
    # access to the account. Set all three or none.
    telegram_api_id: str = ""
    telegram_api_hash: str = ""
    telegram_session: str = ""

    # Optional external geolocation assist provider. Both URL and secret must be
    # set together; empty leaves the integration disabled. When
    # geolocation_assist_allowed_usernames is non-empty, only site admins and
    # listed usernames (case-insensitive) can view or start assist runs.
    geolocation_assist_url: str = ""
    geolocation_assist_secret: str = ""
    geolocation_assist_allowed_usernames: str = ""
    geolocation_assist_daily_geolocate_limit: int = 2
    geolocation_assist_daily_prove_limit: int = 10
    # Optional instance-wide UTC-day cap across all assist runs (0 disables the cap).
    geolocation_assist_global_daily_cap: int = 0
    # Optional monthly spend ceiling in USD across all assist runs (0 disables the cap).
    geolocation_assist_monthly_budget_usd: float = 0.0

    model_config = {"env_file": ".env"}

    @property
    def terms(self) -> TermsDocument | None:
        return read_terms_document(self.terms_file) if self.terms_file else None

    @property
    def admin_emails_list(self) -> list[str]:
        return [e.strip().lower() for e in self.admin_emails.split(",") if e.strip()]

    @property
    def geolocation_assist_allowlist(self) -> frozenset[str]:
        return frozenset(
            u.strip().lower()
            for u in self.geolocation_assist_allowed_usernames.split(",")
            if u.strip()
        )

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def effective_media_public_host(self) -> str:
        return self.media_public_host.strip().lower()

    @property
    def media_legacy_hosts_tuple(self) -> tuple[str, ...]:
        return tuple(h.strip().lower() for h in self.media_legacy_hosts.split(",") if h.strip())

    @property
    def effective_cors_origin_regex(self) -> str:
        """`cors_origin_regex`, minus the shipped localhost default on a
        non-local deployment. With `allow_credentials=True` that default would
        let any localhost page make credentialed reads against the API (writes
        stay blocked by the CSRF token). Only the exact shipped default is
        dropped: an operator-set pattern is always honoured."""
        if self.cors_origin_regex != DEFAULT_CORS_ORIGIN_REGEX or self.database_is_local:
            return self.cors_origin_regex
        return ""

    @property
    def database_is_local(self) -> bool:
        host = urlparse(self.database_url).hostname
        return host is not None and host.lower() in LOCAL_DB_HOSTS

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, v: object) -> object:
        return v.upper() if isinstance(v, str) else v

    @field_validator("trusted_proxy_hops", mode="after")
    @classmethod
    def _validate_trusted_proxy_hops(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"TRUSTED_PROXY_HOPS must be 0 or greater (got {v})")
        return v

    @field_validator("database_url", mode="after")
    @classmethod
    def _normalize_postgres_scheme(cls, v: str) -> str:
        # Hosted Postgres providers sometimes inject postgres://; SQLAlchemy 2 needs postgresql://.
        if v.startswith("postgres://"):
            return "postgresql://" + v.removeprefix("postgres://")
        return v

    @model_validator(mode="after")
    def _validate_deployment_auth(self) -> "Settings":
        if self.database_is_local:
            return self
        host = urlparse(self.database_url).hostname
        if self.jwt_secret == DEFAULT_JWT_SECRET:
            raise ValueError(
                f"JWT_SECRET must be set to a non-default value when DATABASE_URL "
                f"points to a non-local host (got {host!r}). Refusing to start with "
                f"the placeholder secret."
            )
        if not self.cookie_secure:
            raise ValueError(
                f"COOKIE_SECURE must be true when DATABASE_URL points to a "
                f"non-local host (got {host!r}). A non-local deployment must "
                f"set COOKIE_SECURE=true so the session cookie is never sent "
                f"over plaintext."
            )
        return self

    @model_validator(mode="after")
    def _validate_api_url(self) -> "Settings":
        # COOKIE_SECURE marks a deployment: a localhost API_URL there would put a dead
        # one-click unsubscribe URL in every email.
        host = urlparse(self.api_url).hostname
        if self.cookie_secure and (host is None or host.lower() in LOCAL_DB_HOSTS):
            raise ValueError(
                f"API_URL must name the public API when COOKIE_SECURE is true (got "
                f"{self.api_url!r}): the unsubscribe links in emails post to it."
            )
        return self

    @model_validator(mode="after")
    def _validate_terms_file(self) -> "Settings":
        if self.terms_file:
            read_terms_document(self.terms_file)
        return self

    @model_validator(mode="after")
    def _validate_x_bot_config(self) -> "Settings":
        if self.x_bot_user_id and not self.x_bot_bearer_token:
            raise ValueError(
                "X_BOT_USER_ID needs X_BOT_BEARER_TOKEN; refusing a half-configured mentions read."
            )
        write_creds = (
            self.x_api_consumer_key,
            self.x_api_consumer_secret,
            self.x_bot_access_token,
            self.x_bot_access_token_secret,
        )
        if any(write_creds) and not all(write_creds):
            raise ValueError(
                "The four X OAuth 1.0a settings (X_API_CONSUMER_KEY, "
                "X_API_CONSUMER_SECRET, X_BOT_ACCESS_TOKEN, "
                "X_BOT_ACCESS_TOKEN_SECRET) must be set together; refusing a "
                "half-configured reply writer."
            )
        return self

    @model_validator(mode="after")
    def _validate_bluesky_bot_config(self) -> "Settings":
        bluesky_pair = (
            self.bluesky_bot_handle.strip(),
            self.bluesky_bot_app_password.strip(),
        )
        if any(bluesky_pair) and not all(bluesky_pair):
            raise ValueError(
                "BLUESKY_BOT_HANDLE and BLUESKY_BOT_APP_PASSWORD must be set together; "
                "refusing a half-configured Bluesky bot."
            )
        pds = self.bluesky_pds_url.strip()
        parsed = urlparse(pds)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise ValueError(
                f"BLUESKY_PDS_URL must be an http or https URL with a hostname (got {pds!r})"
            )
        return self

    @model_validator(mode="after")
    def _validate_telegram_config(self) -> "Settings":
        telegram = (
            self.telegram_api_id.strip(),
            self.telegram_api_hash.strip(),
            self.telegram_session.strip(),
        )
        if any(telegram) and not all(telegram):
            raise ValueError(
                "TELEGRAM_API_ID, TELEGRAM_API_HASH and TELEGRAM_SESSION must be set together; "
                "refusing a half-configured Telegram account."
            )
        if telegram[0] and not (telegram[0].isascii() and telegram[0].isdigit()):
            raise ValueError("TELEGRAM_API_ID must be a number.")
        return self

    @model_validator(mode="after")
    def _validate_geolocation_assist_config(self) -> "Settings":
        assist_pair = (
            self.geolocation_assist_url.strip(),
            self.geolocation_assist_secret.strip(),
        )
        if any(assist_pair) and not all(assist_pair):
            raise ValueError(
                "GEOLOCATION_ASSIST_URL and GEOLOCATION_ASSIST_SECRET must be set together; "
                "refusing a half-configured geolocation assist provider."
            )
        if (
            not math.isfinite(self.geolocation_assist_monthly_budget_usd)
            or self.geolocation_assist_monthly_budget_usd < 0
        ):
            raise ValueError("GEOLOCATION_ASSIST_MONTHLY_BUDGET_USD must be a finite number >= 0.")
        return self

    @model_validator(mode="after")
    def _validate_email_config(self) -> "Settings":
        if self.email_provider == "console":
            return self
        missing: list[str] = []
        if not self.email_from.strip():
            missing.append("EMAIL_FROM")
        if self.email_provider == "smtp" and not self.smtp_host.strip():
            missing.append("SMTP_HOST")
        if missing:
            raise ValueError(
                f"EMAIL_PROVIDER={self.email_provider} requires non-empty {', '.join(missing)}"
            )
        if self.email_provider == "smtp" and not (1 <= self.smtp_port <= 65535):
            raise ValueError(f"SMTP_PORT must be between 1 and 65535 (got {self.smtp_port})")
        return self

    @model_validator(mode="after")
    def _validate_storage_config(self) -> "Settings":
        host = self.media_public_host.strip()
        if host and ("/" in host or "://" in host):
            raise ValueError(
                "MEDIA_PUBLIC_HOST must be a bare hostname without scheme or path "
                f"(got {self.media_public_host!r})"
            )
        for raw_host in self.media_legacy_hosts.split(","):
            host = raw_host.strip()
            if host and ("/" in host or "://" in host):
                raise ValueError(
                    "MEDIA_LEGACY_HOSTS entries must be bare hostnames without scheme or path "
                    f"(got {host!r})"
                )
        if self.storage_backend == "s3":
            missing = [
                name
                for name, value in (("s3_bucket", self.s3_bucket), ("aws_region", self.aws_region))
                if not value
            ]
            if missing:
                raise ValueError(
                    f"STORAGE_BACKEND=s3 requires non-empty {', '.join(missing).upper()}"
                )
            endpoint = self.s3_endpoint_url.strip()
            if endpoint:
                parsed = urlparse(endpoint)
                if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
                    raise ValueError(
                        "S3_ENDPOINT_URL must be an http or https URL with a hostname "
                        f"(got {self.s3_endpoint_url!r})"
                    )
        else:
            if not self.database_is_local or self.cookie_secure:
                raise ValueError(
                    "STORAGE_BACKEND=local is only for local development; a deployment must "
                    "set STORAGE_BACKEND=s3 with S3_BUCKET and AWS_REGION."
                )
            if self.s3_bucket:
                raise ValueError(
                    "S3_BUCKET is set but STORAGE_BACKEND is not 's3'; refusing to ship a "
                    "half-configured storage layer. Set STORAGE_BACKEND=s3 or unset S3_BUCKET."
                )
        return self


settings = Settings()
