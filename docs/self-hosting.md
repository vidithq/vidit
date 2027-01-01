# Self-hosting Vidit

Run a Vidit instance from two container images (`backend/Dockerfile` and `frontend/Dockerfile`), PostgreSQL 16 with PostGIS 3, S3-compatible object storage, an outbound email provider, a TLS-terminating reverse proxy, and a daily scheduler.

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef store fill:#0b5c5b,stroke:#083f3e,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`client and edge`"]:::spec
    l2["`scheduled and background roles`"]:::shared
    l3["`HTTP services`"]:::core
    l4[("`data and external services`")]:::store
    l1 ~~~ l2 ~~~ l3 ~~~ l4
  end

  browser["`**browser**
  HTTPS requests and direct uploads`"]:::spec
  proxy["`**reverse proxy**
  TLS termination and X-Forwarded-For`"]:::spec

  subgraph runtime [Container runtime]
    direction TB
    frontend["`**frontend**
    Next.js standalone (:3000)`"]:::core
    backend["`**backend (api)**
    FastAPI on uvicorn (:8000)`"]:::core
    migrate["`**migrate**
    one-shot alembic upgrade head`"]:::shared
    worker["`**worker**
    emails, archive imports, bot, reapers`"]:::shared
    sync["`**sync-conflicts**
    daily conflict catalog sync`"]:::shared
  end

  postgres[("`**PostgreSQL 16 + PostGIS 3**
  postgis/postgis:16-3.4`")]:::store
  storage[("`**S3-compatible storage + CDN**
  versioned, Object Lock, CORS`")]:::store
  mail[("`**outbound email**
  SMTP or HTTP mail API`")]:::store
  backups[("`**off-host backups**
  daily pg_dump archives`")]:::store

  browser -->|"HTML and API"| proxy
  browser -->|"media reads and presigned POST"| storage
  proxy -->|"frontend host"| frontend
  proxy -->|"API host"| backend
  frontend -->|"SSR public reads"| backend
  frontend -->|"share-card images"| storage
  backend --> postgres
  backend --> storage
  backend --> mail
  migrate --> postgres
  worker --> postgres
  worker --> storage
  worker --> mail
  sync --> postgres
  postgres -->|"daily dump"| backups
```

All four backend roles (`api`, `migrate`, `worker`, `sync-conflicts`) run from the single image built by [`backend/Dockerfile`](../backend/Dockerfile) via [`backend/entrypoint.sh`](../backend/entrypoint.sh). The frontend runs as a standalone Node.js server built by [`frontend/Dockerfile`](../frontend/Dockerfile).

## Required services

| Service | Requirement | Notes and examples |
|---|---|---|
| PostgreSQL 16 + PostGIS 3 | Stock `postgis/postgis:16-3.4` extensions: `postgis`, `postgis_topology`, `postgis_tiger_geocoder`, `fuzzystrmatch`, `unaccent`, `pg_trgm` | Pin `pg_dump` and `pg_restore` to major version 16 so dumps restore without format mismatches ([`engineering.md`](engineering.md#deployment)). |
| S3-compatible object storage + CDN | Versioning, Object Lock, public HTTPS read host, CORS for `GET`/`HEAD` and presigned `POST`, lifecycle expiry, prefix-scoped credentials, and off-region replication | Any S3-compatible store and CDN that meets [Object storage requirements](#object-storage-requirements). Set `S3_ENDPOINT_URL` for non-AWS providers. |
| Outbound transactional email | Verified sending domain (SPF, DKIM, DMARC) with daily quota headroom above `NOTIFICATION_EMAIL_DAILY_CAP` for inline auth mail | Requires an SMTP or HTTP mail provider; configure `EMAIL_PROVIDER` to `smtp` (recommended) or `resend` for production delivery, or `console` for local stdout. |
| Reverse proxy | Terminates TLS for frontend and API hosts, appends the connecting client IP to `X-Forwarded-For`, allows request bodies up to `MAX_VIDEO_SIZE` plus multipart overhead | Examples: Caddy, Nginx, HAProxy, or a managed load balancer. Exclude the API host from bot challenges so frontend SSR share-card fetches succeed. |
| Scheduler | Runs `sync-conflicts` once per day and takes daily off-host database dumps | Host cron, a systemd timer, or a container orchestrator cron job invoking the backend image with `sync-conflicts`. |

## Domain, cookie, and CSRF constraints

On login, the backend issues two cookies: `vidit_session` (`HttpOnly`, carrying the JWT) and `vidit_csrf` (readable from JavaScript). Frontend JavaScript (`frontend/src/lib/api.ts`) reads `vidit_csrf` and sends it in `X-CSRF-Token` on every `POST`, `PUT`, `PATCH`, and `DELETE` request. The frontend proxy (`frontend/src/proxy.ts`) also checks for `vidit_csrf` on protected routes and redirects unauthenticated requests to `/login`.

Because the frontend host must read `vidit_csrf` issued by the API host, deploy the frontend and API in one of two layouts:

| Layout | Frontend origin | API base URL | Cookie and CORS settings |
|---|---|---|---|
| Shared parent domain (recommended) | `https://example.org` or `https://app.example.org` | `https://api.example.org/api/v1` | `COOKIE_DOMAIN=.example.org`, `COOKIE_SECURE=true`, `COOKIE_SAMESITE=lax`, `CORS_ORIGINS=https://example.org` |
| Single origin via path routing | `https://example.org` | `https://example.org/api/v1` | `COOKIE_DOMAIN=` (empty, host-only cookie), `COOKIE_SECURE=true`, `COOKIE_SAMESITE=lax`, `CORS_ORIGINS=https://example.org` |

If the frontend and API use separate registrable domains without a shared parent domain, frontend JavaScript cannot read the API's `vidit_csrf` cookie. Protected pages redirect to `/login`, and mutating browser requests fail with `403 CSRF token missing or invalid`.

Configure reverse-proxy trust to match your topology:

- Set `TRUSTED_PROXY_HOPS` to the exact number of trusted reverse proxies appending to `X-Forwarded-For`. Setting a value higher than the real hop count causes rate limiting (`backend/app/ratelimit.py`) to read the client-supplied leftmost address. If your edge reverse proxy overwrites a single header with the client IP on every request (for example `X-Real-IP`), set `CLIENT_IP_HEADER` to that header name; it takes precedence over `TRUSTED_PROXY_HOPS`.
- Disable bot challenges and interactive interstitials on the API host so server-side share-card fetches (`frontend/src/app/_og/data.ts`) receive JSON payloads.

## Object storage requirements

Configure your S3-compatible bucket and media delivery host to meet these requirements before starting the backend:

1. Enable bucket versioning and Object Lock to protect archived evidence against accidental deletion.
2. Serve bucket objects over HTTPS from a dedicated media hostname (CDN or bucket endpoint). Pass that bare hostname as `MEDIA_PUBLIC_HOST` to the backend and as `NEXT_PUBLIC_MEDIA_HOST` in the frontend runtime environment.
3. Configure bucket CORS to allow `GET`, `HEAD`, and browser presigned `POST` requests from `FRONTEND_URL`, allowing the `Content-Type` request header and exposing the `ETag` response header.
4. Add lifecycle rules that abort incomplete multipart uploads after 7 days bucket-wide and expire current objects and noncurrent versions under `archive-imports/` after 7 days (temporary assist input packages are also stored under `archive-imports/assist/`). To keep temporary staging objects out of an Object-Locked media bucket, set `S3_STAGING_BUCKET` to a separate bucket with the 7-day `archive-imports/` expiry rule.
5. Issue credentials scoped to object permissions across six prefixes: `uploads/`, `proof/`, `archive-imports/`, `detected/`, `avatars/`, and `assist/`. For example, attach an IAM or bucket policy restricted to those prefixes in the target bucket.
6. Replicate `uploads/`, `proof/`, `detected/`, `avatars/`, and `assist/` to a replica bucket in another region with delete-marker replication turned off. Exclude `archive-imports/` from replication.

### Migrating between media hosts

To move an existing instance from one media host to another without breaking stored proof images, thumbnails, or share cards:

1. Set `MEDIA_LEGACY_HOSTS` on the backend to the previous bare hostname and restart the frontend with `NEXT_PUBLIC_MEDIA_HOST` set to the new bare hostname and `NEXT_PUBLIC_LEGACY_MEDIA_HOST` set to the previous bare hostname.
2. Deploy the rebuilt frontend so `next/image`, proof image sanitization (`frontend/src/lib/proofHtml.ts`), and share-card image fetches (`frontend/src/app/_og/data.ts`) accept both hosts.
3. Switch the backend to the new storage host (`MEDIA_PUBLIC_HOST`, plus `S3_ENDPOINT_URL` if moving S3 providers) and backfill stored media URLs.
4. Remove `MEDIA_LEGACY_HOSTS` from the backend, remove `NEXT_PUBLIC_LEGACY_MEDIA_HOST` from the frontend environment, and restart the frontend once no stored records reference the previous host.

## Terms of Service

To make analysts accept Terms of Service, write them in a Markdown file that opens with its version:

```markdown
---
version: "1.0"
---

## Purpose

Your text.
```

1. Mount the file in every backend role, and set `TERMS_FILE` to its path inside the container.
2. Restart `api` and `worker`. Both read the file once, at startup.

`/terms` displays the text, and [`api.md`](api.md#terms-of-service) describes what an account can do before it accepts. To ask every analyst again, publish a file with a new `version`. Keep the earlier files as the record of what analysts accepted.

The text accepts the Markdown that a proof accepts, without images. Links must be absolute `http` or `https` URLs.

## Environment variables by role

All four backend roles (`api`, `migrate`, `worker`, `sync-conflicts`) import `app.config.settings` at startup and run the same deployment validators. Pass the shared backend environment to every backend role.

### Shared backend startup (`api`, `migrate`, `worker`, `sync-conflicts`)

| Variable | Required | Default | Description |
|---|---|---|---|
| `DATABASE_URL` | Yes | `postgresql://vision:vision@localhost:5432/vision` | PostgreSQL connection string (`postgres://` normalizes to `postgresql://`). Non-local hosts activate production startup checks. |
| `JWT_SECRET` | Yes (non-local DB) | `changeme-in-production` | Random secret (`openssl rand -hex 32`) signing session JWTs and email unsubscribe tokens. Startup fails if left at default on a non-local database. |
| `COOKIE_SECURE` | Yes (`true` on non-local DB) | `false` | Marks session and CSRF cookies `Secure`. Startup fails if `false` on a non-local database. |
| `API_URL` | Yes (when `COOKIE_SECURE=true`) | `http://localhost:8000/api/v1` | Public API base URL including `/api/v1`, used for one-click `List-Unsubscribe` headers. Startup fails if it points to localhost when `COOKIE_SECURE=true`. |
| `TERMS_FILE` | No | Empty | Path of the [Terms of Service](#terms-of-service) file inside the container. Startup fails if the file is missing or malformed. Empty means the instance has no terms. |
| `LOG_LEVEL` | No | `INFO` | Application logger threshold: `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`. |

### `api` role

In addition to the shared startup variables, `api` uses the variables below. Object storage and email variables are shared with `worker`.

| Variable | Required | Default | Description |
|---|---|---|---|
| `PORT` | No | `8000` | Listen port for uvicorn inside the backend container. |
| `JWT_EXPIRE_MINUTES` | No | `10080` | Session cookie and JWT lifetime in minutes (7 days). |
| `COOKIE_SAMESITE` | No | `lax` | `SameSite` cookie attribute: `lax`, `strict`, or `none`. |
| `COOKIE_DOMAIN` | Conditional | Empty (host-only) | Shared parent domain (for example `.example.org`) when frontend and API run on separate subdomains. |
| `CORS_ORIGINS` | Yes (production) | `http://localhost:3000,...` | Comma-separated allowed frontend origins (not a JSON list). |
| `CORS_ORIGIN_REGEX` | No | `^https?://localhost:\d+$` | Optional regex OR'd with `CORS_ORIGINS`. The shipped localhost default drops automatically on non-local databases. |
| `TRUSTED_PROXY_HOPS` | No | `1` | Count of trusted reverse proxies appending to `X-Forwarded-For`. |
| `CLIENT_IP_HEADER` | No | Empty | Single-value header overwritten by the edge proxy with the client IP (for example `X-Real-IP`); takes precedence over `TRUSTED_PROXY_HOPS` when set. |
| `UVICORN_FORWARDED_ALLOW_IPS` | No | `*` (disabled when empty or when `TRUSTED_PROXY_HOPS=0` and unset) | Trusted reverse-proxy IP or CIDR passed to `uvicorn --forwarded-allow-ips` by `backend/entrypoint.sh` (for example `127.0.0.1` or the proxy subnet CIDR). Set empty to pass `--no-proxy-headers`. |
| `RATE_LIMIT_ENABLED` | No | `true` | Enables per-endpoint rate limits. |
| `FRONTEND_URL` | Yes (production) | `http://localhost:3000` | Public frontend origin with no trailing slash, used in outbound email links. |
| `PASSWORD_RESET_TOKEN_MINUTES` | No | `15` | Lifetime of password-reset links in minutes. |
| `ADMIN_EMAILS` | No | Empty | Comma-separated email addresses auto-promoted to `is_admin=true` on login or registration. |
| `STORAGE_BACKEND` | Yes (production: `s3`) | `local` | Media backend: `s3` or `local`. Setting `S3_BUCKET` with `local` fails startup. |
| `S3_BUCKET` | When `STORAGE_BACKEND=s3` | Empty | Bucket name for media uploads and derivatives. |
| `AWS_REGION` | When `STORAGE_BACKEND=s3` | Empty | Bucket region passed to the S3 client. |
| `S3_ENDPOINT_URL` | No | Empty | Custom S3-compatible endpoint URL (`http` or `https` with a hostname, for example `https://s3.example.com`). When empty, uses the standard AWS S3 endpoint for `AWS_REGION`. |
| `S3_STAGING_BUCKET` | No | Empty | Optional separate bucket for temporary `archive-imports/` staging uploads so staging objects can live outside an Object-Locked media bucket. Defaults to `S3_BUCKET`. |
| `MEDIA_PUBLIC_HOST` | No | Empty | Bare public media hostname (no scheme or path) for stored media URLs and proof image pinning. When empty, falls back to the bucket endpoint. |
| `MEDIA_LEGACY_HOSTS` | No | Empty | Optional comma-separated bare hostnames accepted alongside `MEDIA_PUBLIC_HOST` during a media-host migration. |
| `AWS_ACCESS_KEY_ID` | Conditional | Empty | S3 access key ID (omit when using host identity or instance roles). |
| `AWS_SECRET_ACCESS_KEY` | Conditional | Empty | S3 secret access key (omit when using host identity or instance roles). |
| `LOCAL_STORAGE_DIR` | When `STORAGE_BACKEND=local` | `.local-storage` | Local directory for offline development storage. |
| `EMAIL_PROVIDER` | Yes (production: `smtp` or `resend`) | `console` | Outbound mail provider: `console` (stdout), `smtp` (recommended for production), or `resend` (HTTPS API). |
| `SMTP_HOST` | When `EMAIL_PROVIDER=smtp` | Empty | SMTP server hostname. |
| `SMTP_PORT` | No | `587` | SMTP server port (`1` to `65535`). |
| `SMTP_USERNAME` | No | Empty | Optional SMTP authentication username. |
| `SMTP_PASSWORD` | No | Empty | Optional SMTP authentication password. |
| `SMTP_USE_TLS` | No | `true` | Upgrades the SMTP connection with STARTTLS. |
| `SMTP_USE_SSL` | No | `false` | Uses implicit TLS on connect (typically port `465`); overrides `SMTP_USE_TLS` when `true`. |
| `RESEND_API_KEY` | When `EMAIL_PROVIDER=resend` | Empty | API key for the `resend` provider. |
| `EMAIL_FROM` | Yes (production) | See `backend/.env.example` | Sender address on a verified sending domain (for example `noreply@example.org`). |
| `EMAIL_FROM_NAME` | No | `Vidit` | Display name paired with `EMAIL_FROM`. |
| `REPORT_NOTIFY_EMAIL` | No | Empty | Single recipient address notified whenever a content report is filed. |
| `MAX_IMAGE_SIZE` | No | `10485760` | Maximum image upload size in bytes (10 MiB). |
| `MAX_VIDEO_SIZE` | No | `99614720` | Maximum video upload size in bytes (95 MiB). |
| `MAX_PROOF_IMAGES_PER_EVENT` | No | `10` | Maximum inline proof images per event. |
| `APPROVAL_REQUEST_DAILY_CAP` | No | `20` | Maximum approval requests per analyst in a trailing 24-hour window. |
| `TELEGRAM_API_ID` | Optional | Empty | API ID of the [Telegram account](#telegram-account) that reads withheld post media (also read by `worker`). |
| `TELEGRAM_API_HASH` | Optional | Empty | API hash of the Telegram account (also read by `worker`). |
| `TELEGRAM_SESSION` | Optional | Empty | Signed-in session of the Telegram account (also read by `worker`). Set all three Telegram variables together or leave all three empty. |
| `GEOLOCATION_ASSIST_URL` | Optional | Empty | Base URL of an external geolocation assist service. Must be set together with `GEOLOCATION_ASSIST_SECRET`. |
| `GEOLOCATION_ASSIST_SECRET` | Optional | Empty | Shared secret for geolocation assist requests. Must be set together with `GEOLOCATION_ASSIST_URL`. |
| `GEOLOCATION_ASSIST_ALLOWED_USERNAMES` | Optional | Empty | Comma-separated case-insensitive usernames allowed to run and view assist runs (empty allows all authenticated users). |
| `GEOLOCATION_ASSIST_DAILY_GEOLOCATE_LIMIT` | No | `2` | Per-user daily geolocate assist cap. |
| `GEOLOCATION_ASSIST_DAILY_PROVE_LIMIT` | No | `10` | Per-user daily prove assist cap. |
| `GEOLOCATION_ASSIST_GLOBAL_DAILY_CAP` | No | `0` | Optional global UTC-day cap across all assist runs (`0` disables the cap). |
| `GEOLOCATION_ASSIST_MONTHLY_BUDGET_USD` | No | `0` | Optional monthly spend ceiling in USD across all assist runs (`0` disables the cap). |

### `worker` role (queues, reapers, and optional X bot)

`worker` listens on no port, requires the shared startup, storage (`STORAGE_BACKEND` and bucket settings), and email (`EMAIL_PROVIDER`, `FRONTEND_URL`, `EMAIL_FROM`) variables, and reads the additional variables below.

| Variable | Required | Default | Description |
|---|---|---|---|
| `NOTIFICATION_EMAIL_DAILY_CAP` | No | `50` | Maximum queued notification emails sent in a trailing 24 hours. Keep below your mail provider's daily quota so inline auth emails have headroom. |
| `NOTIFICATION_EMAIL_DAILY_CAP_PER_USER` | No | `10` | Maximum notification emails per recipient in a trailing 24 hours. |
| `NOTIFICATION_EMAIL_DAILY_CAP_PER_ACTOR` | No | `10` | Maximum notification emails queued by one actor's actions in a trailing 24 hours. |
| `IMPORT_WORKER_ONCE` | No | Empty | Set to a non-empty value (for example `1`) to drain one pass and exit instead of polling continuously. |
| `X_BOT_BEARER_TOKEN` | Optional | Empty | X app-only bearer token. Every read of an X post uses it (paste import, link staging, archive chase, bot), and X bills each read. Empty means no X post can be imported. The daily 12:00 UTC mentions catch-up also needs `X_BOT_USER_ID`. |
| `X_BOT_USER_ID` | Optional | Empty | Numeric X user ID of the bot account. Requires `X_BOT_BEARER_TOKEN`. |
| `X_BOT_HANDLE` | No | `viditbot` | Bot handle without `@`, stripped from stored proof text (also read by `api` on webhook ingestion). |
| `X_API_CONSUMER_KEY` | Optional | Empty | OAuth 1.0a consumer key for posting bot replies. Set all four OAuth variables together or leave all four empty. |
| `X_API_CONSUMER_SECRET` | Optional | Empty | OAuth 1.0a consumer secret (also verifies HMAC/CRC on `POST /api/v1/webhooks/x` in `api`). |
| `X_BOT_ACCESS_TOKEN` | Optional | Empty | OAuth 1.0a bot access token. |
| `X_BOT_ACCESS_TOKEN_SECRET` | Optional | Empty | OAuth 1.0a bot access token secret. |
| `X_WEBHOOK_ENABLED` | No | `false` | Set to `true` after registering the X Account Activity webhook (`backend/scripts/manage_x_webhook.py`) so missed mentions log a warning. |
| `X_STREAM_ENABLED` | No | `false` | Set to `true` to receive real-time mentions over the X API v2 filtered stream (`x-stream-worker`) with viral conversation mutes and linked-only recent-search catch-up. Run one `worker` replica while enabled. |
| `BOT_MAX_REPLIES_PER_HOUR` | No | `40` | Trailing-hour cap on outbound X bot replies to linked accounts across all authors. |
| `BOT_MAX_REPLIES_PER_AUTHOR_PER_HOUR` | No | `10` | Trailing-hour cap on outbound X bot replies per linked author. |
| `BOT_MAX_NO_ACCOUNT_REPLIES_PER_HOUR` | No | `10` | Separate trailing-hour cap on one-time `no_account` replies to unlinked handles. |

### `migrate` and `sync-conflicts` roles

Both roles read only the [shared backend startup variables](#shared-backend-startup-api-migrate-worker-sync-conflicts):

- `migrate` runs `alembic upgrade head` and exits. Run it once before rolling out a release that adds migrations.
- `sync-conflicts` waits for Alembic head via `wait_for_schema_head`, runs one ongoing-conflicts sync pass ([`conflicts.md`](conflicts.md)), and exits. Run it once daily from your scheduler.

### `frontend` runtime and build arguments

Prebuilt container images are published on GitHub Container Registry for every tagged release:

- `ghcr.io/vidithq/vidit-backend:<tag>`
- `ghcr.io/vidithq/vidit-frontend:<tag>`

The frontend reads instance configuration from its runtime environment and injects it into the rendered HTML on each request, so one container image works for any deployment. Only `NEXT_PUBLIC_BUILD_VERSION` is passed at image build time.

| Variable | Stage | Required | Default | Description |
|---|---|---|---|---|
| `NEXT_PUBLIC_API_URL` | Runtime | Yes | None | Public API base URL including `/api/v1` (must match backend `API_URL`). |
| `NEXT_PUBLIC_MEDIA_HOST` | Runtime | Yes (production) | Empty | Bare public media hostname (no scheme or path) matching backend `MEDIA_PUBLIC_HOST` or bucket endpoint. Pins proof rendering and share-card image fetches. |
| `NEXT_PUBLIC_LEGACY_MEDIA_HOST` | Runtime | No | Empty | Optional second bare media hostname accepted alongside `NEXT_PUBLIC_MEDIA_HOST` during a media host migration. |
| `NEXT_PUBLIC_DEMO_VIDEO_URL` | Runtime | No | Empty | Landing-page demo video URL (embed URL or direct video file). When unset, the landing page shows a static placeholder. |
| `NEXT_PUBLIC_LEGAL_HOSTS` | Runtime | No | Empty | Optional JSON array of hosting providers displayed on `/legal` (`[{ name, role, address, site? }]`). When unset or invalid JSON, `/legal` displays a generic operator-configured notice. Valid `http` or `https` `site` URLs open in one click via `OutboundLink`. |
| `NEXT_PUBLIC_GOOGLE_MAP_TILES_API_KEY` | Runtime | No | Empty | Optional Google Map Tiles API key for the Satellite basemap preset. Restrict the key to your deployment's HTTP referrers and the Map Tiles API only. Tiles stream directly in the browser without server-side caching. When unset, Satellite uses EOX Sentinel-2 cloudless 2016. |
| `NEXT_PUBLIC_BUILD_VERSION` | Build | No | `git describe` or `dev` | Version string shown in the application version badge. |
| `PORT` | Runtime | No | `3000` | Listen port for the standalone Node.js server (`server.js`). |
| `HOSTNAME` | Runtime | No | `0.0.0.0` | Bind address for the standalone Node.js server. |

## Telegram account

Without an account, Vidit imports only the files that the public embed of a Telegram post serves. An account adds the files that the embed withholds, such as large videos. [Withheld Telegram media](ingestion.md#withheld-telegram-media) describes what the account reads.

1. Create a Telegram account with a dedicated phone number. Telegram can ban an account that it considers automated, so do not use a personal account.
2. Open `https://my.telegram.org/apps`, sign in with that number, and create an application to get the API ID and the API hash.
3. Run `uv run python scripts/create_telegram_session.py` in `backend/`, and answer the prompts.
4. Set `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` and `TELEGRAM_SESSION` on the `api` and `worker` roles, and restart them.

`TELEGRAM_SESSION` grants full access to the account, so store it as a secret. Create one session per deployment, because Telegram can revoke a session that connects from two IP addresses. If Telegram refuses the session, Vidit logs an error and imports only the files that the embed serves. To restore the account, create a new session.

An import of a large video holds the request open until the download ends. Set the read timeout of the reverse proxy to at least 120 seconds.

## Deploy with Docker Compose

[`docker-compose.prod.example.yml`](../docker-compose.prod.example.yml) defines a single-host production stack with `postgres`, `migrate`, `backend`, `worker`, `sync-conflicts`, and `frontend`.

1. Copy the reference file and create a local `.env` file populated with your secrets, hostnames, bucket settings, and email credentials:

   ```bash
   cp docker-compose.prod.example.yml docker-compose.prod.yml
   ```

2. Validate the resolved configuration:

   ```bash
   docker compose -f docker-compose.prod.yml config --quiet
   ```

3. Build the backend and frontend images:

   ```bash
   docker compose -f docker-compose.prod.yml build
   ```

4. Start PostgreSQL and run database migrations:

   ```bash
   docker compose -f docker-compose.prod.yml up -d postgres
   docker compose -f docker-compose.prod.yml run --rm migrate
   ```

5. Start the API, worker, and frontend services:

   ```bash
   docker compose -f docker-compose.prod.yml up -d backend worker frontend
   ```

6. Point your TLS-terminating reverse proxy at `127.0.0.1:3000` (frontend host) and `127.0.0.1:8000` (API host), or enable the commented `proxy` service inside the Compose file.

7. Schedule the daily conflict sync and off-host database dumps on the host (for example via cron or a systemd timer):

   ```bash
   docker compose -f docker-compose.prod.yml run --rm sync-conflicts
   ```

8. Verify the stack responds on `GET /health` at the API host, then bootstrap the first administrator account with `ADMIN_EMAILS` and an initial `InviteCode` ([`engineering.md`](engineering.md#observability-and-trust-stores)).

## Release upgrades and backups

Follow the release, `pg_dump` backup, and rollback procedures in [`engineering.md`](engineering.md#deployment).
