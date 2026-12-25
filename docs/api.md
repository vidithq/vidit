# API reference

Base URL: `/api/v1`. All responses use JSON unless an endpoint streams an OSA ZIP package. Field names follow the [schema naming convention](engineering.md#schema-naming-convention).

```mermaid
flowchart LR
  classDef every fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef route fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef exit fill:#fdf0e6,stroke:#b4632a,color:#7a3f14

  subgraph legend [Legend]
    direction LR
    l1["`runs on every request`"]:::every
    l2["`runs on the routes that declare it`"]:::route
    l3["`the handler, thick-bordered`"]:::core
    l4["`a rejection and its status`"]:::exit
    l1 ~~~ l2 ~~~ l3 ~~~ l4
  end

  subgraph mw [Middleware]
    direction LR
    rid["`**RequestIdMiddleware**
    echoes or mints X-Request-ID`"]:::every --> hsts["`**add_hsts_header**
    HSTS and nosniff`"]:::every --> cors["`**CORSMiddleware**
    exposes Link, Retry-After, Content-Disposition, X-Request-ID`"]:::every --> csrf["`**CSRFMiddleware**
    double-submit CSRF; rejects cookie plus bearer`"]:::every --> body["`**enforce_request_body_size**
    platform body cap`"]:::every
  end

  subgraph guards [Route guards]
    direction LR
    auth["`**enforce_api_token_allowlist**, **get_current_user**, **require_admin**
    session cookie or allowlisted bearer token`"]:::route --> lim["`**limiter.limit**
    per-endpoint limits`"]:::route --> quota["`**authenticated_read_quota**
    1000 reads/hour per account`"]:::route
  end

  router["`**routers/**
  parse and validate the request`"]:::core --> service["`**services/**
  business rules, one transaction`"]:::core
  typed["`**coded_error_handler**
  detail: code + message`"]:::exit

  e403["`403 plain string, 400 ambiguous_auth`"]:::exit
  e413["`413 upload_too_large`"]:::exit
  e401["`401 / 403`"]:::exit
  e429["`429 rate_limited, read_quota_exceeded`"]:::exit
  e422["`422 detail array`"]:::exit

  body --> auth
  quota --> router
  csrf -.-> e403
  body -.-> e413
  auth -.-> e401
  lim -.-> e429
  quota -.-> e429
  router -.-> e422
  service -.-> typed
```

This document covers cross-cutting HTTP contracts and invariants. Per-endpoint routes, parameters, schemas, and status codes live in the OpenAPI contract.

## OpenAPI contract

FastAPI generates the authoritative endpoint and schema reference directly from [`backend/app/routers/`](../backend/app/routers/) and [`backend/app/schemas/`](../backend/app/schemas/):

- **Interactive Swagger UI:** `GET /docs`
- **ReDoc reference:** `GET /redoc`
- **Machine-readable schema:** `GET /openapi.json`

Run `make gen-api-types` from the repository root to regenerate the TypeScript client contract from `app.openapi()` and backend constants via [`backend/scripts/dump_openapi.py`](../backend/scripts/dump_openapi.py):

- [`frontend/src/lib/api-types.ts`](../frontend/src/lib/api-types.ts): generated operation types, payload schemas, enums, and `ErrorCode`.
- [`frontend/src/lib/api-constants.ts`](../frontend/src/lib/api-constants.ts): generated caps, cookie and header names, regex patterns, and allowlists.

CI fails on drift between the backend code and these generated files. Do not hand-edit either file.

## Authentication

Protected endpoints accept either a browser session cookie or a personal API token on allowlisted routes. Sending both `vidit_session` and `Authorization: Bearer` on the same request returns `400 ambiguous_auth` from [`CSRFMiddleware`](../backend/app/middleware/csrf.py), preventing cross-site requests from riding a session cookie behind a header.

### Session cookies and CSRF

- **Session cookie:** `POST /auth/login` and `POST /auth/confirm-registration` set `vidit_session` (`HttpOnly; Secure; SameSite=Lax`) carrying a signed JWT with the user id (`sub`) and `token_version` (`tv`).
- **CSRF double-submit:** For every state-changing request (`POST`, `PUT`, `PATCH`, `DELETE`) carrying `vidit_session`, send the `X-CSRF-Token` header equal to the JavaScript-readable `vidit_csrf` cookie. Missing or mismatched tokens return `403` with a plain string detail.
- **CSRF-exempt paths:** Unauthenticated auth bootstrap and recovery paths (`/auth/login`, `/auth/register`, `/auth/confirm-registration`, `/auth/resend-confirmation`, `/auth/forgot-password`, `/auth/reset-password`) and one-click `/notifications/unsubscribe` are exempt (`CSRF_EXEMPT_PATHS` in [`csrf.py`](../backend/app/middleware/csrf.py)).
- **Account liveness:** Every authenticated request checks `User.is_live` (`is_active` is true and `deleted_at` is null) and verifies `tv == user.token_version` ([`dependencies.py`](../backend/app/dependencies.py)). Logout, password change, password reset, and soft-delete increment `token_version` and invalidate prior sessions immediately. Authenticated requests stamp `users.last_seen_at` at most once every 15 minutes (`LAST_SEEN_THROTTLE`).
- **Admin access:** Routes under `/api/v1/admin` layer `require_admin` over `get_current_user` and return `403` to non-admin accounts.
- **Password and username rules:** New passwords must contain at least 8 characters and at most 72 UTF-8 bytes (the bcrypt input cap); sign-in never rejects a password for length. Registered usernames hold 1 to 50 characters from `[A-Za-z0-9_-]`.

### Terms of Service

An instance publishes Terms of Service with `TERMS_FILE` ([`self-hosting.md`](self-hosting.md#terms-of-service)). `GET /terms` returns the version in force and its HTML, or `null` on an instance without terms.

- **Registration:** `POST /auth/register` requires `terms_version` equal to the version in force, and returns `409 terms_outdated` otherwise. The confirmed account keeps the date of the registration request as its acceptance date.
- **Existing accounts:** `needs_terms_acceptance` on `GET /auth/me` is true until the account accepts the version in force with `POST /terms/acceptance`.
- **Gate:** Until then, every state-changing request that requires a session returns `403 terms_not_accepted`, except the routes in `TERMS_EXEMPT_ROUTES` ([`dependencies.py`](../backend/app/dependencies.py)). An API token of the account reads only `GET /auth/me`. The bots save nothing and reply with the reason.
- **Record:** `users` holds the latest accepted version and its date. `audit_log` holds one `terms_accepted` row per accepted version.

### API tokens

An API client authenticates with a personal API token in `Authorization: Bearer vdt_...` without a CSRF header. Mint and manage tokens from a signed-in session via `/auth/tokens`, and verify a token with `GET /auth/me`.

- Vidit stores only the SHA-256 digest and a 12-character `prefix`. The raw secret appears once, in the creation response.
- Each account holds at most 10 tokens (`409 token_limit`).
- Revoking a token invalidates it on the next request. Password change, password reset, and account deletion revoke all tokens for that account.
- The app-level dependency `enforce_api_token_allowlist` ([`backend/app/dependencies.py`](../backend/app/dependencies.py)) enforces a strict allowlist on every route. No `DELETE` route accepts API tokens.
- On allowlisted public reads, an invalid or revoked bearer token returns `401 invalid_token` with `WWW-Authenticate: Bearer` instead of falling back to anonymous access.

| Status | Code | Case |
|---|---|---|
| 400 | `ambiguous_auth` | Request carries both `vidit_session` and a bearer token |
| 401 | `invalid_token` | Token is malformed, unknown, or revoked, or its account is not live |
| 403 | `token_cannot_manage_tokens` | Bearer request to `POST /auth/tokens`, `GET /auth/tokens`, or `DELETE /auth/tokens/{id}` |
| 403 | `token_not_allowed` | Bearer request to any other route outside the allowlist |
| 403 | `terms_not_accepted` | The token's account has not accepted the [Terms of Service](#terms-of-service) in force |

#### Allowed endpoints

CI verifies that this table matches `API_TOKEN_ALLOWED_ROUTES` in [`backend/app/dependencies.py`](../backend/app/dependencies.py).

| Area | Endpoints |
|---|---|
| **Identity** | `GET /auth/me` |
| **Events and uploads** | `GET /events`, `GET /events/points`, `GET /events/points/columns`, `GET /events/points/ids`, `GET /events/{event_id}`, `GET /events/{event_id}/versions`, `GET /events/{event_id}/versions/{version_no}`, `POST /events`, `POST /events/{event_id}/versions`, `POST /uploads` |
| **Cases** | `GET /cases/{case_id}`, `GET /cases/{case_id}/events`, `GET /users/{username}/cases`, `POST /cases`, `PATCH /cases/{case_id}`, `POST /cases/{case_id}/events`, `PUT /cases/{case_id}/events/{event_id}` |
| **Sources** | `GET /sources`, `GET /sources/{source_id}`, `GET /users/{username}/sources`, `POST /sources`, `PATCH /sources/{source_id}`, `POST /sources/probe` |
| **OSA exchange** | `GET /events/osa`, `GET /events/{event_id}/osa`, `GET /cases/{case_id}/osa`, `GET /sources/{source_id}/osa`, `POST /osa/import` |
| **Taxonomy and search** | `GET /conflicts`, `GET /conflicts/suggested`, `GET /tags`, `GET /tags/suggested`, `GET /search`, `GET /search/sections`, `GET /search/dates`, `GET /search/authors` |

---

## Errors

Non-2xx responses return one of three shapes under `detail`. The frontend client ([`frontend/src/lib/api.ts`](../frontend/src/lib/api.ts)) normalizes all three.

| Shape | Example | Raised by |
|---|---|---|
| Typed envelope | `{"detail": {"code": "<stable_id>", "message": "<prose>", "errors": [...]}}` | Service [`CodedError`](../backend/app/errors.py) subclasses, auth/allowlist guards, body-size cap, and rate limiter (`errors` is optional and present on structured failures such as `invalid_osa_document`) |
| Validation array | `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` | FastAPI `RequestValidationError` (422); `validation_error_handler` strips `input` so rejected passwords are never echoed |
| Plain string | `{"detail": "CSRF token missing or invalid"}` | CSRF middleware |

**`ErrorCode` catalog rule.** Branch on `code`, not on `message`. [`app/main.py::error_codes()`](../backend/app/main.py) collects every declared `CodedError` code (including `instance_codes`), `ArchiveIntakeError` code, and HTTP-layer auth/throttle code into the OpenAPI `ErrorCode` enum and `CodedErrorResponse` schema. Adding a typed error in the backend automatically exposes it to `frontend/src/lib/api-types.ts`.

**Lock timeout.** Any database-backed endpoint returns `409 lock_timeout` when a statement waits longer than `LOCK_TIMEOUT_MS` (5 seconds) behind another transaction. A write that changes a source returns it at once while another transaction writes a published event that cites the source. Clients can retry the request.

**Request tracing and transport headers.** Every response carries `X-Request-ID`, including unhandled 500s (`RequestIdMiddleware` wraps Starlette's error middleware). Send an `X-Request-ID` of 1 to 64 characters from `[A-Za-z0-9._-]` containing at least one alphanumeric character to have it echoed; invalid values are replaced. Backend logs tag every record with that id. Every non-500 response also sets `Strict-Transport-Security: max-age=15768000` (without `includeSubDomains` or `preload`) and `X-Content-Type-Options: nosniff`.

## Rate limits

A single shared **slowapi** limiter ([`backend/app/ratelimit.py`](../backend/app/ratelimit.py)) enforces two stacked layers in process memory. Set `RATE_LIMIT_ENABLED=false` to disable all limits in local development.

- **Per-endpoint limits:** Declared directly on route handlers with `@limiter.limit(...)` across [`backend/app/routers/`](../backend/app/routers/), which is the single source of truth for per-route values. Most routes key by client IP via `rate_limit_key`; session-scoped routes (such as password change and token minting) key by a SHA-256 prefix of the session cookie via `session_or_ip_key` so users behind a shared NAT do not collide.
- **Trusted proxy IP resolution:** `_client_ip` reads `CLIENT_IP_HEADER` first when set (for an edge proxy that overwrites `X-Forwarded-For` instead of appending). Otherwise, when `TRUSTED_PROXY_HOPS` is positive (default `1`), it picks the entry `TRUSTED_PROXY_HOPS` positions from the right of `X-Forwarded-For` and falls back to `request.client.host`. When `TRUSTED_PROXY_HOPS` is `0` (no reverse proxy), it ignores `X-Forwarded-For` and reads `request.client.host` directly (see [Particularities](engineering.md#particularities)).
- **429 responses:** Every throttled response returns `429` with a `Retry-After` header in whole seconds until the exact window reset, exposed by CORS. Branch on `detail.code`: `rate_limited` signals a short per-endpoint limit, while `read_quota_exceeded` signals the hourly account read quota.

### Per-user read quota

`authenticated_read_quota` (`AUTHENTICATED_READ_LIMIT = "1000/hour"`, scope `AUTHENTICATED_READ_SCOPE = "authenticated-read"`) pools catalog, profile, search, site, case, feed, and OSA read routes into one hourly budget per account.

- **Key:** `User.id` from the signature-verified session cookie or validated API token (`authenticated_read_key`), so rotating IPs or sessions cannot bypass the quota. All tokens of an account share the same bucket.
- **Ordering:** `@authenticated_read_quota` stacks above each route's `@limiter.limit(...)` decorator. Because slowapi evaluates decorators bottom-up and stops at the first failure, per-IP rejections never spend the account's hourly quota.
- **Anonymous traffic:** `_authenticated_read_cost` returns `0` for anonymous callers, keeping them on per-IP limits alone without accruing quota.

## Cross-cutting conventions

### Pagination

Every paged list clamps `limit` or `per_page` to `MAX_PAGE_SIZE = 100` (clamped, not rejected; values below 1 or malformed cursors return 422). [`backend/app/services/pagination.py`](../backend/app/services/pagination.py) defines the cap and cursor encoding.

- **Cursor pagination:** Primary feeds and lists (`/events`, `/feed`, `/cases/{id}/events`, `/notifications`, `/users/{username}/*`, `/events/{id}/versions`, `/sites/{id}/versions`, `/assist/runs`, `/admin/invite-codes`, `/admin/assist-runs`, `/admin/audit-log`) take `limit` and an opaque `cursor` encoding the last row's total-order keyset. When another page exists, the response includes a CORS-exposed `Link: <url>; rel="next"` header preserving the active query filters. Most cursor lists return a bare JSON array; version lists return `{items, total}`. Search endpoints (`/search`, `/search/sections`) return cursors in the response body (max 50 and 10 per section).
  - The [feed](design.md#feed) uses one cursor for events and assist runs. Each query fetches at most one page plus one extra row before the service merges the results by entry time and ID. The list and the date counts share the same visibility and filter rules.
- **Offset pagination:** `/events/drafts` and `/admin/reports` accept `page` and `per_page` and return `{items, total, page, per_page}` (drafts add `ready_total` and `incomplete_total`).
- **Bounded unpaged lists:** `/events/points` requires a `bbox` viewport filter. `/tags` and `/conflicts` return the full referential up to the ceiling of 2,000 rows.
- **Map point snapshot:** `/events/points/columns` and `/events/points/ids` return every map point under the filter set, with no `bbox`. `columns` holds parallel arrays (`lat`, `lng`, `occurred_date`, `added_date`, `draft`), one index per event, with coordinates rounded to 6 decimals. `ids` holds the event id of each index. Both carry a `version` that names their content: pair them only when the versions match, and read both again when they differ. Each response sends the version as its `ETag` with `Cache-Control: public, no-cache`, and a request whose `If-None-Match` holds it gets `304`. A write reaches the snapshot within 10 seconds.

### Concurrency and versioning

- **Row locks:** Services that mutate shared state acquire `SELECT ... FOR UPDATE` with `populate_existing()` through [`backend/app/services/row_locks.py`](../backend/app/services/row_locks.py) so concurrent edits, invitations, approvals, and erasures serialize cleanly. Lock waits past 5 seconds return `409 lock_timeout`.
- **Event versioning:** `draft` events sit at `version_no = 0`. Publishing through `POST /events/{id}/versions` files version 0 in `event_versions` and moves the live row to `version_no = 1`; later corrections send the loaded `version_no` (`409 version_mismatch` if stale) and file a full snapshot of the superseded state before incrementing `version_no`, up to 100 versions (`409 version_limit`). Version numbers are permanent public addresses; admin redaction blanks a snapshot in place without renumbering.
- **Site versioning:** Owner edits (`POST /sites/{id}/versions`) and source additions or removals lock the site row, file a snapshot in `site_versions` (max 100 versions), and advance `version_no`. Removed sources (`removed_at`) and redrawn contours (`superseded_at`) stay in the database so historical versions remain readable. Event-to-site links carry no version history.

### Soft-delete, takedown, and visibility

- **Visibility predicate:** Public reads include only rows where `deleted_at IS NULL`, `hidden_at IS NULL`, and the owner account is live (`users.deleted_at IS NULL`). Soft-deleted or withheld events, cases, sites, and sources, and withheld assist runs, return `404` to non-admins; admins can still read withheld records and reverse takedowns or soft-deletes. Every live, unhidden non-site source head owned by a live account is publicly readable and attachable, including `v0` draft sources. A takedown of a source applies to every version of it. A withheld source is left out of every event, case, version, card, and OSA export read for a reader who is not an admin, and a `geolocated` event that it leaves below the [publish floor](#evidence-floor) for readers is withheld with it ([Withheld sources](data-model.md#soft-delete-takedown-and-account-liveness)). Restoring the source restores the events its takedown withheld.
- **Takedown routes:** An admin withholds or restores a row with no report behind it through `PATCH /admin/events/{id}/moderation`, `PATCH /admin/cases/{id}/moderation`, `PATCH /admin/sites/{id}/moderation`, `PATCH /admin/sources/{id}/moderation`, and `PATCH /admin/assist-runs/{id}/moderation`. Each takes `{hidden}`, files an audit row when the state moves, and answers the row's id, its title or name (an assist run has neither), and `hidden_at` (null once restored). On a source, the route moves the head and every version, whichever version the id names, and withholds or restores the events that the source holds up.
- **User soft-delete and erasure:** Soft-deleting a user blocks authentication immediately and hides their profile, cases, and sites while preserving rows for restoration. It also gives each other analyst who cites a non-site source of the user their own duplicate, as an erasure does, and keeps the user's sources and files. Restoring the user leaves those duplicates in place. Hard-deleting (`?hard=true`) performs GDPR erasure: live co-geolocated events transfer ownership to the earliest live co-geolocator, every non-site source the user owns is deleted after each other analyst who cites it receives their own duplicate, and unreferenced storage objects are swept after commit.
- **Event close and unused sources:** `GET /events/{id}/close-preview` (owner-only, session-authenticated) classifies the event's visible non-site source heads into `unused_sources` (owner heads cited by no other event across any version and by no case) and `kept_sources` (foreign sources or heads cited by another event or a case, listing visible citing events and cases and counting non-visible ones). `POST /events/{id}/close` accepts an optional `delete_source_ids` list of source UUIDs (default empty). Closing deletes each named caller-owned non-site head cited only by the closed event (ignoring ids not cited by the event, omitting withheld sources for non-admins), drops its citation on the closed event, and sweeps unreferenced stored files after commit; unselected, shared, and foreign sources stay untouched.
- **Event deletion:** `DELETE /admin/events/{id}` soft-deletes the event. With `?hard=true`, it erases the event and its proof files and decides what happens to the sources the event cites. With `keep_sources=true`, all sources stay untouched with their files. With `keep_sources=false`, a source that another event or a case of the source's owner cites stays; each other analyst whose case cites a source of the event that would otherwise go first receives their own duplicate ([hand-over](data-model.md#source-versioning)); and a source that nothing else cites is deleted with its file. A soft delete ignores `keep_sources`. The response lists each source the event cited, by its head, with its `title` and an `outcome`: `deleted`, `kept_in_owner_sources`, `cited_by_event`, or `cited_by_case`. `media_count` counts the stored files that nothing names after the deletion.
- **Deletions without a source choice:** `DELETE /admin/users/{id}/draft-events` deletes the sources of the purged drafts that nothing else uses, by the same rule as a hard event deletion without `keep_sources`. Other analysts keep what they cite through the hand-over. Neither this route nor `DELETE /admin/users/{id}?hard=true` takes `keep_sources`.
- **Open reports and case deletion:** Deleting a case that has an open content report sets `cases.deleted_at` instead of erasing it immediately; resolving the last open report completes erasure.

### Audit log privacy contract

[`backend/app/services/audit.py`](../backend/app/services/audit.py) writes append-only `audit_log` rows recording `actor_id`, `action`, `target` JSON, and `created_at`.

- **Savepoint isolation:** `log_auth_event` inserts inside a savepoint (`db.begin_nested()`) and catches failures so an audit error never breaks authentication or poisons the caller's transaction. `log_admin_event` writes inside the caller's transaction without catching errors.
- **Zero network metadata:** Vidit stores no IP addresses and no `User-Agent` strings in `audit_log` or `media` rows.

### Evidence floor

Event writes validate the resulting row state before writing:

1. **Publish floor (`POST /events` and `POST /events/{id}/versions`):** Coordinates (`lat`, `lng`), at least one `direct` or `indirect` source (`source_required`) carrying an attached file (`source_file_required`), at least one conflict (`conflict_required`; the `"Other"` conflict keeps this satisfiable), and at least one image in `proof` (`proof_image_required`).
2. **Every source:** Must carry at least one URL or an attached file (`source_link_required`). A `context` source may be URL-only.

The source floors count only the sources a reader sees. A withheld source that a write keeps cited counts for nothing.

### Sources

An analyst can publish a source directly (`POST /sources`, starting at `version_no = 1`), edit it (`PATCH /sources/{id}`), or delete it (`DELETE /sources/{id}`) when no live event of the owner cites any version of it (`409 source_in_use` otherwise). Before the deletion, each other analyst whose event or case cites a version of the source receives their own duplicate of that version at `v1`, and their citations move to it with the same role and position ([Source lifetime](data-model.md#source-versioning)). `SourceRead` carries `version_no`, `is_draft` (`version_no == 0`), `head_id`, `current_version_no`, and `owner`, the analyst who owns the source and alone edits it (null once their account is gone). `head_id` is null on a head and set on a superseded version, which holds the content of an earlier version and answers `409 source_version_superseded` to `PATCH` and `DELETE` ([Source versioning](data-model.md#source-versioning)); `current_version_no` is the head's `version_no`, set with `head_id`. `GET /sources` lists caller-owned (`scope=mine`, every live head the caller owns) or publicly visible (`scope=public`, ranking the caller's own sources first) non-site sources, including `v0` drafts by default, with an optional `is_draft` boolean filter (`true` for `v0`, `false` for `v1+`). `GET /search` accepts repeatable `source_status` (`draft` or `published`) to filter sources. `GET /users/{username}/sources` cursor-pages one analyst's live public sources; `GET /sources/{id}` returns citations (`cited_events`, covering visible `geolocated` and `draft` events with `cited_version_no`, and `cited_cases`), `versions` (every version, newest first, with the count of visible events citing each and `note`, the owner's note on the write that produced it), `next_version_no` (`version_no + 1`), and `citing_events` (for the owner: their published events citing any version, each as a `cited_events` entry plus `approval_count`, the approvals of its live version). `POST /sources/probe` returns live, unhidden, non-site public sources (owned by the caller or by other live analysts) that share a media SHA-256 digest or a normalized link URL with the posted ones, without blocking a publish. Each match carries `owner` and `is_draft`, ordered with the caller's own sources first, then `v1+` heads ahead of `v0` drafts, then most-cited and newest. The lists and the probe return heads only; `GET /sources/{id}` also serves a superseded version to every reader who reads its head, and a head's citations count the visible events citing any of its versions.

`POST /sources/{id}/duplicate` duplicates another analyst's source to the caller's sources: it creates a `v1` source the caller owns, holding the content of the version `id` names, with `duplicated_from_source_id` set to that source's head and a new `media` row on the same stored object. It answers `201` with the duplicate's `GET /sources/{id}` payload, `404 source_not_found` for a source the caller cannot read or a withheld one, and `409 source_already_owned` for the caller's own source.

An event write posts up to 10 sources, and each source holds up to 10 links. The citation of a withheld source that a write keeps does not count toward the 10. Event writes post the complete `sources` array, replacing the stored list in order (`event_sources.position`):

- **Two-layer uploads:** Stage files first through `POST /uploads` (`purpose=source` or `purpose=proof`), `POST /uploads/from-link`, or `POST /uploads/from-proof`. Staged rows expire after 24 hours (`upload_expired`), capped at 40 pending uploads per account. Event and source writes consume staged uploads by `upload_id` (sources) or staged `storage_url` (proof HTML) in the same transaction.
- **Citing a source (`source_id`):** Event writes accept `source_id` (mutually exclusive with `id`, rejected on duplicate attachment within an event) to attach any visible, live, non-site head (`400 source_not_found` otherwise, also when its owner deletes it while the write runs), whether at `v0` or `v1+`. Both minimal payloads (`{source_id, role}`) and full form payloads work. The event cites that row, whoever owns it, and no row is created. A full form payload that changes the content of a source the event owner owns writes that row. An optional `replaces_draft_source_id` (requiring `source_id`) names an owner-owned `v0` draft source on the event that this citation replaces: if detached by the write, unhidden, still at `version_no = 0`, and uncited by any other event or case, the unused `v0` row is deleted in the same transaction; `v1+` and shared sources stay untouched.
- **Only the owner edits a source:** An event write that changes the content, links, tags, file, or graphic flag of a source another analyst owns answers `403 not_authorized`, whether the source is attached by `source_id` or stored on the event by `id`. The role, cited clips, and position of every source are the event's own and stay editable.
- **In-place updates and source retention:** Sources matching an existing `id` update in place. A change to a superseded version answers `409 source_version_superseded`; posted back unchanged, it stays cited. Omitted sources detach from the event without deleting the underlying source row.
- **Source versions:** A write that changes the content of a `v1+` source, or of a `v0` source cited by any `geolocated` event, stores the previous content as a superseded version and increments the head's `version_no`, up to 100 versions (`409 version_limit`, except for a save whose only change is archived copies). A `v0` source not cited by any `geolocated` event validates to `v1` on the first `PATCH /sources/{id}` save (even with no field edits and with no version note required) or when the owner publishes a citing `draft` event, without archiving a superseded `v0` row. A write that changes a source's content leaves every other published event on the content it cites: those events keep citing a superseded version of the source, with no event version filed. The event whose own write made the change shows the new content and files its event version. Unpublished events and cases follow the head ([Source versioning](data-model.md#source-versioning)). `PATCH /sources/{id}` takes an optional `version_note`, the note of the source version the write creates, stored only when it creates one, and `publish_event_ids`: each named event gets a new version with the head and the same note in the same transaction, which makes `version_note` required ([Publishing events with the current version](data-model.md#source-versioning)), and the request is refused whole with `400 version_note_required`, `403 not_authorized`, `404 event_not_found`, `409 invalid_state` (not `geolocated`), `409 source_version_not_cited`, or `409 version_limit`. Event writes (`POST /events` and `POST /events/{id}/versions`) carry an optional `note` on the request body (`EventWriteBase.note`), stored on the superseded event version (when applicable), on any new source version, and on each citing event published alongside the write. Each source entry in `sources` (`SourceCreate`) accepts `publish_event_ids`: when that entry edits a source the event owner owns, each other named event receives one new version with every updated head it cites in the same transaction under the same rules and refusals, making `note` required. An event form that posts the head by `source_id` in place of a superseded version it cites points the event at the head with the same role and position. Each other analyst whose published event cites an earlier version receives one `source_version_published` notification per new version; `NotificationRead.source` names the source and, in `version_no`, the version the notification is about.
- **Withheld sources stay cited:** A caller who is not an admin does not read a withheld source, so the list they post leaves it out. Such a write keeps each stored citation of a withheld source that the list leaves out, with its role, at its index in the stored list, and the posted sources take the other positions in their posted order. Keeping the citation is not a change, so a write that changes nothing else answers `409 nothing_changed`. The event version a write files holds the withheld source like any other source, and a version read leaves it out for a reader who is not an admin. `PATCH /cases/{id}` with `source_ids` and an OSA import that updates an event or a case keep such citations the same way. An admin's write removes a citation the list leaves out.
- **Graphic flag ratchet:** Setting `is_graphic: true` on a source marks every version of the source (and any citing event) graphic. Sending `is_graphic: false` on a stored source never clears it; only admin moderation clears the flag.
- **Archived copies:** Link `snapshot_url` values are validated and stored atomically under the rules in [`archival.md`](archival.md) (`snapshot_*` 400 errors on rejection).

### Assist media

An assist run takes its files from X, public Telegram, TikTok and Facebook posts. Stage each file with `POST /uploads/from-link`, then pass the upload IDs in `upload_id` and `additional_upload_ids`. The upload row records the post link and date, so the request carries neither. The server refuses an upload that has no supported post link (`urls.assist_post_url`).

An image captured from an imported video goes through `POST /uploads` with `frame_of` set to the upload ID of the video. It inherits the post of that video. The server trusts the caller that the image is a frame of the video.

A run can group files from different posts. The first upload supplies the run's public link, and each file keeps its own link in the [OSA archive](#osa-exchange) and on retry. To reuse the files of a previous visible run, send `retry_from_run_id` in place of `upload_id`. Any authenticated user with Assist access can reuse a public visible run, optionally adding staged files via `additional_upload_ids` (subject to the 10-file and 1-video limits). `POST /assist/shots` accepts either `upload_id` or `run_id` to detect shots on a staged upload or a previous visible run's video. Clip ranges refer to the original timeline of the one selected video.

### Imagery warnings

Sources with `capture_device` set to `satellite` or `aircraft` carry `warnings` (`{code, message, url}`) computed against [`imagery.md`](imagery.md) (`POST /sources/check` runs the same check live): `short_link`, `provider_not_reopenable`, `permalink_shape`, `provider_unknown`, and `capture_date_missing`. Warnings never block event writes; site sources require at least one reopenable link or fail with `400 imagery_not_reopenable`.

### Rich text

Event `proof` and case `description` are HTML strings sanitized server-side by [`backend/app/services/sanitize.py`](../backend/app/services/sanitize.py):

- **Allowed markup:** `p`, `h2`, `h3`, `strong`, `em`, `s`, `code`, `pre`, `a`, `ul`, `ol`, `li`, `blockquote`, `hr`, `br`, plus `img` in event `proof` only. Allowed attributes are `href` on `a` and `src`/`alt` on `img`. `script` and `style` drop with their content.
- **URL and host pinning:** `href` must use `http` or `https` with a host. Image `src` must be a relative path or an HTTPS URL on the configured media host (`MEDIA_PUBLIC_HOST`, `CLOUDFRONT_DOMAIN`, or `MEDIA_LEGACY_HOSTS`, or the configured S3 endpoint bucket; see [Particularities](engineering.md#particularities)).
- **Size and nesting caps:** At most 200,000 characters, 10,000 `<` characters, 32 nesting levels, and 16 distinct formatting start tags (`invalid_proof` or `invalid_description`). `sanitize.html_text` produces the canonical plain-text projection used for description length caps and full-text search.

### Cases

Cases ([`backend/app/services/cases.py`](../backend/app/services/cases.py)) are single-owner dossiers grouping visible `geolocated` or `draft` events the owner is credited on (as owner or co-geolocator) and collected sources. Titles hold 1 to 255 characters; descriptions are sanitized HTML (images stripped) whose plain-text projection holds 1 to 500 characters (`invalid_description`). Case events order chronologically by occurrence; collected sources keep an explicit `position`. `POST /cases` and `PATCH /cases/{id}` (when `source_ids` is present) cite each visible, live, non-site head directly, whoever owns it (`400 source_not_found` otherwise), and keep the sources a `PATCH` names that the case already holds.

### Sites

A site monitors a named area of interest (`kind` enum, `name` 1 to 255 characters) through dated `satellite` sources and GeoJSON `Polygon` contours in WGS84 (`[lng, lat]`). Contours require closed rings of at least 4 positions, at most 1,000 positions total, no self-intersection, non-zero area (`invalid_zone`), longitude span under 180 degrees (`zone_too_wide`), and spheroid area at most 1,000 km² (`zone_too_large`). Each live source holds at most one live contour; a site's zone on a date is the live contour of the latest source captured on or before that date. Published visible events link semantically with effect `damage`, `destruction`, `activity`, or `other`.

### File limits

| Type | Extensions | Max size | Max pixels |
|---|---|---|---|
| Image | `jpg`, `png`, `webp` | 10 MB | 60 MP (25 MP for avatars) |
| GIF | `gif` | 10 MB (10 MB per frame as PNG) | 60 MP per frame, max 6 frames |
| Video | `mp4`, `webm` | 95 MiB | N/A |

Every uploaded image is header-checked before decoding, rejected if animated or damaged, stripped of metadata, and re-encoded in its declared format. Accepted GIFs (sources and proof only, never avatars) split into per-frame PNGs (`MAX_GIF_FRAMES = 6`). At the HTTP layer, `enforce_request_body_size` caps request bodies at `max_video_size + 10 MB` (`413 upload_too_large`), including chunked streams without `Content-Length`.

### OSA exchange

Vidit imports and exports **OSA 0.5.0** documents (`.osa.json`) and self-contained ZIP packages (`.osa.zip`, containing `document.osa.json` and `files/<sha256><ext>`).

- **Exports:** `GET /events/osa`, `GET /events/{id}/osa`, `GET /cases/{id}/osa`, and `GET /sources/{id}/osa` accept `?format=json` (default) or `?format=zip` and validate every output against the OSA 0.5.0 schema before responding. Batch event exports cap at 500 events for JSON and 100 events for ZIP. Exported media entries identify each file by `sha256` and carry no `url`: a JSON export holds metadata and digests only, and a ZIP package holds the same document plus the files under `files/`. A ZIP export whose stored files exceed 500 MiB answers `413 osa_export_too_large` before any byte is sent. A ZIP export streams as it is written, without `Content-Length`: a stored file that is missing when the export starts is left out of the package and its digest stays in the document, and a read failure inside a file ends the response early instead of completing a corrupt archive.
- **Source versions in exports:** Every version of a source exports under one OSA id: the head's `osa_id`, or the head's `id` when `osa_id` is null. A document holds one entry per source. When an event of the document cites the source, the entry holds the content of the latest version that the document's events cite. Otherwise, as for a source that only a case of the document holds, the entry holds the head's content. The `vidit:version_no` extension field carries version numbers: on a source entry, the number of the version whose content the entry holds; on an event's citation of a source, the number of the version that event cites. A citation whose number is lower than the entry's tells you that the event cites an earlier version. A case's reference to a source carries no version number. A document that carries a source declares the [extension schema](osa-extension.schema.json) in `extensions`. A ZIP package holds only the files its document names.
- **Imports (`POST /osa/import`):** Accepts `application/json` (up to 10 MiB), `application/zip` (up to 100 MiB), or `multipart/form-data` with an optional `conflict_id`. Existing caller-owned events and cases match by `osa_id` or `id`; events and cases update only when the incoming `updated_at` is newer (filing a version snapshot on published events). The snapshot holds each source as it stood before the import, and a changed source follows [source versioning](data-model.md#source-versioning): published events outside the document keep the version they cite. New sources attached only to `draft` events start at `version_no = 0`; unreferenced sources and sources attached to a `geolocated` event or case start at `version_no = 1`, and an existing owned `v0` source promoted by a `geolocated` event or unreferenced import moves to `version_no = 1`. New events meeting the publish floor land as `geolocated`; others land as `draft` with warnings, and set immutable `origin` to `azimut` when event `origin.tool` or document `producer.tool` names Azimut (case-insensitive) and `osa` otherwise (exposed on `EventRead` alongside `origin_url`). The draft event that a geolocation assist run creates has `origin = 'assist'`. Bundled images have metadata stripped and record `original_sha256` when re-encoded. `OsaImportResult` returns counts, warnings, and the affected IDs (`created_event_ids`, `draft_event_ids`, `created_case_ids`, `created_source_ids`).
- **Source versions in imports:** A source entry matches a live non-site head the caller owns first by the head's `osa_id`, by its `id`, or by the `id` of one of its superseded versions, whoever else cites the source. When two entries match one head, the entry that names the head writes it, and the other entry cites it. A matched source whose content equals the entry's content does not change. A matched source whose content differs takes the entry's content as any write by its owner does ([source versioning](data-model.md#source-versioning)): a public source moves to its next version, the events of the document that the import updates cite the new content and file their event versions, and every other published event keeps the version it cites. The content decides, and the import ignores `vidit:version_no` and never stores it. A package file whose digest the matched source already stores is not stored again. When no `osa_id` or `id` matches, the import falls back to [`source_match.match_owner_source`](ingestion.md#same-owner-source-deduplication) (media `sha256` or `original_sha256` when media is declared, or normalized canonical URL when no media is declared and the URL is unambiguous across media files); a fallback hit cites the existing head without modifying its content or re-uploading duplicate files. A source entry that matches no head of the caller becomes a new source the caller owns, with the entry's id as its `osa_id`.
- **Capture fields, clips, graphic state, and authors:** A source's `captured_at` exports as a `time` statement of each event that cites it, with the role `observed` and the source's id. Its `capture_position` exports as a `proof.points` entry with the role `camera`. An import sets both from the event that cites the source: `captured_at` from the first `observed` statement that names the source and holds an instant, and `capture_position` from the first `camera` point. Cited video or audio `clips` (`event_sources.clips`, ordered non-overlapping `{start_s, end_s}` ranges up to 20 per citation) export and import on each event's `sources[]` citation entry, and an Assist run with `clip_ranges` carries them onto its auto-created draft event's video citation. An export writes `graphic` only on a graphic source, because Vidit records no assessment of the others. The exported `authors` of an event or a case are the imported authors, followed by the owner and the credited geolocators that the imported authors do not name.
- **Lossless round-trip:** Passive OSA 0.5.0 fields that Vidit does not edit (`location.confidence`, `location.radius_m`, `location.footprint`, `time` statements, `proof.points`, `authors`, `topics`, `license`, `origin`, `publisher`, file `credit`/`license`) and unknown `prefix:key` extensions persist in `osa_extensions` JSONB columns on `events`, `cases`, `sources`, and `case_sources`, and serialize back on export.
