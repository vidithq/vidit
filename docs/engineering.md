# Engineering

A Vidit instance runs one backend image across four roles, a Next.js frontend, PostgreSQL 16 with PostGIS 3, S3-compatible media storage behind a CDN, and off-host database backup storage.

```mermaid
flowchart TB
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef store fill:#0b5c5b,stroke:#083f3e,color:#ffffff

  reader["`**browser**`"]:::spec --> front["`**frontend**
  Next.js App Router, proxy.ts auth wall`"]:::spec --> api["`**api** role
  FastAPI on uvicorn; migrate runs before release`"]:::core

  worker["`**worker** role
  notification_deliveries, archive_import_jobs thread, bot_mentions, catch-up, hourly reapers`"]:::shared
  conf["`**sync-conflicts** role
  daily sync_conflicts.py`"]:::shared

  db[("`**PostgreSQL 16 + PostGIS 3**`")]:::store
  s3[("`**media bucket + CDN**
  versioned, Object-Locked`")]:::store
  bak[("`**backup storage**
  daily pg_dump`")]:::store

  reader -- "media reads" --> s3
  api --> db
  api --> s3
  worker --> db
  worker --> s3
  conf --> db
  db -- "daily dump" --> bak
```

## Architecture and layering

### Backend layering

Backend dependencies flow strictly upward through a five-layer acyclic DAG: `core` -> `models` -> `schemas` -> `services` -> `routers`. [`backend/tests/test_architecture.py`](../backend/tests/test_architecture.py) enforces structural checks via AST and OpenAPI inspection: Tarjan SCC cycle detection (every SCC has size 1), the unidirectional layer DAG, no `asyncio.run` or `asyncio.to_thread` in `app/` (except the `asyncio.run` of `tweet_ingest/telegram_api.py`, because the Telegram client library is asynchronous only), no `SessionLocal` or `points_cache` in `routers/`, and complete `ErrorCode` plus typed OpenAPI schemas (`EventSnapshotRead`, `MapPointItem`, `ExternalLinksRead`).

| Layer | Responsibility | Invariant |
|---|---|---|
| `core/` | Dependency-free URL helpers (`urls.py`) and shared constants (`constants.py`) | Zero imports from other `app.*` layers |
| `models/` | SQLAlchemy 2 ORM tables | Structure only; no business logic or HTTP imports |
| `schemas/` | Pydantic v2 input and output models (`Create`, `Read`, `Update`, `List`) | Feeds OpenAPI and `ErrorCode` generation |
| `services/` | Synchronous business logic (`def` functions) | No `Request`/`Response`, no `HTTPException`, no `asyncio.run`/`asyncio.to_thread`; raises [`CodedError`](../backend/app/errors.py); centralizes `.with_for_update()` in `services/row_locks.py` (and `notification_delivery.py`) and `nh3.clean` in `services/sanitize.py` |
| `routers/` | Thin HTTP endpoints using `dependencies.py` (`DB`, `CurrentUser`, `OptionalUser`, `AdminUser`) | Calls services, returns schemas, never imports `points_cache` or `SessionLocal`; lets `CodedError` propagate to `main.coded_error_handler` |

**Eager-load sets.** Import shared eager-load definitions instead of restating them: `SOURCE_RELATIONS`, `SOURCE_LOAD`, `DETAIL_LOADS`, `CREDIT_LOAD`, and `CARD_LOADS` in [`services/events/queries.py`](../backend/app/services/events/queries.py), `thumbnail_loads()` in [`services/thumbnails.py`](../backend/app/services/thumbnails.py), and `_HIT_LOADS` in [`services/search.py`](../backend/app/services/search.py). Use `selectinload` (never `joinedload`) for one-to-many or many-to-many relations on `LIMIT` queries so joined rows do not truncate pages.

**Media decoding.** [`services/evidence_processing.py`](../backend/app/services/evidence_processing.py) checks image headers against pixel caps before decoding, restricts decoding to JPEG/PNG/WebP (or GIF split into at most 6 PNG frames), strips EXIF metadata, applies orientation, cuts `_hero` (1280 px) and `_thumb` (400 px) source derivatives, and bounds in-process concurrent decodes via `MAX_CONCURRENT_DECODES`.

### Request concurrency

The API runs as a single uvicorn process with one event loop, so blocking the loop stalls every request including `/health`.

- Declare every backend service and database route handler as synchronous `def` so FastAPI runs it in its worker threadpool. [`tests/test_request_concurrency.py`](../backend/tests/test_request_concurrency.py) fails on any `async def` handler depending on `get_db`, except the X webhook receiver ([`routers/webhooks.py`](../backend/app/routers/webhooks.py)), which reads raw bytes asynchronously for HMAC verification and delegates DB writes through `run_in_threadpool`. `POST /osa/import` ([`routers/osa.py`](../backend/app/routers/osa.py)) streams bounded upload bytes inside an `async` dependency before running its synchronous handler.
- Acquire row locks through `lock_row`, `lock_event`, `lock_live_event`, or `claim_retryable_job` in [`services/row_locks.py`](../backend/app/services/row_locks.py), which pair `SELECT ... FOR UPDATE` with `populate_existing()` so the session refreshes values written before the lock was acquired. Lock events before sources. A lock taken out of that order passes `nowait=True`, which answers `409 lock_timeout` at once where a wait could deadlock (`services/events/sources.py::keep_cited_version`).
- `main.py` calls `bound_lock_waits()` at import to configure a 5-second PostgreSQL `lock_timeout` (`LOCK_TIMEOUT_MS`) on API connections. Timeouts return `409 lock_timeout` so queued lock waits do not exhaust API threads. Scheduler roles and Alembic migrations do not import `main.py` and wait without a short cap.

