# Ingestion: a post becomes an event

One detection engine serves all ingestion entry points: the X bot, the Bluesky bot, pasted-post import (X and Bluesky), and X archive backfill. All of them resolve through [`tweet_ingest/`](../backend/app/services/tweet_ingest) and write through [`detection.persist_detections`](../backend/app/services/detection.py).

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
  X, Telegram, TikTok, Facebook, retries`"]:::shared
  resolve["`**resolve_threads**
  Detection or refusal`"]:::core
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

`Detection` carries one geolocation from [`resolve_threads`](../backend/app/services/tweet_ingest/resolve.py) to [`detection.persist_detections`](../backend/app/services/detection.py). The public analyst guide lives at [`/import`](../frontend/src/app/import/page.tsx) (`#bot`, `#paste`, `#archive`; `/archive` redirects there). The bot has its own guide at [`/bot`](../frontend/src/app/bot/page.tsx).

**Module layout.** [`tweet_ingest/`](../backend/app/services/tweet_ingest) separates pure modules (`records`, `extract`, `stitch`, `resolve`, `urls`) from I/O modules (`x_post`, `bluesky`, `chase/`, `acquire`, `archive`, `archive_zip`, `http`, `retry`). AT Protocol HTTP calls live in [`services/bluesky_api.py`](../backend/app/services/bluesky_api.py) next to [`services/x_api.py`](../backend/app/services/x_api.py). [`test_ingest_boundaries.py`](../backend/tests/test_ingest_boundaries.py) ensures no pure module imports `x_post` or `bluesky` and only `acquire` imports `chase/`.

## The contract

Every derived field is accurate or empty. A field fills only from an explicit signal in the analyst's own text.

