# Data model

One `events` row carries a geolocation for its whole life. The status it holds says how far along it is, two writes move or correct it, and the tables below hang off it rather than copy it.

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef store fill:#0b5c5b,stroke:#083f3e,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`a write that moves the row`"]:::spec
    l2["`where the row comes from`"]:::shared
    l3["`a status the one row holds`"]:::core
    l4[("`a table that hangs off it`")]:::store
    l1 ~~~ l2 ~~~ l3 ~~~ l4
  end

  submit["`**POST /events**
  a finished geolocation, born published`"]:::shared
  engine["`**persist_detections**
  the ingest engine: bot, paste or archive`"]:::shared

  draft["`**draft**
  drafted_at; sources optional, public from the moment it lands`"]:::core
  geolocated["`**geolocated**
  geolocated_at; ck_events_coords_status makes the coordinate NOT NULL here`"]:::core
  closed["`**closed**
  closed_at and close_reason: rejected draft (v0) or retracted geolocation (v1+)`"]:::core

  vouch["`**publish**
  a person vouches: coordinate, a direct or indirect source with its file, one proof image. A detection is filed as version 0`"]:::spec
  version["`**POST /events/{id}/versions**
  the publish of version 0, then every later correction; refused past 100 versions`"]:::spec
  close["`**close**
  the owner takes the row back, from any live status`"]:::spec

  evidence[("`**sources** + **source_links** + **media**
  the evidence the row rests on; each write posts the whole list`")]:::store
  detection[("`**event_detections**
  where a machine-written row came from: the post, its thread, the entry`")]:::store
  credit[("`**event_geolocators**
  one row per analyst and event: invited, active or departed; the owner is active`")]:::store
  invite["`**POST /events/{id}/geolocator-invites**
  the owner invites; the invitee accepts, and the row turns active`"]:::spec
  versions[("`**event_versions**
  the superseded state, as version_no moves on`")]:::store
  approve["`**POST /events/{id}/approvals**
  an analyst outside the credit attests one version`"]:::spec
  approvals[("`**event_approvals**
  current only on the live version`")]:::store
  ask_review["`**POST /events/{id}/approval-requests**
  a geolocator asks an analyst to approve the row`"]:::spec
  approval_requests[("`**approval_requests**
  open until approved, declined or withdrawn`")]:::store
  leave["`**DELETE /events/{id}/geolocators/{username}**
  the owner removes a co-geolocator, or one leaves: the row turns departed, and the analyst never approves the row`"]:::spec
  reports[("`**content_reports**
  any viewer, signed in or not; a row names an event, a case, a site or a source`")]:::store
  shelve["`**PUT /cases/{id}/events/{event_id}**
  a credited analyst puts the row on one of their named shelves`"]:::spec
  shelves[("`**cases** + **case_events**
  which curated sets the row is on`")]:::store

  engine --> draft
  engine --> detection
  submit --> vouch
  draft --> vouch
  vouch --> geolocated --> version --> geolocated
  vouch --> versions
  engine --> evidence
  vouch --> evidence
  version --> evidence
  vouch --> credit
  geolocated --> invite --> credit
  credit --> leave
  leave --> approval_requests
  version --> versions
  geolocated --> approve --> approvals
  geolocated --> ask_review --> approval_requests
  approve --> approval_requests
  draft --> close
  geolocated --> close
  close --> closed
  geolocated --> reports
  geolocated --> shelve
  draft --> shelve
  shelve --> shelves
```


The two entries on the left show how a row is born: a direct publish (`POST /events`) enters through the [API](api.md), and a machine detection enters through the [ingest engine](ingestion.md). The three statuses and their invariants live on `events` ([`models/event.py`](../backend/app/models/event.py)). Two writes move or correct a row (`publish_version` and `close`). A detection sits at version 0: `publish_version` publishes a detection (filing version 0) and files each superseded snapshot on later edits. `sources`, `source_links`, and `media` store the evidence the row rests on under the [evidence floor](api.md#evidence-floor). The tables on the right track collaboration and curation: `event_geolocators` records shared credit, `event_detections` stores machine-import provenance, `event_versions` holds superseded snapshots, `event_approvals` and `approval_requests` track analyst peer review, `content_reports` holds viewer reports, and `cases` with `case_events` and `case_sources` hold curated dossiers.


## Schema overview

```mermaid
erDiagram
    users {
        UUID id PK
        VARCHAR username
        VARCHAR email
        VARCHAR password_hash
        VARCHAR x_handle "nullable, UNIQUE, admin-linked bot-attribution handle"
        VARCHAR bluesky_handle "nullable, UNIQUE, admin-linked Bluesky handle"
        VARCHAR bluesky_did "nullable, UNIQUE, immutable Bluesky DID"
        BOOLEAN is_active
        BOOLEAN is_admin
        TIMESTAMPTZ last_seen_at "nullable, throttled activity stamp"
        TIMESTAMPTZ deleted_at "nullable, soft-delete"
        INTEGER token_version "session-invalidation counter"
        TEXT bio "nullable, profile blurb"
        TEXT avatar_url "nullable"
        JSONB external_links "default {}, linktree-style"
        VARCHAR terms_version "nullable, latest accepted Terms of Service"
        TIMESTAMPTZ terms_accepted_at "nullable"
        BOOLEAN is_invite_minting_enabled "admin switch over sponsored invites"
        TIMESTAMPTZ assist_quota_reset_at "nullable, resets UTC-day assist quotas"
        TIMESTAMPTZ created_at
    }

    audit_log {
        UUID id PK
        UUID actor_id FK "nullable, the acting account"
        TEXT action
        JSONB target "nullable, NULL for most actions on one's own account"
        TIMESTAMPTZ created_at
    }

    api_tokens {
        UUID id PK
        UUID user_id FK
        VARCHAR name
        VARCHAR token_hash "sha256 of the secret"
        VARCHAR prefix "the secret's first 12 characters"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ last_used_at "nullable"
    }

    password_reset_tokens {
        UUID id PK
        UUID user_id FK
        TEXT token_hash
        TIMESTAMPTZ expires_at
        TIMESTAMPTZ consumed_at "nullable"
        TIMESTAMPTZ created_at
    }

    invite_codes {
        UUID id PK
        VARCHAR code
        UUID used_by_id FK "nullable, audit-only"
        TIMESTAMPTZ used_at "nullable, redemption stamp"
        TIMESTAMPTZ expires_at "nullable"
        TIMESTAMPTZ revoked_at "nullable"
        VARCHAR x_handle "nullable, bound handle copied at redemption"
        VARCHAR bluesky_handle "nullable, bound Bluesky handle copied at redemption"
        VARCHAR bluesky_did "nullable, bound Bluesky DID copied at redemption"
        UUID created_by_id FK "nullable, the sponsor"
        TIMESTAMPTZ created_at
    }

    pending_registrations {
        UUID id PK
        VARCHAR email UK
        VARCHAR username UK
        VARCHAR password_hash
        UUID invite_code_id FK
        TEXT token_hash UK
        TIMESTAMPTZ expires_at
        VARCHAR terms_version "nullable, copied to the account at confirmation"
        TIMESTAMPTZ terms_accepted_at "nullable"
        TIMESTAMPTZ created_at
    }

    events {
        UUID id PK
        UUID owner_id FK "edit-rights owner"
        VARCHAR title
        GEOMETRY coords "nullable, the subject; required at geolocated"
        TEXT proof "sanitized HTML"
        DATE occurred_date "nullable"
        TIME occurred_time "nullable, optional UTC hour"
        UUID osa_id "nullable, external OSA UUID"
        JSONB osa_extensions "default {}, passive OSA fields and extensions"
        TIMESTAMPTZ drafted_at "nullable, entered draft"
        TIMESTAMPTZ geolocated_at "nullable, entered geolocated"
        TIMESTAMPTZ closed_at "nullable, entered closed"
        VARCHAR status "draft | geolocated | closed"
        VARCHAR origin "manual | x_bot | x_archive | bluesky_bot | azimut | osa | assist"
        TEXT close_reason "nullable, free-text"
        TIMESTAMPTZ deleted_at "nullable, admin soft-delete"
        TIMESTAMPTZ hidden_at "nullable, admin takedown"
        INTEGER version_no "which version the live row is: 0 until published"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
    }

    event_versions {
        UUID id PK
        UUID event_id FK
        INTEGER version_no "the version this row holds"
        UUID edited_by_id FK "nullable, who superseded it"
        TEXT note "nullable, capped at 280 chars by the schema"
        JSONB snapshot "the editable fields as they stood, blank once redacted"
        TIMESTAMPTZ created_at "when the edit happened"
        TIMESTAMPTZ redacted_at "nullable, when an admin blanked it"
        UUID redacted_by_id FK "nullable, which admin did"
    }

    content_reports {
        UUID id PK
        UUID event_id FK "nullable, NULL once the event is hard-deleted"
        UUID case_id FK "nullable, a second target"
        UUID site_id FK "nullable, a third target"
        UUID source_id FK "nullable, a fourth target"
        UUID assist_run_id FK "nullable, a fifth target; one target per row"
        VARCHAR reason "illegal_content | graphic_not_flagged | copyright | privacy | other"
        TEXT details "nullable for graphic flags, required (10-2000 chars) for takedown notices"
        UUID reporter_id FK "nullable, anonymous reports leave this NULL"
        VARCHAR reporter_name "nullable, full name or organization; reaped 365 days after resolution"
        VARCHAR reporter_email "nullable, normalized email for DSA receipt/decision; reaped 365 days after resolution"
        BOOLEAN good_faith_confirmed "DSA art. 16 good-faith declaration"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ resolved_at "nullable"
        VARCHAR resolution "nullable, marked_graphic | hidden | dismissed"
        TEXT resolution_note "nullable, optional moderator note sent with the decision email"
        UUID resolved_by_id FK "nullable"
    }

    event_detections {
        UUID event_id PK, FK
        TEXT from_url "the post the row was imported from"
        BIGINT from_post_id "nullable, the re-import match anchor"
        BIGINT_ARRAY thread_post_ids "nullable, the thread's X post ids"
        TEXT_ARRAY thread_post_uris "nullable, the thread's AT Protocol post URIs"
        TIMESTAMPTZ post_at "nullable, analyst's post time"
    }

    event_geolocators {
        UUID event_id PK, FK
        UUID user_id PK, FK
        VARCHAR state "invited | active | departed"
        TIMESTAMPTZ invited_at "nullable, set while invited"
        TIMESTAMPTZ joined_at "nullable, set while active"
        TIMESTAMPTZ departed_at "nullable, the first departure"
    }

    event_approvals {
        UUID id PK
        UUID event_id FK
        INT version_no "the version attested"
        UUID reviewer_id FK "the approving analyst"
        TIMESTAMPTZ created_at
    }

    approval_requests {
        UUID id PK
        UUID event_id FK
        INT version_no "live when sent"
        UUID requester_id FK
        UUID target_user_id FK "the analyst asked"
        VARCHAR status "open, approved, declined, withdrawn"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ resolved_at "nullable"
    }

    event_sources {
        UUID event_id PK,FK
        UUID source_id PK,FK
        VARCHAR role "nullable: direct | indirect | context"
        JSONB clips "nullable, ordered start_s and end_s ranges"
        SMALLINT position "the source's place in the event's list"
    }

    sources {
        UUID id PK
        UUID owner_id FK "nullable, non-site source owner"
        UUID site_id FK "nullable, the site that holds it"
        UUID author_id FK "nullable, a site source's analyst"
        UUID duplicated_from_source_id FK "nullable, head of the source this one duplicates"
        UUID head_id FK "nullable, set on a superseded version: the source it is a version of"
        INTEGER version_no "0 for a draft source, 1+ once validated or created by an analyst"
        TEXT version_note "nullable, the owner's note on the write that produced this version"
        TEXT note "nullable, a site source's note"
        TIMESTAMPTZ removed_at "nullable, a site source out of the live state"
        TIMESTAMPTZ deleted_at "nullable, soft-delete"
        TIMESTAMPTZ hidden_at "nullable, admin takedown"
        VARCHAR title "empty string for none"
        VARCHAR capture_device "nullable, one of the 8 OSA capture devices"
        TIMESTAMPTZ captured_at "nullable, when the media was captured"
        GEOMETRY capture_position "nullable, where a capture was shot from"
        BOOLEAN is_graphic "death, injury or human remains"
        UUID osa_id "nullable, external OSA UUID"
        JSONB osa_extensions "nullable, passive OSA fields and extensions"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
    }

    source_links {
        UUID id PK
        UUID source_id FK
        TEXT url "UNIQUE per source"
        TIMESTAMPTZ posted_at "nullable, when the media was posted there"
        VARCHAR posted_at_precision "instant | day"
        TEXT snapshot_url "nullable, the archived copy"
        VARCHAR archive_provider "nullable: wayback | archive_today | ghostarchive | other"
        TIMESTAMPTZ archived_at "nullable, when the copy was recorded"
        TIMESTAMPTZ created_at
    }

    source_tags {
        UUID source_id FK
        UUID tag_id FK
    }

    uploads {
        UUID id PK
        UUID uploader_id FK
        TEXT storage_key
        VARCHAR kind "image | video"
        VARCHAR purpose "source | proof"
        VARCHAR sha256
        VARCHAR original_sha256 "nullable, digest before re-encode"
        VARCHAR mime "nullable, stored MIME type"
        TEXT original_filename "nullable"
        TEXT source_url "nullable, post the file was imported from"
        TIMESTAMPTZ source_posted_at "nullable"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ expires_at "24 hours after created_at"
    }

    media {
        UUID id PK
        UUID source_id FK "nullable, UNIQUE, a source's file"
        UUID event_id FK "nullable, a proof image's event"
        TEXT storage_url
        VARCHAR kind
        VARCHAR sha256 "hex-encoded SHA-256 of uploaded bytes"
        VARCHAR original_sha256 "nullable, digest before re-encode"
        VARCHAR mime "nullable, stored MIME type"
        TEXT original_filename "nullable, client-supplied filename"
        TIMESTAMPTZ created_at
    }

    tags {
        UUID id PK
        VARCHAR name
        TIMESTAMPTZ created_at
    }

    event_tags {
        UUID event_id FK
        UUID tag_id FK
    }

    conflicts {
        UUID id PK
        VARCHAR name "UNIQUE"
        VARCHAR wikidata_id "nullable, UNIQUE, sync natural key"
        INT start_year "nullable"
        BOOLEAN is_ongoing
        TIMESTAMPTZ last_seen_at "nullable, last sync sighting"
        VARCHAR tier "nullable, major | minor | conflict"
        VARCHAR origin "sync | manual"
        TIMESTAMPTZ created_at
    }

    event_conflicts {
        UUID event_id FK
        UUID conflict_id FK
    }

    cases {
        UUID id PK
        UUID owner_id FK "the one owner"
        VARCHAR title
        TEXT description "what the case holds, sanitized HTML"
        TEXT description_text "its plain-text projection"
        UUID osa_id "nullable, external OSA UUID, unique per owner"
        JSONB osa_extensions "default {}, passive OSA fields and extensions"
        TIMESTAMPTZ hidden_at "nullable, admin takedown"
        TIMESTAMPTZ deleted_at "nullable, pending erasure"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
    }

    case_events {
        UUID case_id FK
        UUID event_id FK
        TIMESTAMPTZ added_at
    }

    case_sources {
        UUID case_id PK,FK
        UUID source_id PK,FK
        INTEGER position "source order in the case"
        TIMESTAMPTZ added_at
        JSONB osa_extensions "default {}"
    }

    sites {
        UUID id PK
        UUID owner_id FK "the creator"
        VARCHAR name "versioned"
        VARCHAR kind "versioned"
        INTEGER version_no "the live state's version"
        TIMESTAMPTZ hidden_at "nullable, admin takedown"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
    }

    site_versions {
        UUID id PK
        UUID site_id FK
        INTEGER version_no "the version this row holds"
        UUID edited_by_id FK "nullable, SET NULL"
        TEXT note "nullable, the owner's note on the edit"
        JSONB snapshot "name, kind, each source and its contour"
        TIMESTAMPTZ created_at "when the write superseded it"
    }

    site_contours {
        UUID id PK
        UUID site_id FK
        UUID source_id FK "the site source that shows it"
        UUID author_id FK "nullable, SET NULL"
        GEOMETRY zone "POLYGON 4326, GIST"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ superseded_at "nullable, NULL while live"
    }

    event_site_links {
        UUID event_id PK,FK
        UUID site_id PK,FK
        VARCHAR effect
        TIMESTAMPTZ linked_at
    }

    follows {
        UUID follower_id FK
        UUID followed_id FK
        TIMESTAMPTZ created_at
    }

    notifications {
        UUID id PK
        UUID user_id FK "the recipient"
        VARCHAR kind "one value of NOTIFICATION_KINDS"
        UUID actor_id FK "nullable, who acted"
        UUID event_id FK "nullable, what it concerns"
        UUID approval_id FK "nullable, the approval an approval_received row reports"
        UUID source_id FK "nullable, the head a source_version_published row is about"
        INT source_version_no "set with source_id, the version the row is about"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ read_at "nullable, NULL is unread"
    }

    notification_deliveries {
        UUID id PK
        UUID notification_id FK
        VARCHAR status "queued | running | done | failed | skipped"
        INTEGER attempt_count "provider refusals"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ claimed_at "nullable"
        TIMESTAMPTZ sent_at "nullable"
    }

    user_preferences {
        UUID user_id PK
        JSONB notification_overrides "per-kind email overrides only"
        JSONB display "palette, theme, help_tooltips"
        VARCHAR approval_request_audience "following, everyone, nobody"
        TIMESTAMPTZ updated_at
    }

    bot_mentions {
        UUID id PK
        BIGINT mention_post_id "UNIQUE, X snowflake"
        VARCHAR author_x_handle
        JSONB payload "nullable, cleared once done"
        VARCHAR status "queued | running | done | failed"
        INTEGER attempt_count
        VARCHAR outcome "nullable, set when done"
        INTEGER created_event_count
        BIGINT reply_post_id "nullable"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ processed_at "nullable"
    }

    bot_catch_up_cursor {
        SMALLINT id PK "always 1"
        BIGINT newest_post_id "nullable, the next pull's since_id"
        TIMESTAMPTZ pulled_at
    }

    bluesky_bot_mentions {
        UUID id PK
        TEXT mention_uri "UNIQUE, AT Protocol post URI"
        VARCHAR author_did
        VARCHAR author_handle
        JSONB payload "nullable, cleared once done"
        VARCHAR status "queued | running | done | failed"
        INTEGER attempt_count
        VARCHAR outcome "nullable, set when done"
        INTEGER created_event_count
        TEXT reply_uri "nullable"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ processed_at "nullable"
    }

    bluesky_bot_cursor {
        SMALLINT id PK "always 1"
        TIMESTAMPTZ newest_indexed_at "nullable, watermark of last polled notification"
        TIMESTAMPTZ polled_at
    }

    archive_import_jobs {
        UUID id PK
        UUID owner_id FK
        TEXT zip_key
        VARCHAR status "queued | running | done | failed"
        INTEGER attempt_count
        INTEGER estimated_post_count "nullable"
        INTEGER processed_detection_count
        INTEGER detection_count "nullable"
        INTEGER created_count
        INTEGER updated_count
        INTEGER skipped_count
        INTEGER failed_count
        TEXT error "nullable"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ started_at "nullable"
        TIMESTAMPTZ finished_at "nullable"
    }

    assist_runs {
        UUID id PK
        UUID user_id FK
        VARCHAR mode "geolocate | prove"
        VARCHAR status "queued | running | succeeded | failed | cancelled"
        VARCHAR outcome "nullable, place | area | multiple_locations | none"
        VARCHAR source_kind "link | upload | osa | source"
        JSONB source_media "nullable, key, kind, source_index and optional source_url per file"
        TIMESTAMPTZ source_posted_at "nullable"
        UUID source_id FK "nullable, SET NULL"
        UUID published_event_id FK "nullable, SET NULL"
        JSONB search_area "nullable"
        JSONB clip_ranges "nullable, start_s and end_s per clip"
        VARCHAR dedup_key "nullable, SHA-256 of canonical inputs"
        VARCHAR media_key "nullable, SHA-256 of sorted media digests"
        JSONB result_summary "nullable"
        JSONB steps "nullable"
        JSONB metrics "nullable"
        DOUBLE cost_usd "nullable"
        TIMESTAMPTZ created_at
        TIMESTAMPTZ started_at "nullable"
        TIMESTAMPTZ finished_at "nullable"
        TIMESTAMPTZ hidden_at "nullable, admin takedown"
    }

    users |o--o{ invite_codes : "used_by_id"
    users |o--o{ invite_codes : "created_by_id"
    invite_codes ||--o{ pending_registrations : "invite_code_id"
    users ||--o{ password_reset_tokens : "user_id"
    users ||--o{ api_tokens : "user_id"
    users |o--o{ audit_log : "actor_id"
    users ||--o{ events : "owner_id"
    events ||--o{ event_sources : "event_id"
    sources ||--o{ event_sources : "source_id"
    sites |o--o{ sources : "site_id"
    users |o--o{ sources : "author_id"
    users |o--o{ sources : "owner_id"
    sources |o--o{ sources : "duplicated_from_source_id"
    sources |o--o{ sources : "head_id"
    sources ||--o{ source_links : "source_id"
    sources ||--o{ source_tags : "source_id"
    tags ||--o{ source_tags : "tag_id"
    sources ||--o| media : "source_id"
    events ||--o{ media : "event_id"
    users ||--o{ uploads : "uploader_id"
    events ||--o{ event_tags : "event_id"
    tags ||--o{ event_tags : "tag_id"
    events ||--o{ event_conflicts : "event_id"
    conflicts ||--o{ event_conflicts : "conflict_id"
    events ||--o{ event_geolocators : "event_id"
    users ||--o{ event_geolocators : "user_id"
    events ||--o| event_detections : "event_id"
    events ||--o{ event_approvals : "event_id"
    users ||--o{ event_approvals : "reviewer_id"
    events ||--o{ approval_requests : "event_id"
    users ||--o{ approval_requests : "requester_id"
    users ||--o{ approval_requests : "target_user_id"
    events ||--o{ event_versions : "event_id"
    users |o--o{ event_versions : "edited_by_id"
    users |o--o{ event_versions : "redacted_by_id"
    events |o--o{ content_reports : "event_id"
    cases |o--o{ content_reports : "case_id"
    sites |o--o{ content_reports : "site_id"
    sources |o--o{ content_reports : "source_id"
    assist_runs |o--o{ content_reports : "assist_run_id"
    users |o--o{ content_reports : "reporter_id"
    users |o--o{ content_reports : "resolved_by_id"
    users ||--o{ cases : "owner_id"
    cases ||--o{ case_events : "case_id"
    events ||--o{ case_events : "event_id"
    cases ||--o{ case_sources : "case_id"
    sources ||--o{ case_sources : "source_id"
    users ||--o{ sites : "owner_id"
    sites ||--o{ site_versions : "site_id"
    users |o--o{ site_versions : "edited_by_id"
    sites ||--o{ site_contours : "site_id"
    sources ||--o{ site_contours : "source_id"
    users |o--o{ site_contours : "author_id"
    sites ||--o{ event_site_links : "site_id"
    events ||--o{ event_site_links : "event_id"
    users ||--o{ follows : "follower_id"
    users ||--o{ follows : "followed_id"
    users ||--o{ notifications : "user_id"
    users |o--o{ notifications : "actor_id"
    events |o--o{ notifications : "event_id"
    notifications |o--o| notification_deliveries : "notification_id"
    users ||--o| user_preferences : "user_id"
    event_approvals |o--o{ notifications : "approval_id"
    sources |o--o{ notifications : "source_id"
    users ||--o{ archive_import_jobs : "owner_id"
    users ||--o{ assist_runs : "user_id"
    sources |o--o{ assist_runs : "source_id"
    events |o--o{ assist_runs : "published_event_id"
```

---

## Models and database invariants

[`backend/app/models/`](../backend/app/models/) and [`backend/alembic/versions/`](../backend/alembic/versions/) are the single source of truth for column types, nullability, defaults, foreign keys, and single-table indexes. Table and column names follow the [schema naming convention](engineering.md#schema-naming-convention). CI runs `uv run alembic check` against a migrated database to verify that ORM models and migrations stay identical.

PostgreSQL 16 installs the `postgis`, `unaccent`, and `pg_trgm` extensions plus the `simple_unaccent` text-search configuration (`COPY = simple` with `unaccent` filtering). The database defines no SQL triggers; service functions enforce cross-table state transitions under row locks ([Request concurrency](engineering.md#request-concurrency)).

### Cross-table constraints and non-obvious indexes

- **Single-parent and single-target CHECKs:** `media` enforces `ck_media_one_parent` (`num_nonnulls(source_id, event_id) = 1`) so every stored file belongs either to a source or to an event proof body. `content_reports` enforces `ck_content_reports_one_target` (`num_nonnulls(event_id, case_id, site_id, source_id, assist_run_id) <= 1`); allowing zero targets lets `ON DELETE SET NULL` preserve a report row after its target is hard-deleted, while API routes always set exactly one target on insert. `sources` enforces `ck_sources_version_no_nonnegative` (`version_no >= 0`) and `ck_sources_head_fields` (`head_id IS NULL OR (site_id IS NULL AND osa_id IS NULL)`) so a superseded version is never a site source or the target of an OSA import.
- **Event lifecycle CHECKs:** `events` enforces status and origin integrity at the database level: `ck_events_status_valid`, `ck_events_origin_valid`, `ck_events_coords_status` (`geolocated` requires `coords IS NOT NULL`), `ck_events_geolocated_stamp`, `ck_events_closed_stamp`, and `ck_events_version_published` (`draft` requires `version_no = 0`, `geolocated` requires `version_no > 0`, and `version_no >= 0`).
- **Unique and partial unique indexes:**
  - `uq_events_owner_osa_id` and `uq_cases_owner_osa_id` on `(owner_id, osa_id) WHERE osa_id IS NOT NULL` keep OSA identifiers unique per owner while allowing multiple analysts to import independent copies of the same OSA record.
  - `uq_event_approvals_analyst` on `(event_id, version_no, reviewer_id)` allows at most one approval per analyst and version.
  - `uq_approval_requests_open` enforces at most one `open` approval request per `(event_id, target_user_id, requester_id)` without blocking re-requests after resolution.
  - `uq_site_contours_live_source` on `(source_id) WHERE superseded_at IS NULL` allows at most one live contour per site source while retaining superseded contours for version history.
  - `pending_registrations` uses plain `UNIQUE` constraints on `email` and `username` rather than partial indexes because `expires_at > now()` is `STABLE`, not `IMMUTABLE`, in PostgreSQL; registration clears expired rows inline before inserting.
- **Expression and full-text indexes coupled to query code:**
  - `ix_events_timeline_at_id` (partial expression index on `(feed_at, id)` for visible non-closed events) must match `models/event.py::feed_at` verbatim so PostgreSQL uses the index for `GET /feed`.
  - `ix_content_reports_queue` on `((resolved_at IS NOT NULL), created_at DESC, id DESC)` must match the admin moderation queue `ORDER BY`.
  - GIN full-text indexes on `users` (`ix_users_search_fts`), `cases` (`ix_cases_search_fts`), `events` (`ix_events_search_fts`), and `sources` (`ix_sources_search_fts`) use `to_tsvector('simple_unaccent', ...)` expressions that must match [`services/search.py`](../backend/app/services/search.py) verbatim.
- **Single-owner sources, citations, orphan safety, and singletons:** Non-site `sources` rows have one `owner_id` and can be unlinked or linked by `event_sources` and `case_sources`. Every live, unhidden non-site head owned by a live account is publicly readable and attachable, whether at `version_no = 0` (draft) or `version_no >= 1`. Attaching a source to an event or a case cites that row, whoever owns it. Only the owner changes a source's content: an event write that changes another analyst's source answers `403 not_authorized` (`services/events/sources.py::_action_for`), and an OSA import writes only sources the importer owns, whoever else cites them (`services/osa/importing.py::_lock_reusable_sources`). Both X ingestion and OSA import reuse matching caller-owned live heads through `services/source_match.py::match_owner_source` ([same-owner source deduplication](ingestion.md#same-owner-source-deduplication)). A form that edits a source its event owner owns writes that row ([Source versioning](#source-versioning)). `POST /sources/{id}/duplicate` creates a `v1` row the caller owns from the content of one version of another analyst's source, with `duplicated_from_source_id` set to that source's head and `media` cloned onto the same `storage_url`. Detaching a source in an event form or deleting a case leaves the source intact unless the event form explicitly passes `replaces_draft_source_id` when swapping an unused `v0` draft source for a cited match. `services/events/sources.py::delete_orphan_sources` deletes unused owner heads during detection re-import (`draft_only=True`, deleting only replaced `version_no = 0` heads with no remaining event or case citations), during an event write that names `replaces_draft_source_id` (`draft_only=True`, deleting only the replaced unhidden `version_no = 0` head when nothing else cites it), during owner event close with `delete_source_ids` (`exclude_event_id=event.id`, deleting only named caller-owned non-site heads cited only by the closed event with no other event or case citations across any version, omitting withheld sources for non-admins), and during admin hard-delete of an event (`keep_sources=False`, deleting unused heads owned by the event owner after handing over other analysts' case citations). It never removes a superseded version without its head. `bot_catch_up_cursor` enforces a single-row table via `ck_bot_catch_up_cursor_single_row` (`id = 1`). `follows` enforces `ck_follows_no_self_follow` (`follower_id <> followed_id`).

---

## Design decisions

### Event lifecycle and five kinds of time

One `events` row carries a geolocation across its entire lifecycle (`draft`, `geolocated`, `closed`). Publishing a detection updates the same row in place instead of copying it, preserving stable UUID URLs, detection provenance, and links.

Vidit separates five timestamps because each marks a distinct step:

1. `events.occurred_date` (+ optional naive UTC `occurred_time`): editorial real-world date, often known only to the day.
2. `sources.captured_at`: UTC instant when media was captured.
3. `source_links.posted_at` (with `posted_at_precision` `instant` or `day`): UTC timestamp when media was published at a URL.
4. `event_detections.post_at`: UTC timestamp of the analyst's X post on the machine ingestion path.
5. `events.created_at`: UTC timestamp when the Vidit row was created.

### Soft-delete, takedown, and account liveness

Soft-delete (`deleted_at`) and moderation takedown (`hidden_at`) are distinct reversible axes. Public reads filter on `deleted_at IS NULL AND hidden_at IS NULL` and a live owner (`users.deleted_at IS NULL`).

- **Account liveness:** `User.is_live` requires `is_active` and `deleted_at IS NULL`. Soft-deleting a user blocks authentication immediately and hides their profile, cases, and sites while preserving rows for restoration. It hands the citations of the user's non-site sources to each other citing analyst, the heirs of handed-over events included, through `hand_over_citations`, and deletes no source and no file; `token_version` invalidates issued session JWTs on logout, password change, password reset, and soft-delete.
- **Withheld assist runs:** A withheld assist run answers `404 assist_run_not_found` to every reader but an admin, its author included, on the run read, the run lists, and the OSA download (`services/assist.py::visible_runs`). Its author neither retries it nor creates its draft. The draft event that the run created is a separate row and keeps its own state.
- **Erasure handovers:** Hard-deleting a user hands live co-geolocated events to the earliest live co-geolocator (`hand_over_owned_events`), and deletes every non-site source the user owns once each other analyst who cites one holds their own duplicate (`services/sources.py::delete_heads`).
- **Withheld sources:** A reader who is not an admin receives no content of a withheld source through any read that embeds it: the event detail and the event write responses, the detection queue, event version snapshots, card thumbnails and case cover tiles, case tags, and OSA exports leave it out (`services/events/sources.py::shown_event_sources`). Each snapshot entry names the head of its source in `source_id`, which no read returns, and a version read leaves out each entry whose head is withheld. An entry with no `source_id`, or whose head no longer exists, is left out when it shares a stored file or a link URL with a withheld source.
- **Events that a withheld source holds up:** `services/moderation.py::move_takedown` withholds each `geolocated` event that a source it withholds leaves below the publish floor for readers (`check_publish_floor` over the sources that are not withheld), through the same takedown and audit row as a moderator's, with the source in the audit row's `target.source_id`. When the source is restored, each event whose latest `event_hidden` audit row names a source and that meets the floor again is restored. An event whose latest `event_hidden` row names no source, because a moderator withheld it before or after the source, stays withheld. Withholding a source creates no duplicate and no version.
- **Deferred case erasure:** Deleting a case with an open content report sets `cases.deleted_at` until the last open report resolves, at which point `services/moderation.py::resolve_report` completes erasure.

### Event and site versioning

Both `event_versions` and `site_versions` store full JSONB snapshots rather than per-field diffs so historical URLs (`/events/{id}/vN`, `/sites/{id}/versions/{n}`) render directly from one row without replaying a log. Unchanged writes file nothing, and both cap at 100 versions.

- **Events:** Detections stay at `version_no = 0`; publishing files version 0 and advances to version 1. Version numbers are permanent public addresses; admin redaction blanks `snapshot` in place (`redacted_at`) without renumbering.
- **Sites:** Every edit, source addition, or source removal locks the site row, files a snapshot naming live sources and their contours, and increments `version_no`. Removed site sources keep their `sources` row (`removed_at`) and replaced contours keep their `site_contours` row (`superseded_at`) so historical versions stay readable. A site's zone on any date is computed at read time (`services/sites/reads.py::zones_at`) as the live contour of the latest source captured on or before that date. `event_site_links` holds semantic live links only, with no version history.

### Source versioning

A non-site source is one row, the head. The head holds the source's identity (`id`, `osa_id`, its case links) and its latest content. Machine-created sources for `draft` events start at `version_no = 0` (`Draft`). Analyst-created sources (`POST /sources`, event forms, `POST /sources/{id}/duplicate`, and OSA sources not restricted to `draft` events) start at `version_no = 1`. Every live, unhidden non-site head owned by a live account is publicly visible.

- **Content:** A source's content is its title, capture fields, links with their archived copies, tags, file, and `osa_extensions`, where an empty `osa_extensions` and a null one hold the same content. `is_graphic` and `hidden_at` are moderation state: a change to either applies to the head and to every superseded version, and creates no version.
- **When the version number moves:** `services/events/sources.py::keep_cited_version` runs after every write to a source's content: `PATCH /sources/{id}`, an event form, and `POST /osa/import`. A `v1+` source increments `version_no` on every content edit, up to 100 versions (`409 version_limit` past that, unless the only change is archived copies). A `v0` source cited by any `geolocated` event (owned by the writer or another analyst) follows the same rule: any content edit archives `v0` as a superseded row, increments the head to `v1`, and notifies citing analysts. A `v0` source not cited by any `geolocated` event moves to `v1` without creating a superseded `v0` row on its first `PATCH /sources/{id}` save (even when no content fields changed, with no version note required) or when the owner publishes a citing `draft` event. Detection re-imports replace unused `v0` heads at `v0` without creating versions.
- **When a superseded version is stored:** Every write where `keep_cited_version` increments `version_no` (`version_no >= 1` or at least one `geolocated` event cites `v0`) stores the previous content on a new row, the superseded version, whether or not an event cites it. That row carries `head_id`, the previous `version_no` and its `version_note`, the same owner, and a `media` row cloned onto the same `storage_url`, so the stored file is shared and never copied. When a published event (`version_no > 0`) cites the head, its `event_sources` row points at the superseded version. The write locks the head and the published events it re-points, and answers `409 lock_timeout` when one of those events is being written.
- **Which rows follow the head:** The event whose own form or import made the change stays on the head, and that write files the event version as any correction does. Unpublished events (`draft`) and cases always cite the head. These rules hold for every event and case that cites the source, whoever owns it.
- **Version notes:** A `PATCH /sources/{id}` that creates a version on a `v1+` source stores its `version_note` on the head as the note of the new version, as an event version keeps the note of the edit that produced it. Promoting a `v0` source to `v1` requires no version note. A write that creates no version stores no note. A version that an event form or an OSA import creates has no note, and a duplicate starts without one.
- **Publishing events with the current version:** `PATCH /sources/{id}` with `publish_event_ids` points the caller's own published (`geolocated`) events that cite a superseded version of the source at the head once the write is applied (`services/sources.py::_publish_event_versions`). Each event files an event version through `versions.file_version` with `version_note`, so the snapshot, the re-approval request and the version ceiling apply as for an event edit, and its `event_sources` row points at the head with the same role and position. The superseded version stays. An event form publishes its own event with the head by posting the head with `source_id` in place of the superseded version.
- **Telling the analysts who cite an earlier version:** When `keep_cited_version` moves the head to its next version, each analyst other than the writer whose `geolocated` event, neither deleted nor withheld, cites a superseded version of the head receives one `source_version_published` notification for that version, however many of their events cite it (`services/notifications.py::notify_source_version_published`). The row names the writer as its actor, the head in `source_id` and the new version in `source_version_no` (`ck_notifications_source_version` sets it exactly when `source_id` is set), and leads to the source page. A write that creates no version, such as a graphic flag change, notifies nobody. The analyst points an event at the head from its edit form.
- **Superseded versions are immutable:** A write that changes or deletes one answers `409 source_version_superseded`. Lists, search, the source picker, profiles, and `POST /sources/probe` read heads only. `GET /sources/{id}` serves a superseded version with its `head_id` to every reader who reads its head, whether or not an event cites it. Withholding and the graphic flag apply to every version and leave the `updated_at` of a superseded version unchanged: it is the date the content of that version was written. Redaction applies only to the whole source: an admin withholds the source.
- **Lifetime:** A superseded version lives as long as its head. Deleting a head deletes its superseded versions (`ON DELETE CASCADE`), and the sweep after the commit frees each file that no other row names. A head is deleted by `DELETE /sources/{id}`, by `POST /events/{id}/close` when named in `delete_source_ids` and no other event or case cites any version of it, by detection re-import (`delete_orphan_sources(..., draft_only=True)`) when replacing an unused `v0` head, by an event write naming `replaces_draft_source_id` when replacing an unused `v0` head with a cited match, by the hard deletion of its owner's account or an event (`keep_sources=False`), and by the source merge script. Detaching a source from an event without `replaces_draft_source_id` or deleting a case leaves the source intact. A version that no event cites keeps no head alive. A head counts the events citing any of its versions: `DELETE /sources/{id}` answers `409 source_in_use` while a live event of the owner cites any version.
- **A deleted source stays with the analysts who cite it:** Before a head is deleted by `DELETE /sources/{id}`, by the hard deletion of its owner's account, or by the hard deletion of an event (`keep_sources=False`), and when its owner's account is soft-deleted, `hand_over_citations` gives each other analyst whose event or case cites a version of it a duplicate of that version they own. The duplicate is a new head at version 1 holding that version's content, with the version's `is_graphic` and `hidden_at`, no `osa_id`, a `media` row on the same `storage_url`, and `duplicated_from_source_id` naming the deleted head, which `ON DELETE SET NULL` then clears. Their `event_sources` and `case_sources` rows move to it with the same role, position, and case fields. An event that cited a superseded version cites the head of its duplicate, which holds the same content. No event version is filed and no approval changes. The write locks the heads, then the citing events and cases without waiting, and answers `409 lock_timeout` when one of them is being written.
- **One OSA id per source:** The head's `osa_id`, or the head's `id` when `osa_id` is null, is the OSA id of every version of the source. A superseded version has no `osa_id` of its own and exports under its head's OSA id, with its `version_no` in the `vidit:version_no` extension field ([OSA exchange](api.md#osa-exchange)). An OSA import by the owner that names a superseded version by its `id` writes its head.
- **Event snapshots:** `event_versions.snapshot` inlines source content, so an event's history reads without the `sources` rows.
- **One head per content and owner:** After [`merge_duplicate_sources.py`](engineering.md#merge-duplicate-sources) runs with `--apply`, no two live, non-site, unhidden heads of one owner hold the same content. Two heads hold the same content when `read_content` reads the same values off both, with the file compared by `sha256`, `kind`, `mime`, `original_sha256`, and `original_filename` rather than by `storage_url`. The groups the script skips are the exceptions, and its output lists them. Heads that share a file digest or a link URL but differ in content stay apart, each with its own stored object, and the output counts them per owner. The same run turns each duplicate (a head with `duplicated_from_source_id`) that holds the content of its public original into a citation of the original, except the duplicates its output lists.

### PostGIS geometry invariants

Coordinates and site contours use PostGIS `GEOMETRY` columns (`POINT` SRID 4326 for `events.coords` and `sources.capture_position`; `POLYGON` SRID 4326 for `site_contours.zone`) with GIST indexes on `events.coords` and `site_contours.zone` rather than separate `lat`/`lng` float columns. PostGIS enables native bounding-box filtering, proximity sorting, and polygon overlap queries directly through GeoAlchemy2. Every coordinate passes `validate_coordinates`, and every site polygon must be closed, valid, non-self-intersecting, under 180 degrees wide, and at most 1,000 km² on the spheroid.

### Geolocation assist results

New runs have `source_kind` `link`. The other values describe runs created from an uploaded file, an OSA archive or a Vidit source. A retry keeps the value of the run it reuses.

Only a verified `place` produces an archive and an event draft. A `geolocate` run can also return an `area` (a search lead), `multiple_locations` (when submitted media combines unrelated scenes or files, with optional `shots` entries to relaunch on one clip or file), or `none`. A `prove` run verifies the submitted target or returns `none`. Reads treat legacy `prove` circles as unverified and keep the notes.

The run stores structured output in `assist_runs.result_summary`: a concise `text` conclusion, up to four `clues`, an optional `blocker`, an optional `next_check`, an optional `analyzed_clip` (`start_s`, `end_s`), an optional `area`, and `candidates`. Each candidate carries coordinates, a `label`, a `status` (`lead`, `inconclusive`, or `ruled_out`), and a concise `reason`; legacy records with `rejection_reason` coerce to `status: "ruled_out"` and `reason`. The run can carry these checked candidates alongside a verified place without adding them to the proof or the draft.

When visual proof fails, a provider can return `none` with an unverified candidate, proposed landmarks and a `proof_retry_until` deadline. Until then, only the author can start a new run that reuses the original archive and provider analysis. This run counts toward the same mode and instance quotas. The candidate and notes stay available after the deadline.

Personal daily `geolocate` and `prove` quotas count runs in the current UTC day (or since `users.assist_quota_reset_at`, whichever is later). Runs that end with `status = "failed"` or `status = "succeeded"` and `outcome = "multiple_locations"` are exempt from the analyst's personal daily quota, up to 5 exempt runs per mode per UTC day (`services/assist_reads.py::ASSIST_DAILY_QUOTA_EXEMPT_CAP`). Active runs (`queued` or `running`) still hold a slot until they finish, and exempt runs still count toward instance-wide daily run caps and monthly spend ceilings.

An admin can reset an analyst's daily `geolocate` and `prove` quotas for the current UTC day via `POST /admin/users/{id}/assist-quota/reset`. Resetting stamps `users.assist_quota_reset_at` so runs created before that timestamp no longer count toward the analyst's personal daily allowance, while preserving all `assist_runs` rows, telemetry, and instance-wide daily or monthly caps.

`assist_runs.dedup_key` stores the SHA-256 hash of canonical submission inputs (mode, sorted media SHA-256 digests, normalized context with any leading bot source prefix stripped, search area, target, and clip ranges), and `assist_runs.media_key` stores the digest of the sorted media files alone. Under a PostgreSQL transaction advisory lock on `dedup_key`, `services/assist.py::create_run_or_reuse` reuses an existing unhidden run of a live account when it is active (within the stale timeout) or verified (`succeeded` with outcome `place`), returning HTTP `200` on `POST /assist/runs` without charging quota or submitting a duplicate job. When a new run starts on the same media or post URL while an active or finished (`succeeded`) public run exists (excluding the parent run on an explicit `retry_from_run_id`), the creation response attaches `related_run` prioritized by `place`, active, `area`, `multiple_locations`, then `none` so the caller can warn the analyst and link the existing run.

### OSA 0.5.0 lossless extensions

`events`, `cases`, `sources`, and `case_sources` include `osa_extensions` JSONB columns (and `events`, `cases`, and `sources` include nullable `osa_id` UUIDs). Passive OSA 0.5.0 fields that Vidit does not query or edit (`location.confidence`, `location.radius_m`, `location.footprint`, `time` statements, `proof.points`, `authors`, `topics`, `license`, `origin`, `publisher`, file `credit`/`license`) and unknown `prefix:key` extensions persist in `osa_extensions` so imported records round-trip losslessly on OSA export without bloating relational tables.

### Media derivatives, two-layer uploads, and SHA-256 tracking

- **Two-layer uploads:** Clients stage files first via `POST /uploads` into `uploads` (`purpose` `source` or `proof`, 24-hour TTL, max 40 unexpired rows per user). Event writes consume staged rows into `media` inside the same database transaction, keeping event writes free of storage I/O. The hourly worker reaps expired uploads.
- **One stored object per file and owner:** When a staged source file has the `sha256` of a file that a live, non-site source of the uploader stores, the new `media` row names that stored object (`services/uploads.py::spend_upload`). The staged row expires at once, and the hourly reaper deletes it with its object.
- **Shared objects and reference counting:** Several events can cite one source row, as the detections of one ingested post do ([ingestion](ingestion.md#one-post-one-source)). Multiple `media` rows (such as a superseded version and its head, or a duplicate and the source it duplicates) and readable `event_versions.snapshot` entries can reference the same `storage_url`. No write deletes storage objects outright; post-commit cleanup (`services/evidence_intake.py::sweep_unreferenced`) deletes an object and its `_hero` and `_thumb` derivatives (generated for source images only) once no `media` row and no readable snapshot references it.
- **Content hashes and privacy:** `media.sha256` hashes the stored post-EXIF-strip bytes so any auditor downloading the public URL can independently verify it. `media.original_sha256` records the pre-strip digest whenever metadata stripping re-encoded the file. Neither `media` nor `audit_log` stores client IP addresses or `User-Agent` headers.

### Notification delivery queue

In-app `notifications` are written synchronously inside the triggering transaction. When the recipient's email preference for that kind is enabled, the same transaction inserts a `notification_deliveries` row (`queued`). The always-on worker drains queued rows with `FOR UPDATE SKIP LOCKED`, enforces global, per-user, and per-actor 24-hour caps so notifications never exhaust the email provider's quota for auth emails, retries refusals up to three attempts, and expires stale `running` or `queued` rows. See [Email](engineering.md#email).

### HTML for `proof` and `description`

The BlockNote editor reads and writes HTML, so `events.proof` and `cases.description` store sanitized canonical HTML without lossy Markdown round-trips. Canonical serialization ensures unchanged edits compare equal and allows SQL readiness queries (`services/events/readiness.py`) to detect `img` tags with `src` directly. `cases.description_text` stores the plain-text projection (`sanitize.html_text`) for length limits and full-text search.

### Relational junctions and typed columns

- **`event_tags` and `event_geolocators` over arrays:** Both relationships are queried in both directions (by event and by tag or analyst) and `event_geolocators` carries per-row state (`invited`, `active`, `departed`) and timestamps. Standard junction tables index both directions cleanly without GIN scans.
- **`capture_device` and `role` as CHECK-constrained columns:** `sources.capture_device` (OSA 0.5.0 device vocabulary) and `event_sources.role` (`direct`, `indirect`, `context`) are closed domains enforced by CHECK constraints and exported directly into OpenAPI enums, whereas `tags` are open user-created labels.