### Email

All outbound mail passes through structured builders in [`services/email.py`](../backend/app/services/email.py), [`services/email_layout.py`](../backend/app/services/email_layout.py) (rendering matching HTML and plain-text parts with `FRONTEND_URL` links; see [`design.md`](design.md#email)), and `email.send` (`EMAIL_PROVIDER=console` for stdout in dev, `smtp` or `resend` in production). Callers catch `EmailSendError` so provider outages never break user actions.

Auth, archive-import, digest, and content-report emails send inline without caps. Notification emails queue in `notification_deliveries` inside the notification transaction when the recipient's email preference is enabled, and the always-on worker drains them via [`services/notification_delivery.py`](../backend/app/services/notification_delivery.py):

- Marks rows `failed` after 1 hour in `running` and `skipped` after 48 hours in `queued` so crashes never double-send and stale backlogs do not fire late.
- Enforces trailing 24-hour caps: `NOTIFICATION_EMAIL_DAILY_CAP` (default 50; keep it below the provider's daily quota to leave room for inline auth emails), `NOTIFICATION_EMAIL_DAILY_CAP_PER_USER` (default 10), and `NOTIFICATION_EMAIL_DAILY_CAP_PER_ACTOR` (default 10 for direct invitations and approval requests; fan-out excluded).
- Claims the oldest `queued` row with `FOR UPDATE SKIP LOCKED`, commits `running` before calling the provider, re-checks recipient liveness and preferences, retries provider refusals up to 3 times (5-minute delay), and leaves unknown outcomes `running` to prevent duplicate delivery.
- Attaches signed one-click `List-Unsubscribe` headers pointing at `API_URL` ([`services/unsubscribe_tokens.py`](../backend/app/services/unsubscribe_tokens.py)); tokens carry no expiry and invalidate if `JWT_SECRET` rotates.

### Schema naming convention

Database tables, columns, constraints, and API fields share one name with no aliases:

| Rule | Pattern | Example |
|---|---|---|
| Foreign key | `<role>_id` | `owner_id`, `author_id` |
| Boolean | `is_*` or `has_*` | `is_graphic`, `is_ongoing` |
| Timestamp | `*_at` (`TIMESTAMPTZ`) | `created_at`, `hidden_at` |
| Date / time | `*_date` / `*_time` | `occurred_date`, `occurred_time` |
| Counter | `*_count` | `attempt_count`, `detection_count` |
| Enum | `VARCHAR` + CHECK `ck_<table>_<column>_valid` | `ck_media_kind_valid` |
| Discriminator | `kind` (never `type`); never repeat table name | `media.kind`, `notifications.kind` |
| Domain terms | Use `post` (not `tweet`), `x_handle`, reserve `source` for `sources` rows | `event_detections.from_post_id` |
| Creation stamp | `created_at: Mapped[CreatedAt]` on entity tables, none on join tables | `tags.created_at` |
| Queue status | Subset of `queued`, `running`, `done`, `failed`, `skipped` | `notification_deliveries.status` |

Declare nullable columns via `Mapped[T | None]` and use `CreatedAt` / `UpdatedAt` from `app/database.py`.

### Migration house style

- Run data backfills with plain SQL via `op.execute`, never ORM models.
- Specify `postgresql_using` on column type casts and state `spatial_index` explicitly on `geoalchemy2` columns.
- Declare every index (including GIN, GIST, partial, and expression indexes) in its SQLAlchemy model matching `pg_get_indexdef(index_oid, 1, true)` so `uv run alembic check` stays clean.
- Validate migrations from a clean database (`uv run alembic upgrade head` and `uv run alembic check`). Check heads with `uv run alembic heads`.
- Baseline squashes preserve the previous head's revision id so deployed databases at head require no re-stamp; drop `<db>_test_tpl` locally after a squash so pytest rebuilds its template from the new baseline. A database at a revision older than the baseline first runs the last release that ships the incremental migrations: `alembic upgrade head` exits non-zero on a revision id the code does not contain.

### Frontend layering and map runtime

[`frontend/eslint.config.mjs`](../frontend/eslint.config.mjs) enforces the frontend module DAG (`types` -> `lib` -> `hooks` / `contexts` -> `components/ui` -> `components/records` -> feature folders -> `app`), forbids domain imports inside `components/ui/`, requires `components/records/` rather than `event/` inside non-event records, centralizes `fetch` (`lib/api.ts`), formatting (`lib/format.ts`), storage (`lib/clientStorage.ts`), and blob downloads (`lib/files.ts`), enforces explicit `useEffect` dependency arrays, and enforces `<Button action>` and `ACTION_ICONS`. Consult [`design.md`](design.md#primitives-by-job) before creating any shared primitive.

- **Data hooks:** Read-only pages use `useApiResource<T>(path)` (abort on unmount/change, skip when `null`); mutations use `useMutation`.
- **Auth wall and session expiry:** [`frontend/src/proxy.ts`](../frontend/src/proxy.ts) enforces a default-deny wall over `PUBLIC_PREFIXES`, redirecting signed-out access on write surfaces to `/login?next=` (validated by `safeNext`). Nested write routes bounce client-side via `useRequireAuth()`. Any 401 outside `/auth/login` and `/auth/me` notifies `AuthProvider` (`lib/session.ts`), which verifies `/auth/me` once, clears state on 401, and displays `SessionEndedNotice`.
- **Map points:** `/map` reads every point of the active filter set once, when the page opens: `GET /events/points/columns` draws the points, then `GET /events/points/ids` names them for clicks and hover previews (see [`api.md`](api.md#pagination)). A pan, a zoom or a rotation reads nothing. The status and date filters apply in memory; any other filter reads a new snapshot. The backend builds one snapshot per filter set and keeps it in `cache.point_snapshots`: every write that changes a map point calls `cache.invalidate_points()`, a snapshot younger than 10 seconds outlives the write, and readers of a snapshot under rebuild get the previous one.
- **Map clusters:** [`components/map/clusterIndex.ts`](../frontend/src/components/map/clusterIndex.ts) clusters the points and the low-zoom sites in the browser with `supercluster`, and the points source receives the clusters of the current level only. The level is the map zoom plus a latitude term: the globe projection lowers the map zoom as the centre leaves the equator, and the term cancels that change, so a rotation keeps the clusters it shows. The whole world clusters up to level 7; past it, only the surroundings of the viewport. When the level changes, the clusters move: on a zoom in they leave the position of the cluster they belonged to while it fades out, and on a zoom out they gather on it while it fades in. A moving cluster hides its count. The reduced motion setting of the system turns the movement off.
- **MapLibre runtime:** MapLibre GL JS requires WebGL2 (`components/map/webgl.ts` shows a fallback message otherwise). `next.config.mjs` copies the MapLibre worker into `public/maplibre-gl/<version>/` via `scripts/copy-maplibre-worker.mjs`. Static glyphs (`public/map-glyphs/`, built with `scripts/build-map-glyphs.sh`) and vendored OpenFreeMap sprites (`public/map-sprites/`) are skipped by `proxy.ts`. Fire detections (`components/map/gibs.ts`) fetch GIBS EPSG:4326 level-0 vector tiles and decode them client-side with `@mapbox/vector-tile` and `pbf`.

---

## Hand-kept mirrors

Validation rules live in one backend home: the MIME allowlist in `services/storage.py`, coordinate bounds in `services/events/coordinates.py`, password length in `schemas/auth.NewPassword`, and the username charset in `schemas.Username`. Payload types, enums, and `ErrorCode` generate into [`frontend/src/lib/api-types.ts`](../frontend/src/lib/api-types.ts), and shared caps, names, patterns, and allowlists generate into [`frontend/src/lib/api-constants.ts`](../frontend/src/lib/api-constants.ts) via `make gen-api-types` (`backend/scripts/dump_openapi.py`). Import values from there and never hand-edit generated files. Authorization and eligibility flags (`viewer_can_approve`, `viewer_can_request_approval`, `can_revoke`, `can_edit`, `can_delete`) come from server responses.

Every remaining frontend mirror of backend behavior is listed below. Update both sides in the same PR and keep a short mirror pointer comment on each side. Frontend paths are under `frontend/src/`; backend modules are under `backend/app/`.

| Frontend | Backend source | Drift breaks |
|---|---|---|
| `components/profile/RecentSubmissions.tsx` link `status=geolocated` | `event_filters.published_events()` | *See all* expands a different set than the preview |
| `components/cases/CasesSection.tsx` link `type=case` | `search._TYPE_FILTERS`, where `author` narrows cases | *See all* lands on an empty list |
| `components/sources/SourcesSection.tsx` link `type=source` | `search._TYPE_FILTERS`, where `author` narrows sources | *See all* lands on an empty list |
| `components/profile/AssistRuns.tsx` link `type=assist` | `search._TYPE_FILTERS`, where `author` narrows assist runs | The profile and *See all* omit the analyst’s runs |
| `lib/filters.ts::KIND_DIMENSIONS` | `search._TYPE_FILTERS` | search panel offers a filter that leaves the picked kind out, or hides one that narrows it |
| `lib/filters.ts::DIMENSIONS` surfaces (`media`, date windows on feed) | `routers/_filters.event_filters` on `GET /feed`, `GET /events`, `GET /events/points`, `GET /events/points/columns`, `GET /events/points/ids`, `GET /search` | panel offers a filter the API ignores |
| `lib/archive.ts` keep-allowlist, root discovery | `tweet_ingest/archive_zip.py` | client trims files the server needs, or uploads an export it refuses |
| `app/assist/page.tsx` query parameters `mode`, `source_url`, `lat`, `lng`, `note` | `bot.compose_assist_shots_reply` | the bot's shot selection link opens an empty assist form or drops the analyst note |
| `lib/mediaUrls.ts::displayUrlsFor` | `storage.derivative_key` (`_hero`, `_thumb`) | source image requests a nonexistent derivative (403) |
| `lib/viewport.ts` | `event_filters.parse_bbox` field order and bounds | map bbox is refused or filters the wrong area |
| `lib/pagination.ts` | `routers/_pagination.py::next_link` `Link` header shape | paging stops after page one |
| `lib/sources.ts::isImportableLink` URL scheme and plain-URL dispatch (`IMPORTABLE_LINK_PATTERNS` from `api-constants.ts`) | `tweet_ingest/urls.is_importable_link` (`x_status_id`, `telegram_post_url`, `tiktok_post_id`, `tiktok_short_url`, `facebook_post_url`, `facebook_short_url`) | form offers an import the server refuses (`unsupported_link`), or hides one it accepts |
| `lib/sources.ts::isAssistLink` | `tweet_ingest/urls.assist_post_url` | assist form offers a post that the server refuses, or hides one it accepts |
| `lib/sources.ts::SOURCE_ERROR_MESSAGES` sentences (keys are `ErrorCode` members) | source refusals of `events/errors` and `sources` (`source_in_use`), upload refusals of `uploads`, `conflict_required`, `invalid_coordinates` | refused write states another cause or cap than the server's |
| `lib/events.ts::batchCompletionBlockers` | `events/readiness.py::detection_ready_predicate` | queue labels a row ready that the server refuses |
| `lib/events.ts::missingEventFields` | `events/sources.py::check_publish_floor`, `events/sources.py::_clean_links`, `events/form.py::_require_conflict`, `_require_proof_image` | form calls a submission ready that the server refuses, or blocks one it accepts |
| `lib/events.ts::changedFields`, `hasVersionChanges` (`EventSnapshotRead` + `COMPARED_VERSION_FIELDS`) | `versions.COMPARED_FIELDS`, `events/sources.comparable` | version pages or no-change checks disagree with the server |
| `lib/sources.ts::isForeignSource`, `readOnlySource` | `events/sources.py::_action_for` (only the owner of a source changes it through an event write) | event form lets an analyst edit a source the server refuses (`not_authorized`), or locks one the analyst owns |
| `components/sources/SourceForm.tsx::changesContent` (`sourcesChanged` without `is_graphic`) | `events/sources.py::SourceContent` | source edit form publishes a new version without offering to publish to the citing events, or offers it for a publish that creates none |
| `lib/proofHtml.ts::htmlText` | `sanitize.html_text` | description counter disagrees with the server cap |
| `lib/proofHtml.ts::proofImageSrcs`, `proofHasImage` | `sanitize.extract_image_srcs`, `events/form.py::_require_proof_image` | form calls a proof ready that the server refuses |
| `lib/sites.ts::siteSourceMissing` | `schemas/site.SiteSourceCreate` (capture time not in future, link required) | site forms accept a value the API refuses |
| `lib/siteZone.ts::zoneSelfIntersects` (`drawRefusal`) | shapely `is_valid` and area check in `services/sites/reads.py::zone_shape` | contour editor accepts a ring the API refuses (`invalid_zone`), or refuses a valid one |
| `lib/sites.ts::contourOn` | `services/sites/reads.py::zones_at` | site page shows a different zone for a date than the map and API |
| `lib/sites.ts::siteSourceFromEventSource` | `services/sites/writes.py::_event_file` (`satellite` with file, not graphic) and `SiteSourceCreate` | link dialog offers to file an event source the API refuses (`source_media_not_found`) |
| `components/cases/EventPicker.tsx::chronological` | `services/case_reads.py::chronological_key` | picker orders a case's events differently from its page |
| `components/event/useEventActions.tsx` and `components/event-form/edit/EventEditForm.tsx` credit controls on `geolocated` rows only | `geolocator_credit._require_published` | Geolocators panel or edit byline offers an invitation the API refuses (409) |
| `components/event/useGeolocatorsByline.tsx::inviteRefusal` | `geolocator_credit` `MAX_EVENT_GEOLOCATORS`, `already_geolocator`, `already_invited`, `too_many_geolocators` | byline blocks a valid invitation or submits one that rolls back a publish (409) |
| `lib/osa.ts::isEventOsaExportable` and `components/event/useEventActions.tsx` (`canExport`) | `services/osa/export.py::_can_export_event` | event menu offers an OSA export the server refuses, or hides one it accepts |
| `lib/osaParser.ts::evaluateOsaEventStatus` | `services/events/sources.py::publish_floor_missing`, `services/osa/importing.py` | OSA preview classifies an event as Geolocated or Draft differently from the server import |
| `components/event/Approvals.tsx::deleteErrorMessage` | `approvals.ApprovalNotFoundError` (`approval_not_found`) | deleting an already-removed approval displays stale wording |
| `lib/palette.ts::PALETTES`, `lib/theme.ts::THEME_IDS`, `data-palette`/`data-theme` in `app/globals.css` | `schemas/preferences.PaletteId`, `ThemeId` | Settings omits a valid preference or value repaints nothing |
| default `orange-*` scale in `app/globals.css`, `/icon/android-192` rewrite in `next.config.mjs` | `services/email_layout.py` accent hex and `_LOGO_PATH` | emails wear another accent or show a broken header image |
| `lib/proofHtml.ts::isSafeLinkHref`, `isSafeImageSrc` (`lib/mediaUrls.ts::allowedMediaHosts`: `NEXT_PUBLIC_MEDIA_HOST`, `NEXT_PUBLIC_LEGACY_MEDIA_HOST`); `components/records/ProofBody.tsx` and `components/editor/RichTextEditor.tsx` | `core/urls.py::safe_link_href`, `sanitize.py` nh3 allowlist and `_safe_image_src` host pin | security fix lands on one side only |
| `lib/notifications.ts::unsubscribeTokenKind` (`<user>.<kind>.<signature>`) | `unsubscribe_tokens.sign`, `verify` | unsubscribe page misreads or rejects a server-signed link |

---

## Local environment

- **PostGIS and dump compatibility:** `docker-compose.yml` runs `postgis/postgis:16-3.4` (`vidit-db`, port `5432`), matching production PostgreSQL 16 + PostGIS 3 and the six extensions Vidit uses (`postgis`, `postgis_topology`, `postgis_tiger_geocoder`, `fuzzystrmatch`, `unaccent`, `pg_trgm`).
- **Dev seed:** `make seed` runs `backend/scripts/seed_dev.py` to create a local admin account (`admin@vidit.app`) and load synthetic archive detections.
- **Environment files:** Copy `backend/.env.example` to `backend/.env` and `frontend/.env.local.example` to `frontend/.env.local`. Optional `REPORT_NOTIFY_EMAIL` sends an email per filed content report.
- **Test database isolation:** `backend/tests/conftest.py` migrates a template database `<db>_test_tpl` to Alembic head and clones `<db>_test_<worker>` per xdist worker (or `<db>_test_serial` serially), never touching the dev database `DATABASE_URL` names. Each test process writes media to an isolated temporary directory cleaned up at exit.
- **Multiple frontends against one backend:** Local CORS allows `localhost:<port>` (`http` or `https`) via `cors_origin_regex` ([`backend/app/config.py`](../backend/app/config.py)), so multiple worktrees or ports can share one `:8000` backend (`NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1 npx next dev -p 3030`). `effective_cors_origin_regex` automatically drops this localhost regex whenever `DATABASE_URL` points to a non-local host so production relies strictly on `CORS_ORIGINS`.

---

## Testing and CI

### GitHub Actions

Workflow definitions live in [`.github/workflows/`](../.github/workflows/):

- [`ci.yml`](../.github/workflows/ci.yml): runs on every PR and push to `main` with no path filters so required checks always report. Covers `backend-lint` (ruff, mypy, vulture), sharded backend pytest plus `alembic check` (`backend-test-shard` -> `backend-test`), one `frontend` job (ESLint, `tsc --noEmit`, `knip`, Vitest, `next build`), parallel narrow-viewport Playwright smoke tests (`frontend-e2e`), and OpenAPI type and constant drift (`api-types` via `make gen-api-types`).
- [`codeql.yml`](../.github/workflows/codeql.yml): Python and TypeScript `security-extended` scanning on PRs, pushes to `main`, and weekly schedule (skipped automatically on private forks).
- [`dependabot-auto-merge.yml`](../.github/workflows/dependabot-auto-merge.yml): enables squash auto-merge on minor and patch Dependabot PRs once required status checks pass, leaving major updates manual.

Dependabot ([`.github/dependabot.yml`](../.github/dependabot.yml)) opens grouped weekly version PRs (`pip`, `npm`, `github-actions`) with release cooldowns; security advisories open immediately. The Probot DCO app enforces `Signed-off-by` commits ([`CONTRIBUTING.md`](../CONTRIBUTING.md#contributor-sign-off)). All third-party actions are SHA-pinned with `# vX.Y.Z` comments and workflows declare minimal top-level `permissions:`. Only `dependabot-auto-merge.yml` uses `pull_request_target` (required for a write token on Dependabot PRs); it runs only for verified `dependabot[bot]` PRs and never checks out PR code.

### Backend test shards

The backend suite runs across three parallel CI runners (`backend-test-shard` matrix with `fail-fast: false`) aggregated by the required `Backend tests` check (`backend-test`, `if: always()`). `pytest-split` distributes tests across the three shards using `least_duration` without a committed durations file. Inside each shard, `pytest -n 4 --dist worksteal` spreads slow parameterized tests (such as `test_rate_limits.py`) across all four workers.

### Narrow-viewport smoke tests

`frontend-e2e` validates phone layouts in headless Chromium because Vitest's jsdom has no layout engine. [`frontend/playwright.config.ts`](../frontend/playwright.config.ts) runs every spec under [`frontend/e2e/`](../frontend/e2e/) against `next start` at `375x812` and `320x568` (specs testing touch gestures enable `hasTouch` and dispatch raw touch events via CDP `Input.dispatchTouchEvent`).

Every narrow-column spec runs three assertions from `e2e/support/narrowLayout.ts`:

1. `document.documentElement.scrollWidth === document.documentElement.clientWidth` (no horizontal overflow).
2. The primary control scrolls into view and fits completely inside the viewport (`toBeInViewport({ ratio: 1 })`).
3. Every visible text-editable field computes `font-size >= 16px` (preventing mobile zoom on focus).

The suite requires no backend or database: `e2e/support/mockApi.ts` intercepts API routes via `page.route` and `grantSession` sets the CSRF cookie `proxy.ts` reads. Run locally from `frontend/` after `npx playwright install chromium`: `npm run test:e2e` (or `npm run test:e2e -- --project=chromium-320x568`).

### Cut a release

Releases use annotated tags on `main` and GitHub Releases (no separate changelog file):

1. Verify `main` is green and up to date.
2. Create and push the semver tag: `git tag -a vX.Y.Z -m "vX.Y.Z" && git push origin vX.Y.Z`.
3. Publish a GitHub Release on that tag using GitHub's generated release notes, citing GHSA identifiers for any batched dependency security updates.

---

## Deployment

For a complete self-hosting guide, required external services, domain and cookie constraints, and environment variable reference by role, see [`self-hosting.md`](self-hosting.md) and [`docker-compose.prod.example.yml`](../docker-compose.prod.example.yml).

Nothing deploys automatically on merge to `main`; operators deploy a specific release tag:

1. Take a database dump before deploying if the tag includes a migration.
2. Build the backend image from `backend/` at the tag (`backend/.dockerignore` excludes local `.env`, `.venv`, and local media).
3. Run the `migrate` role once. Abort if it exits non-zero.
4. Roll `api` (healthcheck `GET /health`), `worker`, and the scheduled `sync-conflicts` job to the new image.
5. Deploy `frontend/` (`ghcr.io/vidithq/vidit-frontend:<tag>`, standalone Next.js output) at the same tag with runtime `NEXT_PUBLIC_*` environment variables (`NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_MEDIA_HOST`, optional `NEXT_PUBLIC_LEGACY_MEDIA_HOST`, `NEXT_PUBLIC_DEMO_VIDEO_URL`, optional `NEXT_PUBLIC_LEGAL_HOSTS`, optional `NEXT_PUBLIC_GOOGLE_MAP_TILES_API_KEY`).

**Database dumps and rollback:** Pin `pg_dump` to PostgreSQL 16 to match the server major version (newer `pg_dump` versions write archive formats PostgreSQL 16 `pg_restore` cannot read). Dump with `pg_dump --format=custom --no-owner --no-acl` and restore with `pg_restore --clean --if-exists --no-owner --no-acl` into a target database carrying the six stock `postgis/postgis:16-3.4` extensions (`postgis`, `postgis_topology`, `postgis_tiger_geocoder`, `fuzzystrmatch`, `unaccent`, `pg_trgm`); avoid adding extensions outside that image. Roll back code by redeploying the previous tag without running `migrate`. Undo a single migration above the baseline with `alembic downgrade -1` from the backend image, or restore from the pre-migration dump.

**Media bucket requirements:** Use an S3-compatible object store (`S3_ENDPOINT_URL` when non-AWS) with versioning and Object Lock enabled, fronted by a CDN or public HTTPS endpoint (`MEDIA_PUBLIC_HOST`). Allow CORS `GET`/`HEAD` plus presigned `POST` (`Content-Type`, expose `ETag`) from the frontend origin, abort incomplete multipart uploads after 7 days bucket-wide, and expire both current objects and noncurrent versions under `archive-imports/` after 7 days (or route staging objects to `S3_STAGING_BUCKET`). Scope bucket credentials to object permissions across prefixes `uploads/`, `proof/`, `archive-imports/`, `detected/`, and `avatars/` (for example, an IAM or bucket policy restricted to those five prefixes). Replicate `uploads/`, `proof/`, `detected/`, and `avatars/` to a replica bucket in another region with delete-marker replication off; exclude `archive-imports/`. Any new content prefix added in code requires matching bucket permissions and replication rules. See [`self-hosting.md`](self-hosting.md#object-storage-requirements) for the full configuration reference.

**Reverse proxy:** Set `TRUSTED_PROXY_HOPS` to match the proxies appending to `X-Forwarded-For` (or set `CLIENT_IP_HEADER` when the edge proxy overwrites a single header such as `X-Real-IP`), and disable bot challenges on the API host so frontend SSR share-card fetches (`frontend/src/app/_og/data.ts`) do not fail.

### Backend roles

[`backend/entrypoint.sh`](../backend/entrypoint.sh) dispatches all roles from one image (defaults to `api`; unrecognized arguments execute as-is):

| Role | Runs | Lifecycle |
|---|---|---|
| `api` | FastAPI on `$PORT` (default `8000`) with `--proxy-headers --forwarded-allow-ips="${UVICORN_FORWARDED_ALLOW_IPS:-*}"` (or `--no-proxy-headers` when `UVICORN_FORWARDED_ALLOW_IPS` is empty, or unset with `TRUSTED_PROXY_HOPS=0`) | Always on; serves `/health` |
| `migrate` | `alembic upgrade head`, then exits | One-shot before each release |
| `worker` | Notification emails, archive imports, bot mentions, daily bot catch-up, hourly reapers | Always on; no port; multiple replicas safe |
| `sync-conflicts` | One ongoing-conflicts sync pass ([`conflicts.md`](conflicts.md)) | Daily schedule |

### Scheduler services

`worker` and `sync-conflicts` listen on no port, take no HTTP healthcheck, share `DATABASE_URL` and `JWT_SECRET` with `api`, and call `wait_for_schema_head` ([`backend/app/schema_gate.py`](../backend/app/schema_gate.py)) at startup so they can start concurrently with `migrate` (polls every 5 seconds up to 10 minutes; passes immediately when the DB is ahead after a code rollback).

**`worker`:** Runs a fast loop draining `notification_deliveries` and `bot_mentions`, runs hourly reapers (`reap_expired_uploads`, `reap_password_reset_tokens`, `reap_report_contacts`, `reap_pending_registrations`) at startup and every hour, and runs long-running `archive_import_jobs` on a dedicated daemon thread (`archive-import-worker`) with its own DB session so archive backfills never stall fast queues. When `X_STREAM_ENABLED=true` and the X bot is configured, `worker` also runs a dedicated `x-stream-worker` thread holding the single X API v2 filtered stream connection (run one `worker` replica in this mode). Bot mentions catch-up runs once daily after 12:00 UTC keyed by `bot_catch_up_cursor` when `X_BOT_BEARER_TOKEN` and `X_BOT_USER_ID` are set (`IMPORT_WORKER_ONCE=1` forces a single pass), using linked-only recent search when `X_STREAM_ENABLED=true`. Multiple worker instances coordinate via `FOR UPDATE SKIP LOCKED` and the shared cursor row.

### X webhook operations

Manage the X Account Activity webhook with [`backend/scripts/manage_x_webhook.py`](../backend/scripts/manage_x_webhook.py) (`register`, `subscribe`, `list`, `status`, `revalidate`, `delete`) after deploying `/api/v1/webhooks/x`, then set `X_WEBHOOK_ENABLED=true`. X runs hourly CRC checks answered purely via HMAC with no DB access. If a webhook silently deactivates, the daily 12:00 UTC catch-up logs a warning (`webhook gap: mention <id> arrived via the catch-up`) to stderr while `X_WEBHOOK_ENABLED=true`.

### Merge duplicate sources

[`backend/scripts/merge_duplicate_sources.py`](../backend/scripts/merge_duplicate_sources.py) merges the identical sources of one owner, the live, non-site, unhidden heads that hold the same content ([Source versioning](data-model.md#source-versioning)) onto the oldest row. It then turns each duplicate of another analyst's source that still holds the content of its original into a citation of the original. Run it from `backend/` against the database `DATABASE_URL` names:

1. Report what a run does. This run writes nothing:

   ```bash
   uv run python scripts/merge_duplicate_sources.py
   ```

2. Merge and turn duplicates into citations:

   ```bash
   uv run python scripts/merge_duplicate_sources.py --apply
   ```

The output gives the groups merged, the rows merged, the citations moved, the repeated citations dropped, the reports moved, the duplicates repointed, the duplicates turned into citations, and the stored objects freed. The citation counts cover both passes. It lists each skipped group and each kept duplicate with its reason, and counts per owner the heads that share a file or a URL with a head of other content.

- **Survivor:** The oldest row keeps its id, `created_at`, and file, and takes the highest `version_no` across the group. It is graphic when any row of the group is. It takes the first `osa_id` and `duplicated_from_source_id` of the other rows when it has none.
- **Citations:** Each event and case that cites a row of the group cites the survivor instead, and keeps the role, OSA fields, and position of its link. An event or case that cites two rows of the group keeps the first one. Reports on a merged row, and duplicates of one, name the survivor. Event versions and approvals stay as they are.
- **Skipped groups:** The script leaves a group as it is when a row has superseded versions, the rows carry different OSA ids, an event cites two rows under different roles, a case cites two rows with different OSA fields, a proof displays the file of a row to delete, or a write cited the rows during the run.
- **Duplicates:** A duplicate is a head of the owner whose `duplicated_from_source_id` names the original. When the original is a live, public, unwithheld head of another owner and `read_content` reads the same content off both, with the file compared by digest, each event and case that cites the duplicate cites the original instead with the same role, OSA fields, and position. An event or case that then cites the original twice keeps one link, as in a merge. Sources duplicated from the duplicate name the original. The duplicate is deleted, and no event version is filed.
- **Kept duplicates:** The script leaves a duplicate as it is when nothing cites the duplicate, the duplicate differs from the original, the original is deleted, withheld, a superseded version, or the owner's own, the duplicate has superseded versions, carries an OSA id, is graphic while the original is not, or is named by a report, a write cited the duplicate during the run, an event that cites the duplicate cites an earlier version of the original, an event cites the duplicate and the original under different roles, a case cites both with different OSA fields, or a proof displays the file of the duplicate.
- **Transactions:** Each owner runs in one transaction that locks the citing events, the citing cases, the reports, the rows, and the originals of the duplicates, in that order. The report run takes the same locks and rolls back. After the commit, `sweep_unreferenced` deletes the stored objects no `media` row and no readable event version names. When the run of an owner fails, the script rolls that owner back, goes on with the next owner, lists each failure after the counts, and exits with a non-zero status.
- **Reruns:** A second run finds nothing to merge and no duplicate to turn into a citation.

### Observability and trust stores

- **Logging:** [`backend/app/observability.py`](../backend/app/observability.py) formats plain-text records as `<timestamp> <level> <logger> [<request id>] <message>`, sending `< WARNING` to stdout and `>= WARNING` to stderr (`LOG_LEVEL`, default `INFO`). Every request record carries the `X-Request-ID` tag, 5xx responses and unhandled exceptions log to stderr, and SQLAlchemy omits bound parameters (`hide_parameters=True`).
- **CA trust stores:** Backend HTTP and S3 clients use the `certifi` bundle pinned in `backend/uv.lock` (`uv lock --upgrade-package certifi` to refresh); frontend SSR uses the Node.js runtime root store.
- **Bootstrap an invite code:** When no admin account exists yet, mint a 7-day `InviteCode` row directly from an `api` container shell against `SessionLocal()`.

---

## Particularities

Non-obvious constraints and security invariants discovered during development:

- **CodeQL false positives (`services/audit.py` and `scripts/dump_openapi.py`):**
  - `security-extended` raises `py/clear-text-logging-sensitive-data` on `logger.warning` inside [`services/audit.py::log_event`](../backend/app/services/audit.py) (called by `log_auth_event`), even though only an action constant and a UUID are logged. CodeQL taints the login request body and tracks reachability into `log_auth_event`, so adding a new call site can re-surface the alert; dismiss it as `"false positive"` via the GitHub code-scanning API rather than contorting the logger.
  - [`backend/scripts/dump_openapi.py`](../backend/scripts/dump_openapi.py) intentionally imports neutral backend constant names (`LABEL_MAX_LENGTH`, `BCRYPT_MAX_BYTES`, `MIN_LENGTH_CHARS`, `DEFAULT_RESET_LINK_TTL_MINUTES`, `RESET_LINK_RETENTION_DAYS`) before mapping them to `API_TOKEN_NAME_MAX_LEN`, `PASSWORD_MAX_BYTES`, `PASSWORD_MIN_LENGTH`, `PASSWORD_RESET_TOKEN_MINUTES`, and `PASSWORD_RESET_TOKEN_RETENTION_DAYS` so CodeQL does not taint numeric bounds and TTLs as secrets.
- **Savepoint audit logging:** `log_auth_event` inserts inside `db.begin_nested()` (a PostgreSQL `SAVEPOINT`) and swallows exceptions. Without a savepoint, a failed audit insert aborts the PostgreSQL transaction and causes the caller's next `db.commit()` to raise `PendingRollbackError`.
- **Proxy headers and client IP:** `api` runs uvicorn with `--proxy-headers --forwarded-allow-ips="${UVICORN_FORWARDED_ALLOW_IPS:-*}"` so `request.url.scheme` reflects HTTPS (or `--no-proxy-headers` when `UVICORN_FORWARDED_ALLOW_IPS` is empty, or unset with `TRUSTED_PROXY_HOPS=0`). When proxy headers are enabled, uvicorn populates `request.client.host` from the **leftmost** (attacker-controlled) `X-Forwarded-For` entry. Never read `request.client.host` for rate-limiting, auth, or security checks; use [`app/ratelimit.py::rate_limit_key`](../backend/app/ratelimit.py), which reads `CLIENT_IP_HEADER` when configured or takes the entry `TRUSTED_PROXY_HOPS` positions from the right.
- **`postgres://` scheme normalization:** [`backend/app/config.py`](../backend/app/config.py) rewrites legacy `postgres://` URLs to `postgresql://` for SQLAlchemy 2 compatibility.
- **`CORS_ORIGINS` parsing:** `CORS_ORIGINS` is a comma-separated string parsed by `cors_origins_list`, not a JSON list. Missing the deployed frontend origin causes browser preflight failures.
- **`COOKIE_DOMAIN` parent scope:** `vidit_csrf` is set by the API host and read by frontend JavaScript. Both hosts must share a parent domain set in `COOKIE_DOMAIN` (for example `.example.org`), or every mutating browser request fails with `403 CSRF token missing or invalid`.
- **Frontend stays up during API outages:** The Next.js bundle loads even when the backend is down. Check `GET /health` first when investigating outages.
- **Log injection scrubbing:** Pass any user-influenced string (URLs, titles, detection sources) through [`services/storage.py::scrub_log`](../backend/app/services/storage.py) to strip CR/LF before logging (`py/log-injection`).
- **`LocalStorage._resolve` path guard:** Keep the `os.path.realpath` plus `startswith` string check in [`services/storage.py`](../backend/app/services/storage.py); CodeQL recognizes it as a `py/path-injection` sanitizer, whereas `Path.is_relative_to` is not recognized.
- **Security headers split by origin:** Frontend `next.config.mjs` sets `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Content-Security-Policy: frame-ancestors 'none'` (no resource CSP because Next bootstrap, MapLibre worker, and BlockNote require nonce plumbing). The API sets HSTS and `nosniff` globally in `add_hsts_header`, and the tweet-media proxy clamps echoed `Content-Type` to `ALLOWED_TYPES`.
- **Host-pinned proof images:** [`services/sanitize.py::_safe_image_src`](../backend/app/services/sanitize.py) and [`frontend/src/lib/proofHtml.ts::isSafeImageSrc`](../frontend/src/lib/proofHtml.ts) pin proof `<img src>` URLs to the configured media origin (`MEDIA_PUBLIC_HOST`, `MEDIA_LEGACY_HOSTS`, or object-storage bucket endpoint / `NEXT_PUBLIC_MEDIA_HOST` and optional `NEXT_PUBLIC_LEGACY_MEDIA_HOST`), preventing third-party tracking pixels from leaking viewer IPs. Always set `NEXT_PUBLIC_MEDIA_HOST` in production builds.
- **Static brand icons:** Tab, Apple touch, favicon, and manifest icons live as static files (`frontend/src/app/icon.png`, `apple-icon.png`, `favicon.ico`, `public/icon/`). `next.config.mjs` rewrites `/icon/android-192` and `/icon/android-512` to those PNGs so email headers keep stable URLs.
- **Chunked request body-size cap:** `enforce_request_body_size` in [`backend/app/main.py`](../backend/app/main.py) checks `Content-Length` immediately and also streams header-less/chunked bodies with a running byte cap (with a tighter cap on unauthenticated `/api/v1/webhooks/x`) so oversized requests cannot exhaust worker memory.
