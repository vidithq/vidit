# Ingestion: a post becomes an event

One detection engine serves all three entry points: the X bot, pasted-tweet import, and X archive backfill. All three resolve through [`tweet_ingest/`](../backend/app/services/tweet_ingest) and write through [`detection.persist_detections`](../backend/app/services/detection.py).

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef store fill:#0b5c5b,stroke:#083f3e,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`entry-specific`"]:::spec
    l2["`shared acquisition`"]:::shared
    l3["`detection engine`"]:::core
    l4[("`storage`")]:::store
    l1 ~~~ l2 ~~~ l3 ~~~ l4
  end

  subgraph paste [Paste: /submit]
    direction LR
    p1["`**import_from_tweet**`"]:::spec --> p2["`**import_pasted_post**
    own post only`"]:::spec
  end
  subgraph bot [Bot: X mention]
    direction LR
    b1["`**enqueue_mentions**
    webhook or 12:00 UTC catch-up`"]:::spec --> b2["`**drain_mentions**
    linked account, reply caps`"]:::spec
  end
  subgraph archive [Archive: X export]
    direction LR
    a1["`**archive_jobs.process**
    browser strip, S3, worker thread`"]:::spec --> a2["`**read_tweets, stitch**
    drop RTs, stitch self-threads`"]:::spec
  end

  hop["`**acquire_thread**
  one hop or bare-tag climb`"]:::shared
  chase["`**chase_thread**
  X, Telegram, TikTok, retries`"]:::shared
  resolve["`**resolve_threads**
  Detection or RequestDraft`"]:::core
  persist["`**persist_detections**
  re-import match, media, write`"]:::core
  rows[("`**events**`")]:::store

  subgraph feedback [Feedback]
    direction LR
    f1["`**compose_reply**
    bot: in-thread reply with link`"]:::spec
    f2["`**TweetImportRead**
    paste: ids, warnings`"]:::spec
    f3["`**archive_import_complete_email**
    archive: counts, warnings`"]:::spec
  end

  p2 --> hop
  b2 --> hop
  a2 --> chase
  hop --> chase --> resolve --> persist --> rows
  persist --> f1
  persist --> f2
  persist --> f3
```

`Detection` carries one geolocation from [`resolve_threads`](../backend/app/services/tweet_ingest/resolve.py) to [`detection.persist_detections`](../backend/app/services/detection.py). `RequestDraft` is the second output, consumed only by [the bot](#the-bot). The public analyst guide lives at [`/import`](../frontend/src/app/import/page.tsx) (`#bot`, `#paste`, `#archive`; `/bot` and `/archive` redirect there).

**Module layout.** [`tweet_ingest/`](../backend/app/services/tweet_ingest) separates pure modules (`records`, `extract`, `stitch`, `resolve`, `urls`) from I/O modules (`syndication`, `chase/`, `acquire`, `archive`, `archive_zip`, `retry`). [`test_ingest_boundaries.py`](../backend/tests/test_ingest_boundaries.py) ensures no pure module imports `syndication` and only `acquire` imports `chase/`.

## The contract

Every derived field is accurate or empty. A field fills only from an explicit signal in the analyst's own text.

- **Input:** Same-author threads with [chasing](#the-chase) already complete, so resolution does no I/O.
- **Output:** One `Detection` per distinct coordinate (deduplicated to 6 decimals), or one refusal code. When requested (only by [the bot](#the-bot)), a coordinate-less thread with footage and a named source also emits a `RequestDraft` beside its refusal, storing canonical URLs for X statuses and `t.me` posts so re-tag dedup matches by string.

### Refusals

| Code | Raised when |
|---|---|
| `post_unreadable` | X syndication returns no readable body (deleted, protected, age-restricted, or withheld). |
| `coords_missing` | Analyst's own text contains no coordinate. |
| `coords_invalid` | Coordinate-shaped string falls outside valid lat/lng bounds. |
| `thread_truncated` | No coordinate found and [acquisition](#what-acquisition-reads) stopped early (replaces `coords_missing`; no request drafted). |
| `request_not_possible` | Bot requested a draft, thread names a source, and no footage is available (`coords_missing` travels underneath). |
| `footage_unusable` | Write path rejects drafted request footage for size or unreadable bytes. |

### Derived fields and recognized signals

| Field | Rule |
|---|---|
| Coordinate | Four extractors in [`extract.py`](../backend/app/services/tweet_ingest/extract.py) run in order with no position requirement or count cap. Multiple coordinates emit one detection each (`several_coordinates`). |
| `source_url` | Every quote or external link is a footage candidate except own-status links, non-status X links, Google Maps links, and [context hosts](#context-hosts). A sole quote outranks links; else a sole candidate wins. Multiple candidates leave `source_url` empty (`source_ambiguous`) and land as mirrors; none raises `source_missing`. |
| Link post date | X status links derive their UTC second from the snowflake ID (`urls.x_status_posted_at`, ignoring pre-snowflake/future IDs). Other links take dates only from [the chase](#the-chase). |
| `from_url` (`origin_url`) | Thread provenance permalink on [`event_detections`](../backend/app/models/event.py), never the source. |
| Source media | Media of the declared source only (`uq_media_source_id`). Without a quote, chased media fills the slot; else the thread's first own video fills it. Photos never auto-promote; leftover annotation videos drop because proof embeds images only. |
| Title | First line beyond coordinates and links, cut at 120 chars on a word boundary without stripping inline tokens. Empty if none qualifies. |
| Proof | Raw text with `t.co` expanded, stripping X media `t.co` wrappers and leading bot `@handle` tags. |
| Stored media | Photos re-encode to `records.PHOTO_CONTENT_TYPE` (`_hero`, `_thumb`); videos store the fetched MP4. `MAX_IMAGE_SIZE` and `MAX_VIDEO_SIZE` apply before re-encoding. Oversized or unsupported media is skipped while the detection still lands. |

**Coordinate formats:** decimal pair (`48.012345, 37.802411`), decimal with hemisphere (`33.1°N 35.5°E`, `N48.0123 E37.8024`), DMS (`48°00'45"N 37°48'08"E`), and Google Maps `@lat,lng` (`google.com/maps/@48.0123,37.8024,15z`).

- **Retweets:** `extract.is_retweet` matches leading `RT @<handle>:`; archive parsing drops retweets before stitching.
- **Attribution:** Ownership resolves via [`detection.linked_owner`](../backend/app/services/detection.py) from an admin-linked `x_handle` (invite code or `PATCH /admin/users/{id}`). No entry creates accounts.
- **Text-only coverage:** Coordinates inside images are out of scope and noted in the import UI.

### What acquisition reads

Live entries share [`acquire.py`](../backend/app/services/tweet_ingest/acquire.py), strictly bounded to same-author posts:

- **One hop:** A post with content (text beyond mentions, media, or a quote) reads itself plus at most the same-author parent it replies to.
- **Bare-tag climb:** A reply containing only mentions and whitespace climbs same-author parents, joining each post into the thread until the first parent matching `scan_coords` on expanded text (including Google Maps links and invalid coordinates).
- **Footage above coordinate:** If the coordinate parent lacks media and a fetch remains, acquisition checks one more same-author parent and joins it only when it carries media and no coordinate of its own.
- **Cap and truncation:** Maximum 3 parent fetches per mention or paste. `AcquiredThread.truncated` is set on a transient parent fetch failure after retries, or when the cap expires with an unread parent and no coordinate. A truncated thread with no coordinate refuses `thread_truncated` and drafts no request. Missing, restricted, or other-author parents stop cleanly without truncating (blocking loops under bot replies).

### The chase

[`chase_thread`](../backend/app/services/tweet_ingest/chase/__init__.py) spends at most one fetch per thread: an unresolved quote by status ID first, else the sole footage candidate URL. Already-embedded quotes and ambiguous threads chase nothing. A chased post by the thread's own author is a cross-reference, not footage.

| Target | Chaser | Fills |
|---|---|---|
| X status | [`syndication.py`](../backend/app/services/tweet_ingest/syndication.py) | Author, post date, media |
| Public `t.me/<channel>/<id>` | [`chase/telegram.py`](../backend/app/services/tweet_ingest/chase/telegram.py) | Post date and media (sensitive posts return date only) |
| TikTok post (`/video/<id>`, `/photo/<id>`) or short link (`vm.tiktok.com`, `vt.tiktok.com`, `tiktok.com/t/`) | [`chase/tiktok.py`](../backend/app/services/tweet_ingest/chase/tiktok.py) (reads redirect without following non-post targets) | Post date plus video or photo images (never audio) |
| Other hosts | None | `source_url` (link-only) |

`POST /uploads/from-link` ([OpenAPI contract](api.md#openapi-contract)) shares this dispatcher. Chases are fail-soft (`chased`, `not_accessible`, `transient_failure`, `no_target`); only `transient_failure` yields `source_fetch_failed`. [`retry.py`](../backend/app/services/tweet_ingest/retry.py) retries throttled/unreachable fetches up to 3 attempts (1 s then 3 s backoff, 6 s total cap, honoring `Retry-After` within budget).

### Mirrors and context links

[`resolve_secondary_sources`](../backend/app/services/tweet_ingest/resolve.py) keeps unused footage candidates first (`direct` / `unknown` mirrors), then `context` sources, deduplicated and capped at 9 (10 total sources with the declared source). Link identity keys X statuses by status ID across `x.com`/`twitter.com`/`/i/web/status/`, and other hosts by host, path, and query minus tracking params (`utm_*`, `si`, `s`, `t`, `ref*`, `feature`, `fbclid`, `gclid`, `igshid`).

### Context hosts

`CONTEXT_HOSTS` ([`urls.py`](../backend/app/services/tweet_ingest/urls.py)) excludes hosts that never serve the filmed act (matching subdomains and optional path prefixes) from footage candidacy and chasing:

| Host | Path | Kind | Title |
|---|---|---|---|
| Every [imagery provider](imagery.md#providers) host | Provider's path | `aircraft` (aircraft archives) or `satellite` | Provider name (for example Google Earth web, Copernicus Browser) |
| `mapcarta.com`, `geoview.info`, `oct7map.com`, `3rbmap.com` | Any | `other` | None |
| `wikipedia.org` | Any | `article` | None |
| `gofundme.com` | Any | `other` | None |

Google Maps extracts coordinates first, so it never becomes a source. News and official sites remain footage candidates.

### Warnings

Warnings never block persistence. `Outcome.warnings` aggregates unique codes over created and updated rows. Footage and date warnings suppress when `source_ambiguous` or `source_missing` is already present.

| Stage | Code | Raised when |
|---|---|---|
| `resolve_threads` | `source_ambiguous` | Multiple footage candidates left `source_url` empty and landed as separate sources. |
| `resolve_threads` | `source_missing` | No quote and no non-context link. |
| `resolve_threads` | `several_coordinates` | One thread produced multiple detections. |
| `persist_detections` | `source_footage_missing` | No `direct` or `indirect` source holds a file ([evidence floor](api.md#evidence-floor)). |
| `persist_detections` | `source_fetch_failed` | Empty source slot after a transient chase failure (mutually exclusive with `source_footage_missing`). |
| `persist_detections` | `source_date_unknown` | Non-X chase returned no post date; provisional date anchors on analyst's post. |
| `persist_detections` | `duplicate_media` | Stored media matches another event's `Media.sha256` outside this pass. |

Bot-opened requests emit only `source_date_unknown` and `duplicate_media`. Copy lives in `resolve.WARNING_MESSAGES` and `resolve.REFUSAL_MESSAGES` (`test_engine_copy` enforces completeness); branch on codes, not text.

## Grammar table

Pinned across all three entries with chasing enabled (fixtures in [`backend/tests/ingest_contract/`](../backend/tests/ingest_contract/)).

| Input shape | Outcome |
|---|---|
| No coordinate (`no_coord`) | `0` (`coords_missing`) |
| No coord, own video, sole Telegram link (`mirror_telegram_no_coord`) | `0` (`coords_missing`); bot opens 1 request (chased `t.me` source); paste/archive refuse |
| No coord, no media, sole 3rd-party X status (`mirror_x_status_no_coord`) | `0` (`coords_missing`); bot opens 1 request (chased status + video); paste/archive refuse |
| No coord, own video, sole non-chased link (`mirror_other_host_no_coord`) | `0` (`coords_missing`); bot opens 1 request (raw link, no date, own video); paste/archive refuse |
| Coord in prose, no link/quote (`referenceless_annotation`) | 1 detection, source empty |
| Coord behind `@mention` (`mention_prefix`) | 1 detection, source empty |
| Coord alone or beside Google Maps link | 1 detection, source empty, title empty |
| Two coords in prose (`multi_coord`) | 2 detections |
| Four or more coords | 1 detection per coord |
| Hemisphere or DMS coord | 1 detection |
| Google Maps `@lat,lng` link as sole coord | 1 detection |
| Out-of-bounds coord only | `0` (`coords_invalid`) |
| Coord only in quoted post (`quote_coord_in_quoted`) | `0` (`coords_missing`); no bot request |
| `T:` / `C:` / `S:` marker lines (`marker_lines`) | 1 detection, markers kept as text |
| `Source:` line naming 1 of 2 links | 1 detection, source empty, 2 mirrors |
| 3rd-party X status + Google Earth + Wikipedia (`context_links`) | 1 detection, X status source (ID-dated), 2 context sources (`satellite` Google Earth web, `article`) |
| Sole Copernicus Browser link (`context_link_only`) | 1 detection, source empty (`source_missing`), 1 `satellite` context source |
| Two links, no `Source:` line | 1 detection, source empty, 2 mirrors |
| Sole non-chased link (Instagram, article) | 1 detection, source is link |
| Sole X profile link (`x_profile_link`) | 1 detection, source empty |
| Sole Google Maps link | 1 detection, source empty |
| Sole own-status link | 1 detection, source empty |
| Quote + 1 other link | 1 detection, quote as source, 1 mirror |
| Two quotes in one thread (`two_quotes`) | 1 detection, source empty, 2 mirrors, no source media |
| Sole X status link (`x_status_link`) | 1 detection, chased status with date + video |
| Sole Telegram link (`telegram_link`) | 1 detection, chased link with date + media |
| Sole YouTube link (`youtube_link`) | 1 detection, source is link |
| Own-status + profile + 1 3rd-party status (`self_reference_link`) | 1 detection, 3rd-party status as source |
| Coord in post, quoted photo (`quote_coord_in_op`) | 1 detection, quote as source, quoted photo as source media |
| Coord in post, quoted video (`quoted_video`) | 1 detection, quote as source, quoted video as source media |
| Own video, coord, no link/quote (`self_video_no_signal`) | 1 detection, source empty, own video as source media |
| Coord in post, source link in self-reply (`self_reply_geo_then_source`) | 1 detection, reply link as source |
| Bare `@ViditBot` reply under self-thread, coord 2+ posts up | 1 detection via [climb](#what-acquisition-reads); `n/a` for archive |
| Bare `@ViditBot` reply, coord above climb cap or unreadable parent | `0` (`thread_truncated`); `n/a` for archive |
| Self-thread: head video, reply coord (`self_thread`) | 1 detection, source empty, head video as source media (archive; live uses one-hop) |
| Parent by another author holds coord | `0` (`coords_missing`); `n/a` for archive |
| Retweet (`RT @<handle>:`) | `0`, dropped (archive pre-stitch; live yields `coords_missing`) |

## `detected`: a partial detection by definition

Machine-produced events start as `status = 'detected'` (displayed as **Draft** in the UI) and may lack a source, source file, source URL, or title. Their [`events`](../backend/app/models/event.py) row records immutable `origin` (`x_bot` for bot and paste runs, `x_archive` for archive imports), and their `event_detections` row stores immutable `via` (`bot`, `paste`, `archive`) and `from_url` (exposed as `origin_url`).

A `detected` row is **public immediately** on every read surface, badged as machine output and attributed to the owner. Review gates vouching, not visibility:

- **Promote:** Owner completes missing fields and publishes to `geolocated` under the full [evidence floor](api.md#evidence-floor) (source kinds, URLs, and at least one `direct` or `indirect` file).
- **Reject:** Owner closes the row (`status = 'closed'`, `before_closed_status = 'detected'`), hiding it from the map while preserving an audit row.

### What a detection writes

[`detection.persist_detections`](../backend/app/services/detection.py) creates [event sources](api.md#sources) without capture timestamps or positions:

| `Detection` field | Written as |
|---|---|
| `source_url`, post date, source media | One `direct` / `unknown` source with file and link (file without URL awaits review; neither writes no source). |
| Each mirror in `secondary_sources` | One `direct` / `unknown` source with link (dated if X status), no file. |
| Each context link in `secondary_sources` | One `context` source with [host](#context-hosts) kind, title, link, no file. |
| Proof images | Inline `media` rows in proof HTML, never sources. |

### One post, one source

The detections of one post cite the same `sources` row and the same stored object.

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef store fill:#0b5c5b,stroke:#083f3e,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`one per event`"]:::spec
    l2["`shared by siblings`"]:::shared
    l3["`write step`"]:::core
    l4[("`storage`")]:::store
    l1 ~~~ l2 ~~~ l3 ~~~ l4
  end

  d1["`**Detection**
  coordinate 1`"]:::spec
  d2["`**Detection**
  coordinate 2`"]:::spec
  sib["`**_siblings**
  owner's live events sharing a post id`"]:::core
  cite["`**_cite_sources**
  match device, title, links, file digest`"]:::core
  e1["`**events** row 1`"]:::spec
  e2["`**events** row 2`"]:::spec
  src["`**sources** row
  footage, links`"]:::shared
  obj[("`**detected/uuid**
  one object`")]:::store

  d1 --> sib
  d2 --> sib
  sib --> cite
  cite --> e1
  cite --> e2
  e1 -- event_sources --> src
  e2 -- event_sources --> src
  src -- media --> obj
```

- **Siblings:** [`detection._siblings`](../backend/app/services/detection.py) reads the sources and proof images of the owner's live events whose `event_detections` share a post id with the detection (the provenance leg of [re-import](#re-import)). It leaves out withheld sources. It reads them from the database on every write, so a sibling written earlier in the same pass counts and a rolled-back one does not.
- **Match key:** [`detection._cite_sources`](../backend/app/services/detection.py) cites a sibling's source when its capture device, title, links and file `sha256` (or the absence of a file) equal what the detection declares. The links alone do not identify a source, because one post can carry several files. Only an unmatched source is created, and only its footage is uploaded.
- **Proof images:** A proof image whose `sha256` matches a sibling's proof image gets its own `media` row on the same `storage_url`.
- **Storage key:** Detected media is stored under `detected/<uuid>`, a key that names no event.
- **Scope:** Another post with the same footage gets its own source. The `duplicate_media` warning reports it.
- **Current version:** A detection cites only the current version of a source, never a [superseded version](data-model.md#source-versioning) a published sibling still cites.

### Re-import

`persist_detections` matches existing rows owned by the analyst at the same 6-decimal coordinate via two legs:

1. **Provenance leg:** Incoming post IDs intersect stored `event_detections.thread_post_ids` (or anchor `from_post_id`), avoiding URL-spelling drift and archive-vs-live anchor differences.
2. **Source URL leg:** Any live source link or non-redacted version snapshot link matches `detection.source_url`, collapsing delete-and-repost duplicates.

[`detection._row_disposition`](../backend/app/services/detection.py) decides the write action:

| Matched row state | Action |
|---|---|
| Soft-deleted (`deleted_at`) | Skip (takedowns stay removed). |
| Withheld (`hidden_at`) | Skip (moderation freezes the row). |
| Past version 0 (`version_no > 0`) | Skip (published at v0 -> v1; never overwrite analyst edits). |
| `detected` at version 0 | Update in place (keeps ID, owner, stamps, provenance/`via`; refreshes title, coords, date, sources, `post_at`, proof, media). |
| `closed` (any prior status) | Skip (rejected detections and withdrawn requests stay closed). |
| No match | Insert new `detected` row. |

Protected rows and no-op updates count as `skipped`. A failed media fetch preserves existing stored media while updating other fields. Media compares by `Media.sha256`, so an identical re-run uploads nothing.

An update never edits a source in place. When the declared sources or the footage of the post change, the row drops its links and cites sources through [the sibling match](#one-post-one-source):

- **New footage:** The first sibling re-imported uploads the new file onto a new source. Each later sibling in the pass cites that source.
- **Moved links, same footage:** The row cites a new source that names the stored object again.
- **Old source:** It keeps its row, links and file while any other event or case cites it. A sibling the pass does not re-import keeps the old footage.
- **Old object:** [`sweep_unreferenced`](data-model.md#media-derivatives-two-layer-uploads-and-sha-256-tracking) deletes it after the commit once no `media` row and no readable version names it.

Deleting or hard-deleting one sibling keeps the shared source and its object while another event cites them.

## The bot

The bot layers mention delivery, request drafting, and capped replies onto the shared engine. Manage webhook registration and CRC checks with [`backend/scripts/manage_x_webhook.py`](../backend/scripts/manage_x_webhook.py) (see [`engineering.md`](engineering.md#x-webhook-operations)).

- **Two deliveries, one table:** `POST /webhooks/x` (HMAC-verified in [`routers/webhooks.py`](../backend/app/routers/webhooks.py)) and the worker's daily 12:00 UTC paid catch-up ([`bot_catch_up_cursor`](../backend/app/models/bot_mention.py), when `X_BOT_BEARER_TOKEN` and `X_BOT_USER_ID` are set) both insert into [`bot_mentions`](../backend/app/models/bot_mention.py) via `enqueue_mentions` (`ON CONFLICT (mention_post_id) DO NOTHING`). Pre-queue filtering drops the bot's own posts and replies to the bot whose only `@ViditBot` sits in X's prefix. With `X_WEBHOOK_ENABLED=true`, fresh catch-up inserts log a `webhook gap` warning to stderr.
- **Queue draining and ledger:** `bot.drain_mentions` claims rows via [`row_locks.claim_retryable_job`](../backend/app/services/row_locks.py) (`FOR UPDATE SKIP LOCKED`, 1 h stale window, 3 attempts). Finished rows clear `payload` and remain as the dedup and reply-cap ledger (`done` with outcome `created`, `updated`, `requested`, `skipped`, `inherited`, `no_account`, `no_detection`, or `failed`). Unlinked handles ledger `no_account` silently.
- **Inherited-tag suppression:** Any `@ViditBot` past a reply's leading mention run (including `.@ViditBot`) is explicit. If `@ViditBot` sits only inside the leading run, the bot checks the parent via syndication: if the parent mentions the bot or is unreadable, the mention ledgers `inherited` silently; otherwise it runs as a typed tag (preserving bare `@ViditBot` replies under coordinate threads).
- **Coordinate-less mirror requests:** Without coordinates, the bot opens a `requested` event via [`detection.open_request`](../backend/app/services/detection.py) (`events.submit_request`) when six conditions hold: usable post ID, no transient chase error, a resolved source, no coordinate in any quoted post, usable footage (source media first, then own video), and non-empty title. Missing footage refuses `request_not_possible`; unreadable footage refuses `footage_unusable`; truncated threads refuse `thread_truncated`. Re-tagging an open request (ignoring soft-deleted rows) stays silent; tagging later with coordinates lands a `detected` row beside it.
- **Replies:** Success replies end with the event or request URL (every bot reply answers a tagging post, which X bills as a summoned reply at one rate with or without a URL). Each URL counts as 23 weighted characters toward X's 280-character cap, and overflow drops warning lines before the link. Replies stay unique per event or mention (avoiding 403 duplicate rejections) and capped by `BOT_MAX_REPLIES_PER_HOUR` (default 40) and `BOT_MAX_REPLIES_PER_AUTHOR_PER_HOUR` (default 10) seeded from the ledger. Exceeding a cap skips only the reply.

| Outcome | Bot reply | Condition |
|---|---|---|
| Detections created | `✅` with count, `⚠` warnings, event link | Within reply caps |
| Open detection updated | `✅` reading *updated*, warnings, link | Within reply caps (`updated`) |
| Request opened | `✅` naming request, warnings, request link | Linked author, no matching live row |
| Refusal or write failure | `❌` with one `⚠` line (refusal code or admin contact) | Linked author and not a reply to the bot |
| `inherited`, `skipped`, `no_account` | None | Silent |

## The pasted-tweet import

`POST /events/import-from-tweet` accepts one X post URL, runs [acquisition](#what-acquisition-reads), [chasing](#the-chase), and the engine, and returns `TweetImportRead` (created, updated, and skipped IDs plus warnings).

- **Own posts only:** Author must match the caller's linked `x_handle` before parent hops or chases run (`not_your_post` on mismatch; `post_unreadable` if X serves no body).
- **Client handling:** Clean runs open the first created detection; runs with warnings display them inline; skip-only runs link to the existing row ([`design.md`](design.md#forms)).

## Archive formats

An X "Download your data" `.zip` export provides full reply edges and local media.

- **Allowlisted payload:** Only `tweets.js` (under any prefix such as `data/`) and sibling `tweets_media/` files are read; personal files (DMs, account data) are stripped client-side ([`frontend/src/lib/archive.ts`](../frontend/src/lib/archive.ts)) and ignored server-side ([`archive_zip.py`](../backend/app/services/tweet_ingest/archive_zip.py)).
- **JS/JSON parsing:** [`archive.py`](../backend/app/services/tweet_ingest/archive.py) strips `window.YTD.<part> = ` before JSON decoding (plain JSON arrays also work), drops retweets, and maps media to `tweets_media/<tweet_id>-<basename>` picking the highest-bitrate MP4 for videos.
- **Self-threads and quotes:** `stitch` rebuilds same-author threads ordered by `created_at` then ascending snowflake ID. Quotes of own posts join in-archive; third-party quotes and links run through [the chase](#the-chase) when enabled.

## Archive import worker

1. **Direct S3 staging:** Browser strips the zip to the allowlist, requests a 15-minute presigned POST via `POST /events/import-archive/presign` (`archive-imports/<user_id>/<uuid>.zip`), and uploads directly to storage (`S3_STAGING_BUCKET` when set, otherwise `S3_BUCKET`).
2. **Enqueue and polling:** `POST /events/import-archive` verifies ownership, presence, and size via `HEAD`, then inserts a `queued` `archive_import_jobs` row (one per key). The UI polls `GET /events/import-archive/{job_id}`; progress commits every 10 detections (`PROGRESS_EVERY`).
3. **Dedicated thread:** [`services/worker.py`](../backend/app/services/worker.py) runs archive imports on a dedicated daemon thread (`archive-import-worker`) with its own `SessionLocal()` session so multi-minute backfills never stall the fast-queue loop (`notification_deliveries`, `bot_mentions`, daily catch-up, hourly reapers). `IMPORT_WORKER_ONCE=1` runs one synchronous pass over all queues.
4. **Claiming and heartbeat:** [`archive_jobs.claim_next`](../backend/app/services/archive_jobs.py) calls [`row_locks.claim_retryable_job`](../backend/app/services/row_locks.py) (`FOR UPDATE SKIP LOCKED`, 30 min stale window, 3 attempts). A heartbeat thread re-stamps `started_at` every 5 minutes on a short-lived session; dead-worker reclaims stay idempotent via [re-import](#re-import) matching.
5. **Owner gate and extraction:** Before download, `archive_jobs.process` verifies `owner.is_live`, a linked `x_handle`, and staged object size. It streams the zip to a temp dir and runs `archive_zip.extract_allowlisted` (basename zip-slip guard and actual-byte anti-zip-bomb caps).
6. **Completion:** Terminal states (`done` with counts, `failed` with terse error class, using a fresh session on DB errors) delete the staged zip best-effort (backed by 7-day lifecycle expiry; see [`engineering.md`](engineering.md#deployment)) and send `archive_import_complete_email` or `archive_import_failed_email`.

**Archive intake guards** ([`archive_zip.py`](../backend/app/services/tweet_ingest/archive_zip.py)):

| Guard | Limit | Enforcement |
|---|---|---|
| Staged zip | 4 GB (under S3's 5 GB single-part POST ceiling) | Browser strip, presigned POST policy, enqueue HEAD, claim HEAD |
| Total uncompressed | 8 GB | Streaming extract byte counter |
| Single uncompressed member | 200 MB | Fatal on `tweets.js`; oversized `tweets_media/` files skip without aborting |
| Entry count | 100,000 files | Pre-extract guard |
| Per-media caps | `MAX_IMAGE_SIZE`, `MAX_VIDEO_SIZE` | Persistence ([the contract](#the-contract)) |

## OSA 0.5.0 import

`POST /osa/import` ([`services/osa/importing.py`](../backend/app/services/osa/importing.py)) ingests validated OSA 0.5.0 JSON documents and `.osa.zip` packages for the signed-in analyst. Caller-owned live non-site sources (including standalone sources) match by `osa_id`, by `id`, or by the `id` of one of their superseded versions for reuse without duplicating ([source versions in imports](api.md#osa-exchange)); sources not cited by any event or case in the document become standalone sources (`is_standalone = true`). Events meeting the publish floor land as `geolocated` (`created_event_ids`); incomplete events land as `detected` (`draft_event_ids`); imported cases return in `created_case_ids`, and imported standalone sources return in `created_source_ids`.

On `/submit?mode=osa`, [`lib/osaParser.ts`](../frontend/src/lib/osaParser.ts) unpacks `.osa.json` and `.osa.zip` files client-side with `fflate` and routes by package shape:

- **Single event (1 event, 0 cases):** [`lib/osaHandoff.ts`](../frontend/src/lib/osaHandoff.ts) stages bundled source files (`POST /uploads`) and proof images (`POST /uploads`, `purpose=proof`), converts proof Markdown to editor HTML, stores a time-limited handoff, and redirects to `/submit?mode=single` for review before publishing.
- **Case or multi-event (at least 1 case or 2 events):** [`OsaImportCard`](../frontend/src/components/osa/OsaImportCard.tsx) previews cases (title, metadata, and Description card), events (classified client-side as `Geolocated` or `Draft` against the publish floor), and unattached sources (excluding sources attached to an event), offers a conditional default conflict selector that recalculates readiness live, and posts the file to `POST /osa/import` before redirecting to the case, drafts queue (`/profile/{username}/drafts`), or created event.
- **Sources only (0 events, 0 cases):** previews standalone sources and offers **Submit an event** (stages media into `/submit?mode=single`) or **Import as sources** (posts to `POST /osa/import` and opens the created source or the analyst profile).

## See also

- [`api.md`](api.md#openapi-contract) for `import-from-tweet`, `import-archive`, and `uploads/from-link`.
- [`data-model.md`](data-model.md#models-and-database-invariants) and [`models/event.py`](../backend/app/models/event.py) for `events`, `event_detections`, `bot_mentions`, and `archive_import_jobs`.
- [`engineering.md`](engineering.md#scheduler-services) for the `worker` role and [`engineering.md`](engineering.md#x-webhook-operations) for webhook operations.
- [`archival.md`](archival.md) for archived snapshots on source links.