- **Input:** Same-author threads with [chasing](#the-chase) already complete, so resolution does no I/O.
- **Output:** One `Detection` per distinct coordinate (deduplicated to 6 decimals), or one refusal code.

### Refusals

| Code | Raised when |
|---|---|
| `post_unreadable` | X serves the post to nobody (deleted, protected, suspended, or withheld). |
| `coords_missing` | Analyst's own text contains no coordinate. |
| `coords_invalid` | Coordinate-shaped string falls outside valid lat/lng bounds. |
| `thread_truncated` | No coordinate found and [acquisition](#what-acquisition-reads) stopped early (replaces `coords_missing`). |

### Derived fields and recognized signals

| Field | Rule |
|---|---|
| Coordinate | Four extractors in [`extract.py`](../backend/app/services/tweet_ingest/extract.py) run in order with no position requirement or count cap. Multiple coordinates emit one draft each (`several_coordinates`). |
| `source_url` | Every quote or external link is a footage candidate except own-status links, non-status X links, Google Maps links, and [context hosts](#context-hosts). A sole quote outranks links; else a sole candidate wins. The post that a chased X post names as its own source takes its place ([second hop](#the-chase)), and the X post lands as a mirror. Multiple candidates leave `source_url` empty (`source_ambiguous`) and land as mirrors; none raises `source_missing`. |
| Link post date | X status links derive their UTC second from the snowflake ID (`urls.x_status_posted_at`, ignoring pre-snowflake/future IDs). Other links take dates from [the chase](#the-chase), on both the declared source and chased secondary sources. |
| `from_url` (`origin_url`) | Thread provenance permalink on [`event_detections`](../backend/app/models/event.py), never the source. |
| Source media | Media of each declared or chased `direct` source (`uq_media_source_id`). Without a quote, chased media fills the declared source slot; else the thread's first own video fills it. When the second hop resolves a post that serves media, that media fills the slot; otherwise the X post's media does. Chased secondary `direct` sources carry their own footage; two `direct` sources in the same detection whose files share a SHA-256 collapse into one source holding both links. Photos never auto-promote; leftover annotation videos drop because proof embeds images only. |
| Title | First line beyond coordinates and links, cut at 120 chars on a word boundary without stripping inline tokens. Empty if none qualifies. |
| Proof | Raw text with `t.co` expanded, stripping X media `t.co` wrappers and leading bot `@handle` tags. |
| Stored media | Photos re-encode to `records.PHOTO_CONTENT_TYPE` (`_hero`, `_thumb`); videos store the fetched MP4. `MAX_IMAGE_SIZE` and `MAX_VIDEO_SIZE` apply before re-encoding. Oversized or unsupported media is skipped while the detection still lands. |

**Coordinate formats:** decimal pair (`48.012345, 37.802411`), decimal with hemisphere (`33.1°N 35.5°E`, `N48.0123 E37.8024`), DMS (`48°00'45"N 37°48'08"E`), and Google Maps `@lat,lng` (`google.com/maps/@48.0123,37.8024,15z`).

- **Retweets:** `extract.is_retweet` matches leading `RT @<handle>:`; archive parsing drops retweets before stitching.
- **Attribution:** Ownership resolves via [`detection.linked_owner`](../backend/app/services/detection.py) from an admin-linked `x_handle` (invite code or `PATCH /admin/users/{id}`) for X, and via [`detection.linked_bluesky_owner`](../backend/app/services/detection.py) from an admin-linked `bluesky_did` (with `bluesky_handle` fallback) for Bluesky. No entry creates accounts.
- **Text-only coverage:** Coordinates inside images are out of scope and noted in the import UI.

### What acquisition reads

Live entries share [`acquire.py`](../backend/app/services/tweet_ingest/acquire.py), strictly bounded to same-author posts:

- **X reads:** [`x_post.py`](../backend/app/services/tweet_ingest/x_post.py) reads each X post through the X API post lookup with the app's bearer token (`X_BOT_BEARER_TOKEN`). X bills each post, media object, and author that a read returns. A read is cached for one hour. A reply names its parent only when the same author wrote it, so acquisition never reads another author's parent.
- **One hop:** A post with content (text beyond mentions, media, or a quote) reads itself plus at most the same-author parent it replies to.
- **Bare-tag climb:** A reply containing only mentions and whitespace climbs same-author parents, joining each post into the thread until the first parent matching `scan_coords` on expanded text (including Google Maps links and invalid coordinates).
- **Footage above coordinate:** If the coordinate parent lacks media and a fetch remains, acquisition checks one more same-author parent and joins it only when it carries media and no coordinate of its own.
- **Cap and truncation:** Maximum 3 parent fetches per mention or paste. `AcquiredThread.truncated` is set on a transient parent fetch failure after retries, or when the cap expires with an unread parent and no coordinate. A truncated thread with no coordinate refuses `thread_truncated`. Missing, restricted, or other-author parents stop cleanly without truncating (blocking loops under bot replies).

### The chase

[`chase_thread`](../backend/app/services/tweet_ingest/chase/__init__.py) first resolves the thread's primary target: the single quoted post by status ID, else the sole footage candidate URL. A quote joined in the archive and two distinct quotes skip the primary chase. A chased post by the thread's own author is a cross-reference, not footage.

[`chase_thread`](../backend/app/services/tweet_ingest/chase/__init__.py) then chases remaining importable candidates onto `TweetRecord.linked` (up to `MAX_SOURCES_PER_EVENT - 1`), so secondary and multi-source links carry their post dates and footage too. Off-X links (Bluesky, Telegram, TikTok, Facebook) are always chased; X status links stay capped at one billed read per thread, so an extra X status link is chased only when the thread has no quotes, no prior X read, and only one unchased X link.

**Second hop:** A post that re-uploads footage often links the post it took the footage from. When the primary chased post is an X status whose links hold exactly one footage candidate off X, `chase._with_upstream` chases that link too and files the result on `SourcePost.upstream`. The upstream post becomes `source_url`, and the X post stays as a `direct` mirror. The second hop never reads X, so a thread costs at most one billed X read for its chase. A link that no chaser resolves, an X status link, or several candidates leave the chased X post as the source.

| Target | Chaser | Fills |
|---|---|---|
| X status | [`x_post.py`](../backend/app/services/tweet_ingest/x_post.py) | Author, post date, media |
| Bluesky post (`bsky.app/profile/<actor>/post/<rkey>`) | [`chase/bluesky.py`](../backend/app/services/tweet_ingest/chase/bluesky.py) | Author, post date, images (`cdn.bsky.app`) and allowlisted PDS video blobs |
| Public `t.me/<channel>/<id>` | [`chase/telegram.py`](../backend/app/services/tweet_ingest/chase/telegram.py) | Post date, text and media (see [Withheld Telegram media](#withheld-telegram-media)) |
| TikTok post (`/video/<id>`, `/photo/<id>`) or short link (`vm.tiktok.com`, `vt.tiktok.com`, `tiktok.com/t/`) | [`chase/tiktok.py`](../backend/app/services/tweet_ingest/chase/tiktok.py) (reads redirect without following non-post targets) | Post date, text and video or photo images (never audio) |
| Public Facebook post, video, reel, photo or share/short link (`facebook.com/...`, `fb.watch/...`) | [`chase/facebook.py`](../backend/app/services/tweet_ingest/chase/facebook.py) (reads SSR Relay payloads, up to 3 allowlisted redirect hops) | Post date, text and progressive MP4 video or photos (`fbcdn.net`) |
| Other hosts | None | `source_url` (link-only) |

`POST /uploads/from-link` ([OpenAPI contract](api.md#openapi-contract)) shares this dispatcher. Chases are fail-soft (`chased`, `not_accessible`, `transient_failure`, `no_target`); only `transient_failure` yields `source_fetch_failed`. [`retry.py`](../backend/app/services/tweet_ingest/retry.py) retries throttled/unreachable fetches up to 3 attempts (1 s then 3 s backoff, 6 s total cap, honoring `Retry-After` within budget).

**Named posts:** With `named_posts`, `POST /uploads/from-link` appends to `post_text` the text of the posts that the pasted post names. `chase.named_post_texts` reads the post it quotes, then its first two links that a chaser reads. It reads one hop only, cuts each text at 1,000 characters (`POST_TEXT_MAX`), and skips a post that cannot be read or holds no text. Each named X post costs one billed read. The assist form sends `named_posts` to fill its context field, and the [assist commands](#assist-commands) call the same function.

### Withheld Telegram media

The public embed of a Telegram post serves no file when the video is large, when the post is sensitive, or when the post uses a format that the embed does not draw. An instance can read these files with a Telegram user account through [`telegram_api.py`](../backend/app/services/tweet_ingest/telegram_api.py).

- **When it runs:** The chaser reads the embed first. It calls the API only when the embed carries the withheld-media notice.
- **What it returns:** Every photo and MP4 video of the post and its album, videos first. `MAX_VIDEO_SIZE` applies before the transfer.
- **What it can read:** Public channels and groups, resolved from the username in the link. The account does not join them. The account's own chats are never read.
- **Failures:** A throttled API reads as `transient_failure`. On any other failure, the answer of the embed stands.
- **Configuration:** Set `TELEGRAM_API_ID`, `TELEGRAM_API_HASH` and `TELEGRAM_SESSION` on the `api` and `worker` roles. Leave all three empty to read the embed only. [Self-hosting](self-hosting.md#telegram-account) describes how to create the session.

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
| `persist_detections` | `duplicate_source` | An evidence source's canonical URL matches another live public source with different media bytes (or without media on either side). |

Copy lives in `resolve.WARNING_MESSAGES` and `resolve.REFUSAL_MESSAGES` (`test_engine_copy` enforces completeness); branch on codes, not text.

## Grammar table

Pinned across all three entries with chasing enabled (fixtures in [`backend/tests/ingest_contract/`](../backend/tests/ingest_contract/)).

| Input shape | Outcome |
|---|---|
| No coordinate (`no_coord`) | `0` (`coords_missing`) |
| No coord, own video, sole Telegram link (`mirror_telegram_no_coord`) | `0` (`coords_missing`) |
| No coord, no media, sole 3rd-party X status (`mirror_x_status_no_coord`) | `0` (`coords_missing`) |
| No coord, own video, sole non-chased link (`mirror_other_host_no_coord`) | `0` (`coords_missing`) |
| Coord in prose, no link/quote (`referenceless_annotation`) | 1 detection, source empty |
| Coord behind `@mention` (`mention_prefix`) | 1 detection, source empty |
| Coord alone or beside Google Maps link | 1 detection, source empty, title empty |
| Two coords in prose (`multi_coord`) | 2 detections |
| Four or more coords | 1 detection per coord |
| Hemisphere or DMS coord | 1 detection |
| Google Maps `@lat,lng` link as sole coord | 1 detection |
| Out-of-bounds coord only | `0` (`coords_invalid`) |
| Coord only in quoted post (`quote_coord_in_quoted`) | `0` (`coords_missing`) |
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
| Quoted or linked X post that links one Telegram, TikTok, Facebook or Bluesky post | 1 detection, linked post as source with its date and media, X post as mirror |
| Sole Telegram link (`telegram_link`) | 1 detection, chased link with date + media |
| Sole YouTube link (`youtube_link`) | 1 detection, source is link |
| Own-status + profile + 1 3rd-party status (`self_reference_link`) | 1 detection, 3rd-party status as source |
| Coord in post, quoted photo (`quote_coord_in_op`) | 1 detection, quote as source, quoted photo as source media |
| Coord in post, quoted video (`quoted_video`) | 1 detection, quote as source, quoted video as source media |
| Own video, coord, no link/quote (`self_video_no_signal`) | 1 detection, source empty, own video as source media |
| Coord in post, source link in self-reply (`self_reply_geo_then_source`) | 1 detection, reply link as source |
| Bare `@ViditBot` reply under self-thread, coord 2+ posts up | 1 detection via [climb](#what-acquisition-reads); `n/a` for archive |
| Bare `@ViditBot` reply, coord above climb cap or unreadable parent | `0` (`thread_truncated`); `n/a` for archive |
| Bare `@ViditBot` reply under another author's post | `0` (`coords_missing`), or a `geolocate` [assist command](#assist-commands) for the bot when assist is configured; `n/a` for archive |
| Self-thread: head video, reply coord (`self_thread`) | 1 detection, source empty, head video as source media (archive; live uses one-hop) |
| Parent by another author holds coord | `0` (`coords_missing`); `n/a` for archive |
| Retweet (`RT @<handle>:`) | `0`, dropped (archive pre-stitch; live yields `coords_missing`) |

## `draft`: a partial detection by definition

Machine-produced events start as `status = 'draft'` (displayed as **Draft** in the UI) and may lack a source, source file, source URL, or title. Their [`events`](../backend/app/models/event.py) row records immutable `origin` (`x_bot` for X bot and paste runs, `bluesky_bot` for Bluesky bot and paste runs, `x_archive` for archive imports), and their `event_detections` row stores immutable `from_url` (exposed as `origin_url`), `from_post_id`, `thread_post_ids`, `thread_post_uris`, and `post_at`.

A `draft` row is **public immediately** on every read surface, badged as machine output and attributed to the owner. Review gates vouching, not visibility:

- **Promote:** Owner completes missing fields and publishes to `geolocated` under the full [evidence floor](api.md#evidence-floor) (source kinds, URLs, and at least one `direct` or `indirect` file).
- **Reject:** Owner closes the row (`status = 'closed'`, `version_no = 0`), hiding it from the map while preserving an audit row.

### What a detection writes

[`detection.persist_detections`](../backend/app/services/detection.py) creates [event sources](api.md#sources) without capture timestamps or positions:

| `Detection` field | Written as |
|---|---|
| `source_url`, post date, source media | One `direct` / `unknown` source with file and link (file without URL awaits review; neither writes no source). |
| Each mirror in `secondary_sources` | One `direct` / `unknown` source with link, post date (from snowflake ID or chase), and chased file when present. Two `direct` sources in one detection with identical file SHA-256 merge into one source holding both links. |
| Each context link in `secondary_sources` | One `context` source with [host](#context-hosts) kind, title, link, no file. |
| Proof images | Inline `media` rows in proof HTML, never sources. |

### Same-owner source deduplication

X ingestion ([`detection._cite_sources`](../backend/app/services/detection.py)) and OSA import ([`osa/importing.py`](../backend/app/services/osa/importing.py)) share [`source_match.match_owner_source`](../backend/app/services/source_match.py) to reuse live, unhidden, non-site source heads owned by the same analyst across posts and imports.

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef store fill:#0b5c5b,stroke:#083f3e,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`ingested candidate`"]:::spec
    l2["`shared source`"]:::shared
    l3["`shared matcher`"]:::core
    l4[("`storage`")]:::store
    l1 ~~~ l2 ~~~ l3 ~~~ l4
  end

  x["`**detection._cite_sources**
  X bot, paste, archive`"]:::spec
  osa["`**osa/importing.py**
  fallback after osa_id / id`"]:::spec
  match["`**match_owner_source**
  media sha256 or canonical URL`"]:::core
  head["`**sources** head
  v1+ over v0, then oldest`"]:::shared
  fresh["`new **v0** source
  uploaded once`"]:::spec
  obj[("`**detected/uuid**
  one object`")]:::store

  x --> match
  osa --> match
  match -->|same owner hit| head
  match -->|no owner hit| fresh
  fresh -->|media| obj
```

- **Candidate scope:** `match_owner_source` considers live, unhidden, non-site heads owned by the same analyst (`head_id IS NULL`, `site_id IS NULL`, `deleted_at IS NULL`, `hidden_at IS NULL`). Superseded versions and withheld sources are excluded.
- **Candidate with media:** Matches owner heads whose `Media.sha256` or `Media.original_sha256` matches the candidate digest, ranking `v1+` heads ahead of `v0` drafts and then oldest (`created_at ASC, id ASC`). Cites the matched head directly without creating a new `Source` row or uploading duplicate bytes. Never falls back to URL matching when media is present.
- **Candidate without media:** Matches owner heads holding a `SourceLink` with the same normalized canonical URL (`source_archive._normalised_target`), ranking `v1+` ahead of `v0` and then oldest. If multiple owner heads share that URL with distinct media files (such as a multi-photo post), the match is treated as ambiguous and no source is auto-reused.
- **Cross-analyst matches stay local:** When a matching source belongs only to another analyst, ingestion creates a local `v0` draft source so the owner can edit metadata during review. `duplicate_media` (identical `Media.sha256`) and `duplicate_source` (matching canonical URL with different bytes or link-only) flag the overlap, and `POST /sources/probe` surfaces public matches in the publish confirmation dialog for one-click citation.
- **Sibling proof images:** [`detection._sibling_proof`](../backend/app/services/detection.py) reads proof images from the owner's live events sharing a post ID with the detection so sibling coordinates reuse the same stored proof image object (`storage_url`).
- **Storage key:** Detected media is stored under `detected/<uuid>`, a key that names no event.

### Re-import

`persist_detections` matches existing rows owned by the analyst at the same 6-decimal coordinate via two legs:

1. **Provenance leg:** Incoming X post IDs intersect stored `event_detections.thread_post_ids` (or anchor `from_post_id`), and incoming Bluesky AT URIs intersect stored `event_detections.thread_post_uris`, avoiding URL-spelling drift, handle renames, and archive-vs-live anchor differences.
2. **Source URL leg:** Any live source link or non-redacted version snapshot link matches `detection.source_url`, collapsing delete-and-repost duplicates.

[`detection._row_disposition`](../backend/app/services/detection.py) decides the write action:

| Matched row state | Action |
|---|---|
| Soft-deleted (`deleted_at`) | Skip (takedowns stay removed). |
| Withheld (`hidden_at`) | Skip (moderation freezes the row). |
| Past version 0 (`version_no > 0`) | Skip (published at v0 -> v1; never overwrite analyst edits). |
| `draft` at version 0 | Update in place (keeps ID, owner, stamps, provenance/`via`; refreshes title, coords, date, sources, `post_at`, proof, media). |
| `closed` (any prior status) | Skip (rejected detections and retracted geolocations stay closed). |
| No match | Insert new `draft` row. |

Protected rows and no-op updates count as `skipped`. A failed media fetch preserves existing stored media while updating other fields. Media compares by `Media.sha256`, so an identical re-run uploads nothing.

An update never mutates a cited source in place. When detected sources or footage change, the row unlinks removed sources and cites sources through [`match_owner_source`](#same-owner-source-deduplication):

- **New footage:** The first sibling re-imported uploads the new file onto a new `v0` source (unless an owner head already holds that digest). Each later sibling in the pass cites that head.
- **Moved links, same footage:** If the event cited an unshared `v0` source, the re-import replaces it with a new `v0` source that names the stored object again. If the event cited a `v1+` or shared source holding that digest, that source stays cited and untouched.
- **Old source:** A replaced `v0` source keeps its row, links, and file while any other event or case cites it, and is deleted when unused (`delete_orphan_sources(..., draft_only=True)`). A validated `v1+` or shared source is never mutated or deleted on re-import.
- **Old object:** [`sweep_unreferenced`](data-model.md#media-derivatives-two-layer-uploads-and-sha-256-tracking) deletes it after the commit once no `media` row and no readable version names it.

Deleting or hard-deleting one sibling keeps the shared source and its object while another event cites them.

## The bot

The bot layers mention delivery and capped replies onto the shared engine. Manage webhook registration and CRC checks with [`backend/scripts/manage_x_webhook.py`](../backend/scripts/manage_x_webhook.py) (see [`engineering.md`](engineering.md#x-webhook-operations)).

- **Mention delivery and one table:** Mentions land in [`bot_mentions`](../backend/app/models/bot_mention.py) via `enqueue_mentions` (`ON CONFLICT (mention_post_id) DO NOTHING`). Pre-queue filtering drops the bot's own posts, posts whose own text does not mention the bot (for example quote-tweets matched by X v2 search or filtered stream only through the quoted post), and replies to the bot whose only `@ViditBot` sits in X's prefix. Two real-time transports are supported:
  - **Filtered stream (`X_STREAM_ENABLED=true`, [`services/x_stream.py`](../backend/app/services/x_stream.py)):** The worker runs a dedicated `x-stream-worker` thread connected to `GET /2/tweets/search/stream` and reconciles two rule sets (`vidit:linked` batches of `@<bot> -is:retweet (from:...)` up to 1,024 characters for live accounts with `x_handle`, plus `vidit:public` `@<bot> -is:retweet -from:<bot> -to:<bot>`). A sliding-window `ViralGuard` adds `-conversation_id:<id>` exclusions to `vidit:public` for 24 hours after 15 non-linked mentions in 10 minutes on one conversation (and pauses `vidit:public` for 1 hour after 60 non-linked mentions in 15 minutes globally, or when active exclusions no longer fit in 1,024 characters), while `vidit:linked` stays active. Stream payloads prime the `x_post` read cache. Reconnect and daily 12:00 UTC catch-up runs pack linked-handle queries to 512 characters (`RECENT_SEARCH_QUERY_MAX_LEN`) for `GET /2/tweets/search/recent` so muted viral threads are never re-billed. A failed reconnect catch-up logs the error and still reconnects the stream. Fresh catch-up inserts log a `stream gap` warning.
  - **Account Activity webhook (`X_STREAM_ENABLED=false`):** `POST /webhooks/x` (HMAC-verified in [`routers/webhooks.py`](../backend/app/routers/webhooks.py), dropping retweets before queueing) pairs with the daily 12:00 UTC catch-up on `GET /2/users/:id/mentions` ([`bot_catch_up_cursor`](../backend/app/models/bot_mention.py)). With `X_WEBHOOK_ENABLED=true`, fresh catch-up inserts log a `webhook gap` warning to stderr.
- **Queue draining and ledger:** `bot.drain_mentions` claims rows via [`row_locks.claim_retryable_job`](../backend/app/services/row_locks.py) (`FOR UPDATE SKIP LOCKED`, 1 h stale window, 3 attempts). Finished rows clear `payload` and remain as the dedup and reply-cap ledger (`done` with outcome `created`, `updated`, `skipped`, `inherited`, `no_account`, `no_detection`, or `failed`). A mention whose author has no live linked account skips source chases (`chase=False`), ledgers `no_account` when a linked account would have produced a detection or started an assist run, and ledgers `no_detection` otherwise.
- **Inherited-tag suppression:** Any `@ViditBot` past a reply's leading mention run (including `.@ViditBot` or a handle repeated after X's deduplicated reply prefix) is explicit. If `@ViditBot` sits only inside the leading run, the bot checks whether the parent post is already in `bot_mentions` (zero X API reads), and only otherwise reads the parent: if the parent mentions the bot or X serves it to nobody (deleted, protected, withheld), the mention ledgers `inherited` silently; otherwise it runs as a typed tag (preserving bare `@ViditBot` replies under coordinate threads). A parent read that fails upstream re-queues the mention within the attempt budget.
- **Replies:** Every reply opens with a status line, then one `⚠` line per warning or reason, then a link. The status line starts with `✅` when the bot saved a draft or started a run, `❌` when the tag led to nothing, and `⚠` when the analyst must act before a run starts. A success reply ends with the event or run URL. A refusal reply (`bot._refusal_reply`) ends with the bot guide URL (`/bot`) and a tail made of `m` and the last five digits of the mention id. The guide URL is the same in every reply, so the tail keeps each refusal unique. Every bot reply answers a tagging post, which X bills as a summoned reply at one rate with or without a URL. Each URL counts as 23 weighted characters toward X's 280-character cap, and overflow drops warning lines before the link. Replies stay unique per event or mention (avoiding 403 duplicate rejections) and capped by `BOT_MAX_REPLIES_PER_HOUR` (default 40) and `BOT_MAX_REPLIES_PER_AUTHOR_PER_HOUR` (default 10) for linked authors, plus a separate `BOT_MAX_NO_ACCOUNT_REPLIES_PER_HOUR` (default 10) for `no_account` replies, all seeded from the ledger. Exceeding a cap skips only the reply.
- **No-account reply:** A `no_account` mention earns one reply that names the admin contact to ask for an account (`bot.compose_no_account_reply`). `bot._no_account_reply_due` allows one such reply per handle, read from the ledger, bounded by `BOT_MAX_NO_ACCOUNT_REPLIES_PER_HOUR` so bursts from unlinked accounts never spend the linked-analyst reply cap. A handle that a deactivated account carries earns no reply.
- **Assist commands:** A typed tag whose first word after the mentions is `geolocate` or `prove` is an assist command ([`bot_assist.parse_assist_command`](../backend/app/services/bot_assist.py)), and so is a bare tag in a reply to another author's post (`bot_assist.implicit_geolocate_command`). The bot handles it before the detection engine, so an assist command creates no detection. See [Assist commands](#assist-commands).

| Outcome | Bot reply | Condition |
|---|---|---|
| Detections created | `✅` with count, `⚠` warnings, event link | Within reply caps |
| Open detection updated | `✅` reading *updated*, warnings, link | Within reply caps (`updated`) |
| Detection already published | `✅ Already published on Vidit` (or `✅ N events already published on Vidit`), event link, plus mention tail on X | Within reply caps (`skipped`) |
| Refusal or write failure | `❌ Nothing saved`, one `⚠` line (refusal code or admin contact), guide link | Linked author and not a reply to the bot |
| `no_account` | `❌ No Vidit account linked to this handle`, one `⚠` line (admin contact to ask for one), guide link | First `no_account` reply to the handle, no account carries the handle, not a reply to the bot, within reply caps |
| Assist run started | `✅ Public geolocation run started` or `✅ Public proof run started` (with clips when provided), optional `⚠` warning when another active or verified run already exists on the same source, run link | Within reply caps (`created`) |
| Assist run reused | `⚠` notice naming whether the active or verified run belongs to the caller or another analyst (with clips when provided), run link and mention tail | Within reply caps (`skipped`) |
| Assist footage with several shots | `⚠ Several shots detected`, prefilled assist form link | Within reply caps (`skipped`) |
| Assist command refused | `❌ Assist run not started`, one `⚠` line with the reason, guide link | Within reply caps (`skipped`) |
| `inherited`, other `skipped` detections (deleted, withheld, closed, or unchanged draft), repeated `no_account` | None | Silent |

### Assist commands

An assist command starts a geolocation assist run from X. It needs `GEOLOCATION_ASSIST_URL` and `GEOLOCATION_ASSIST_SECRET` ([`self-hosting.md`](self-hosting.md)).

| Command | Run mode | Arguments |
|---|---|---|
| `@ViditBot geolocate [ranges] [note]` | `geolocate` | Optional video timestamp ranges and free-text note. |
| `@ViditBot prove <coordinate> [ranges] [note]` | `prove` | A target coordinate, plus optional video timestamp ranges and note. The first coordinate is the target. |
| Bare `@ViditBot` in a reply to another author's post | `geolocate` | None. |

The keyword is case-insensitive and can end with `:`, `,` or `;`. `bot_assist._extract_clip_ranges` reads explicit video timestamp ranges (`M:SS-M:SS`, `H:MM:SS-H:MM:SS`, `from X to Y`, `between X and Y`, with `-`, Unicode dashes, `->`, `→`, or `to`), ignoring ranges followed by time-of-day markers (`UTC`, `GMT`, `local`, `am`, `pm`, and common timezone codes). Parsed ranges are sorted, checked for order, overlap, and the 20-range cap (`ASSIST_MAX_CLIP_RANGES`), and stripped from the analyst note so pre-cut timestamps do not mislead the engine after trimming. For `prove`, the first coordinate is also stripped from the note. `bot_assist._compose_context` writes the footage post's text first (cut at 1,000 characters, narrowed further if needed so the note fits), then the note, then the text of the [named posts](#the-chase). It cuts the result at `ASSIST_CONTEXT_MAX_LENGTH` (3,000 characters).

**Bare tag:** A reply that holds only mentions, with no media and no quote, under a post by another author reads as `geolocate`. The detection engine never reads another author's parent, so this tag can import nothing. The rule reads `Mention.in_reply_to_user_id`: a reply to the author's own post keeps the [bare-tag climb](#what-acquisition-reads), and a reply to the bot is excluded. Any text beyond mentions keeps the tag in the detection engine, so a typed sentence never spends a run. The rule is off while assist is not configured. A bare tag that X carried over from a parent that mentions the bot stays `inherited`.

- **Footage post:** `bot_assist._resolve_source_post` reads the first of these posts that carries a photo or video: the post the mention quotes, the post the mention replies to (any author) or the post that parent quotes, then the mention itself. `bot_assist._select_source_media` keeps the post's photos and at most one video in post order, up to `ASSIST_MAX_MEDIA` (10) files.
- **Checks before any media fetch:** `assist.check_access` verifies configuration and account access. Invalid timestamp ranges fail before any media fetch, and timestamps on a post without a video fail before downloading any file. Quotas and monthly budget are enforced after deduplication so a mention matching an active or verified run still receives its link.
- **Single shot or explicit clips:** `uploads.stage_source_bytes` stages each selected file as a private upload, and `assist.create_run_or_reuse` either reuses an equivalent active or verified run (expiring the temporary uploads and charging no quota) or starts a new run with the first upload as `upload_id`, any remaining uploads as `additional_upload_ids`, the footage post as `source_url`, its first line as the title, any parsed `clip_ranges`, and the post text, the analyst note and the named post texts as context. When a new run starts with different context, clips, target, or mode on a source that already has an active or verified run, the start reply adds a `⚠` warning line linking that run and naming whether it belongs to the caller or another analyst. When `clip_ranges` is present on a video, the bot skips `detect_shots` and lists the clips in the start reply (`0:12 -> 0:24` for 1 to 2 clips, or `N clips`). No public source exists before the analyst reviews the run.
- **Several shots (no timestamps):** When the analyst gave no timestamps and the provider cuts the video into more than one shot (`assist_client.detect_shots`), no run starts. The reply links `/assist` with `mode`, `source_url`, `note` (capped at 400 characters when non-empty), and for `prove` `lat` and `lng`, so the analyst picks the shots on the assist form with the note prefilled. When the form fetches the link, `mergePostTextWithContext` merges the extracted post text ahead of the prefilled note. A shot detection failure counts as a single shot.
- **Refusals:** The reply names the reason: assist is not enabled, the account has no assist access, `prove` has no coordinate, invalid, overlapping, out-of-range, or photo timestamps, a run is already active, a quota or budget is reached, the post is unreadable, the post carries no photo or video, or the media fetch fails.

## The Bluesky bot

[`services/bluesky_bot.py`](../backend/app/services/bluesky_bot.py) layers AT Protocol mention polling and capped replies onto the shared engine, using [`services/bluesky_api.py`](../backend/app/services/bluesky_api.py).

- **Configuration:** Set `BLUESKY_BOT_HANDLE` and `BLUESKY_BOT_APP_PASSWORD` (optional `BLUESKY_PDS_URL`, default `https://bsky.social`). Leave both empty to keep the Bluesky bot off.
- **Polling and queue:** The worker polls `app.bsky.notification.listNotifications` every 30 seconds, inserts new mentions into `bluesky_bot_mentions` (`ON CONFLICT (mention_uri) DO NOTHING`), and advances `bluesky_bot_cursor`. Sessions stay cached in memory and refresh automatically on token expiry.
- **Attribution and replies:** Mentions resolve the owner by immutable `bluesky_did` (falling back to `bluesky_handle`), acquire the post and same-author parents through `app.bsky.feed.getPostThread`, persist `draft` events with `origin = 'bluesky_bot'`, and reply via `com.atproto.repo.createRecord` with UTF-8 link facets under the same hourly reply caps (`BOT_MAX_REPLIES_PER_HOUR`, `BOT_MAX_REPLIES_PER_AUTHOR_PER_HOUR`).

## The pasted-post import

`POST /events/import-from-tweet` accepts one X or Bluesky post URL, runs [acquisition](#what-acquisition-reads), [chasing](#the-chase), and the engine, and returns `TweetImportRead` (created, updated, and skipped IDs plus warnings).

- **Own posts only:** Author must match the caller's linked `x_handle` (for X) or `bluesky_did` / `bluesky_handle` (for Bluesky) before parent hops or chases run (`not_your_post` on mismatch; `post_unreadable` if the upstream serves no body).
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

`POST /osa/import` ([`services/osa/importing.py`](../backend/app/services/osa/importing.py)) ingests validated OSA 0.5.0 JSON documents and `.osa.zip` packages for the signed-in analyst. Caller-owned live non-site sources match first by `osa_id`, by `id`, or by the `id` of one of their superseded versions ([source versions in imports](api.md#osa-exchange)). Unmatched source entries then fall back to [`source_match.match_owner_source`](#same-owner-source-deduplication) (matching by media digest when media is declared, or normalized canonical URL when no media is declared and the URL is unambiguous) and cite the matched head directly without overwriting its curated content or re-uploading duplicate media. New sources attached only to `draft` events start at `version_no = 0`; sources attached to a `geolocated` event or case, or not cited by any event or case in the document, start at `version_no = 1`. Events meeting the publish floor land as `geolocated` (`created_event_ids`); incomplete events land as `draft` (`draft_event_ids`); imported cases return in `created_case_ids`, and imported unreferenced sources return in `created_source_ids`.

On `/submit?mode=osa`, [`lib/osaParser.ts`](../frontend/src/lib/osaParser.ts) unpacks `.osa.json` and `.osa.zip` files client-side with `fflate` and routes by package shape:

- **Single event (1 event, 0 cases):** [`lib/osaHandoff.ts`](../frontend/src/lib/osaHandoff.ts) stages bundled source files (`POST /uploads`) and proof images (`POST /uploads`, `purpose=proof`), converts proof Markdown to editor HTML, stores a time-limited handoff, and redirects to `/submit?mode=single` for review before publishing.
- **Case or multi-event (at least 1 case or 2 events):** [`OsaImportCard`](../frontend/src/components/osa/OsaImportCard.tsx) previews cases (title, metadata, and Description card), events (classified client-side as `Geolocated` or `Draft` against the publish floor), and unattached sources (excluding sources attached to an event), offers a conditional default conflict selector that recalculates readiness live, and posts the file to `POST /osa/import` before redirecting to the case, drafts queue (`/profile/{username}/drafts`), or created event.
- **Sources only (0 events, 0 cases):** previews standalone sources and offers **Submit an event** (stages media into `/submit?mode=single`) or **Import as sources** (posts to `POST /osa/import` and opens the created source or the analyst profile).

## See also

- [`api.md`](api.md#openapi-contract) for `import-from-tweet`, `import-archive`, and `uploads/from-link`.
- [`data-model.md`](data-model.md#models-and-database-invariants) and [`models/event.py`](../backend/app/models/event.py) for `events`, `event_detections`, `bot_mentions`, and `archive_import_jobs`.
- [`engineering.md`](engineering.md#scheduler-services) for the `worker` role and [`engineering.md`](engineering.md#x-webhook-operations) for webhook operations.
- [`archival.md`](archival.md) for archived snapshots on source links.
