# Ingestion: a post becomes an event

One detection engine, three entries. The bot, the pasted-tweet import and the archive backfill resolve through the same core and write through the same path, so a fix on one reaches all three.

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef store fill:#0b5c5b,stroke:#083f3e,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`specific to one entry`"]:::spec
    l2["`shared acquisition`"]:::shared
    l3["`the engine, thick-bordered`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  subgraph paste [Paste: a post URL on /submit]
    direction LR
    p1["`**import_from_tweet**
    rate limit, typed errors`"]:::spec --> p2["`**import_pasted_post**
    own post only: author is the linked handle`"]:::spec
  end
  subgraph bot [Bot: a tag on X]
    direction LR
    b1["`**enqueue_mentions**
    delivery: the webhook or the catch-up at 12:00 UTC, into one table`"]:::spec --> b2["`**drain_mentions**
    linked account, reply budget, the same table as ledger`"]:::spec
  end
  subgraph archive [Archive: an X export]
    direction LR
    a1["`**archive_jobs.process**
    browser strip, presigned S3, job queue, worker`"]:::spec --> a2["`**read_tweets, stitch**
    drop retweets, stitch self-threads`"]:::spec
  end

  hop["`**acquire_thread**
  one hop: the post plus the same-author post it replies to; a bare tag climbs to the coordinate post`"]:::shared
  chase["`**chase_thread**
  the sole source candidate: X status, Telegram or TikTok embed, retries`"]:::shared
  resolve["`**resolve_threads**
  pure: one Detection per coordinate, or a RequestDraft when asked, warnings and refusals`"]:::core
  persist["`**persist_detections**
  re-import match, media, write`"]:::core
  rows[("`**events**
  detected rows`")]:::store

  subgraph feedback [What the analyst gets]
    direction LR
    f1["`**compose_reply, compose_request_reply**
    bot: in-thread reply, ref plus warnings`"]:::spec
    f2["`**TweetImportRead**
    paste: detection ids and warnings; review opens on a clean run`"]:::spec
    f3["`**archive_import_complete_email**
    archive: counts plus warnings`"]:::spec
  end

  p2 --> hop
  b2 --> hop
  a2 --> chase
  hop --> chase --> resolve --> persist --> rows
  persist --> f1
  persist --> f2
  persist --> f3
```

`Detection` is the shape travelling between [`resolve_threads`](../backend/app/services/tweet_ingest/resolve.py) and [`detection.persist_detections`](../backend/app/services/detection.py), and `RequestDraft` is the one other, read by [the bot](#the-bot) alone. Each region of the diagram has a section below: [the contract](#the-contract) is what the engine reads, the [grammar table](#grammar-table) pins it shape by shape, and the entries are [the bot](#the-bot), [the pasted-tweet import](#the-pasted-tweet-import) and [the archive backfill](#archive-formats). The analyst-facing projection is [`/import`](../frontend/src/app/import/page.tsx), one section per entry (`#bot`, `#paste`, `#archive`); `/bot` and `/archive` redirect into it.

**Module layout.** [`tweet_ingest/`](../backend/app/services/tweet_ingest) splits on whether a module fetches: `records`, `extract`, `stitch` and `resolve` fetch nothing, and `urls` is the URL vocabulary they read, the one place a post URL is written back from an id. `syndication` is the X read, `chase/` holds one chaser per technology behind one dispatcher, `acquire` is the live acquisition, `archive` reads the export off disk, and `retry` is the schedule every fetch runs under. [`test_ingest_boundaries.py`](../backend/tests/test_ingest_boundaries.py) pins the direction: no pure module imports `syndication`, and only `acquire` imports `chase/`.

## The contract

Every derived field is either correct or empty. A field fills only on an explicit signal in the analyst's own text.

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`an exit that produces nothing`"]:::spec
    l2["`a derived field`"]:::shared
    l3["`the decisive rule, and what comes out`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  text["`**own_posts**
  the analyst's own text only: the post, the same-author posts above it, the self-thread; a retweet is dropped`"]:::shared
  coords["`**scan_coords**
  four formats, position-free, deduplicated at six decimals`"]:::shared
  refuse["`**refusal**
  coords_missing, coords_invalid, post_unreadable`"]:::spec
  src["`**resolve_source**
  a sole quote outranks links, else the sole footage candidate; several leave it empty`"]:::core
  sec["`**resolve_secondary_sources**
  every footage candidate the source slot did not take, then the context links`"]:::shared
  media["`**split_media**
  the source's media, or the first own video; everything else is a proof image`"]:::shared
  title["`**derive_title, clean_proof_text**
  first line beyond coordinates and links; the raw text, t.co expanded`"]:::shared
  detection["`**Detection**
  one per coordinate, plus its warnings`"]:::core
  draft["`**RequestDraft**
  no coordinate, footage and a named source, when the caller asks; travels beside the refusal`"]:::core

  text --> coords
  coords -- "no coordinate" --> refuse
  coords --> src --> media --> title --> detection
  src --> sec --> detection
  title -- "no coordinate, footage, a source, asked" --> draft
```

**In**: the threads the entry acquired. Never across authors, and one hop for a post with content of its own ([see what acquisition reads](#what-acquisition-reads)), so an analyst posts the coordinate and replies to themselves with the source link, and provenance anchors on the parent whichever of the two the entry was pointed at. The archive reads its threads from the export, which carries every reply edge inline. Acquisition runs [the chase](#the-chase), so resolution does no I/O.

**Out**: one `Detection` per coordinate, or one refusal for the thread. `post_unreadable` (X served no body), `coords_missing` (no coordinate in the analyst's own text) and `coords_invalid` (a coordinate-shaped string outside the world) are all the engine tells apart.

A coordinate-less thread is a refusal for every entry, and the refusal travels whatever else the resolution carries. Beside it the engine emits a `RequestDraft` when the caller asks for it and the thread carries footage and names a source, whatever host that source sits on, read off the same source, media, title and date derivations the detections use. Only [the bot](#the-bot) asks. The draft stores an X status and a `t.me` post in one canonical spelling, since the dedup that keeps a re-tag off a second row compares the stored URL as a string; every other host is stored as the post wrote it.

Three more codes are worded beside the three and raised outside the coordinate scan. All three reach the analyst as the bot's ❌ reply, and `thread_truncated` also reaches the paste:

| Refusal | Raised when |
|---|---|
| `footage_unusable` | The write path refused a drafted request's footage, for size or for bytes nothing could read. |
| `request_not_possible` | The caller asked for a request and the coordinate-less thread can never yield one: it declares a source and carries no footage to open the request with. `coords_missing` travels underneath, so only that caller sees this. |
| `thread_truncated` | The thread carries no coordinate and [acquisition](#what-acquisition-reads) read it only in part, so the coordinate may sit in a post it never reached. It replaces `coords_missing` and the thread drafts no request. |

Each derived field fills on a signal in that text, or stays empty:

| Field | Rule |
|---|---|
| Coordinate | Four extractors ([`extract.py`](../backend/app/services/tweet_ingest/extract.py)) run in the order below; position in the line does not matter and there is no cap. Several coordinates make several detections and raise `several_coordinates`. |
| `source_url` | Every link is a footage candidate whatever its host, minus four kinds that point at no footage: a status link back to the analyst's own post, an X link naming no status, a Google Maps link, which is where the coordinate came from, and a link on a [context host](#context-hosts). A quote is itself a candidate, so two quoted posts are two candidates. Several candidates raise `source_ambiguous` and all of them land as [mirrors](#mirrors-and-context-links); none raises `source_missing`, whatever context links the post carries. |
| Link post date | An X status link, on the source or a mirror, is dated off its status ID: the ID holds the post's millisecond above bit 22 (`urls.x_status_posted_at`), so the date needs no fetch and is cut to the second. A pre-snowflake ID or an instant in the future dates nothing. Any other link is dated only when [the chase](#the-chase) served its post date. |
| `from_url` of the [`event_detections`](../backend/app/models/event.py) row (`detected_from_url` on the wire) | The thread's own permalink. Provenance, never the source. |
| Source media | The media of the post the source names and nothing else, so another quoted post's media is dropped rather than filed as annotation. One file for the declared source (one file per source, `uq_media_source_id`); with no quote, the chased post's media fills the slot, else the thread's first own video. Photos are never promoted: the proof embeds images only, so a video left in the annotation slot is dropped at persistence. |
| Title | Cut at 120 characters on a word boundary. Nothing inside the qualifying line is stripped, so a hashtag, a mention, a link or a coordinate inside it stays. No line qualifying leaves it empty for review. |
| Proof | The raw text minus two things: the `t.co` wrappers X appends for the post's own attached media, and the bot's `@handle` where it opens a line. |
| Stored media | Photos re-encoded to `records.PHOTO_CONTENT_TYPE`, the format the display derivatives (`_hero`, `_thumb`) use, from any image format an upload accepts, so no entry reads a photo's type off a payload field or a filename; videos stored as fetched, the mp4 variant every payload reader picks. `MAX_IMAGE_SIZE` and `MAX_VIDEO_SIZE` apply to the fetched bytes, before the re-encode. Over-cap media, and a photo in a format uploads do not accept, is skipped while the detection still lands. |

| Coordinate form | Example |
|---|---|
| Decimal pair | `48.012345, 37.802411` |
| Decimal degrees plus hemisphere | `33.1°N 35.5°E`, `N48.0123 E37.8024` |
| DMS | `48°00'45"N 37°48'08"E` |
| Google Maps `@lat,lng` | `google.com/maps/@48.0123,37.8024,15z` |

**Retweet.** `extract.is_retweet` anchors the `RT @<handle>:` prefix at the start of the text, so text mentioning RT further in is kept. [`archive.py`](../backend/app/services/tweet_ingest/archive.py)'s `read_tweets` drops the entry before stitching, which costs no thread: a retweet is never anyone's reply parent.

**Attribution.** A detection is owned by the existing Vidit account whose `x_handle` an admin linked ([`detection.linked_owner`](../backend/app/services/detection.py), the one map from a handle to an account), and no entry creates a user. The link binds to the invite code at mint time and copies onto the account at registration; `PATCH /admin/users/{id}` ([OpenAPI contract](api.md#openapi-contract)) repairs and backfills it; an analyst cannot link a handle themselves. A post quoting someone else's footage credits the importer, and contested attribution goes through the claim/dispute pipeline.

**Coverage is text-only.** On a 48.5k-tweet external OSINT corpus (853 analysts), reading coordinates from post text recovers about 86% of the geolocations at about 0% false positives. The remaining 14% carry the coordinate only inside the image, which would take vision over every backfilled media item and is out of scope. The import panel states the limit when a pasted post produces no detection.

### What acquisition reads

The two live entries read the analyst's own posts through one function ([`acquire.py`](../backend/app/services/tweet_ingest/acquire.py)). What it reads depends on whether the post it is pointed at says anything of its own.

```mermaid
flowchart TD
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`what the thread ends up holding`"]:::spec
    l2["`a fetch, one per parent`"]:::shared
    l3["`the decisive rule`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  post["`**the post an entry names**
  the tagged post, or the pasted URL`"]:::spec
  bare{"`**bare tag?**
  mentions only: no other text, no media, no quote`"}:::core
  hop["`**one hop**
  the same-author post it replies to`"]:::shared
  climb["`**climb one parent**
  same author only, at most 3 fetches, each parent joins the thread`"]:::shared
  coord{"`**scan_coords**
  does the climbed post carry a coordinate, in its expanded text?`"}:::core
  above["`**one post above**
  the footage the coordinate post replies to; joined only when it carries media and no coordinate of its own`"]:::shared
  out["`**the thread**
  parents first, then the named post`"]:::spec

  post --> bare
  bare -- "no: content is read where it sits" --> hop --> out
  bare -- "yes: a pointer at the thread above" --> climb --> coord
  coord -- "no, and a fetch is left" --> climb
  coord -- "no, and the cap is spent: truncated if a parent is left unread" --> out
  climb -- "X does not serve the parent: truncated" --> out
  coord -- "yes, and a fetch is left" --> above --> out
  coord -- "yes, with media of its own, or the cap spent" --> out
```

**One hop.** A post carrying text, media or a quote is content, and content is read where it sits: the post plus the same-author post it replies to, nothing further.

**The bare tag.** A reply whose text is mentions and whitespace, with no media and no quoted post, says only "read the thread above me". It is the shape an analyst produces by dropping `@ViditBot` under the last post of their own geolocation thread, where the coordinate sits two or more posts up. Acquisition re-anchors on it: it climbs the same author's parents and every post it climbs through joins the thread, so a source line between the tag and the coordinate still reaches the resolution.

**Where the climb stops.** The climb stops on the first parent carrying a coordinate ([`scan_coords`](../backend/app/services/tweet_ingest/extract.py)). It scans the expanded text, the same text the engine resolves, so a coordinate carried by a Google Maps link stops it exactly as a typed one does. A coordinate-shaped string outside the world stops it too, which is what turns a typo into the `coords_invalid` the analyst can act on.

What follows depends on that post. A coordinate post carrying media of its own is the footage carrier, so the read ends there. A coordinate post carrying none reads a single post further, the footage it replies to, and joins that post only when it carries media and no coordinate of its own: a post with a coordinate of its own is a separate geolocation whose footage sits elsewhere, and a post with neither adds only its links, which can leave the thread's source ambiguous.

Three parent fetches is the ceiling, the footage read included, which bounds what one pointer costs the shared syndication budget. A coordinate met on the third fetch therefore ends the read there and the post above it is not fetched.

**A truncated read.** Acquisition flags the thread truncated (`AcquiredThread.truncated`) when the search for the coordinate stops before the thread ends. Two cases set the flag:

- A same-author parent fetch fails with X not answering after the retries, on either leg.
- The climb spends the ceiling without meeting a coordinate while the last post it read still replies to another post.

A parent that is gone or restricted ends the thread rather than cutting it, and so does a parent by another author. A truncated thread keeps what it read. When that holds a coordinate, the thread resolves as any other. When it holds none, `AcquiredThread.resolve` refuses `thread_truncated` instead of `coords_missing` and drafts no request, so the analyst tags again from the coordinate post instead of editing a post that was fine. A lost footage read above a coordinate post truncates nothing, since the coordinate is already read.

**One author.** A parent by another author never joins the thread and ends the climb, on both legs. That is also the loop guard: a courtesy bare tag under the bot's own reply climbs nothing, because the bot is another author.

### The chase

One chase step runs per thread and spends at most one fetch ([`chase_thread`](../backend/app/services/tweet_ingest/chase/__init__.py)). A quote names the target by post id, and only when the records do not already carry it: syndication embeds the quoted post and an export joins a quote of a post it also holds, so only a quote pointing outside the export is left to fetch. Failing a quote, the thread's sole candidate names the target by URL, and a chase that comes back authored by the thread's own author is a cross-reference, never footage. A thread whose quote is already served, and an ambiguous thread, chase nothing.

The host decides what gets *fetched*, never what gets *stored*: one module per technology answers for its own hosts and one dispatcher asks them in turn ([`chase/`](../backend/app/services/tweet_ingest/chase)).

| Target | Chaser | Fills |
|---|---|---|
| An X status | Syndication ([`syndication.py`](../backend/app/services/tweet_ingest/syndication.py)) | The author, the post date, the media |
| A public `t.me/<channel>/<id>` post | Its embed ([`chase/telegram.py`](../backend/app/services/tweet_ingest/chase/telegram.py)) | The post date, plus the media when the embed serves it; a sensitive post serves the date and no media. The notice the embed shows a browser that cannot draw a custom emoji does not withhold the media |
| A TikTok post (`tiktok.com/@<user>/video/<id>` or `/photo/<id>`) or short link (`vm.tiktok.com/<code>`, `vt.tiktok.com/<code>`, `tiktok.com/t/<code>`) | Its embed ([`chase/tiktok.py`](../backend/app/services/tweet_ingest/chase/tiktok.py)); a short link's redirect is read, never followed, and must name a post | The post date, plus the video file, or one image per photo; never the music track |
| Every other candidate | None | `source_url`, link-only |

`POST /uploads/from-link` ([OpenAPI contract](api.md#openapi-contract)) runs the same dispatcher and CDN fetch on one link an analyst names.

Every chase is fail-soft: a refusing upstream reads as "no footage", never as a failed import. The dispatcher answers `chased`, `not_accessible`, `transient_failure` or `no_target`, and only the transient one changes what the analyst is told: `source_fetch_failed` instead of `source_footage_missing`.

**Retries.** Every outgoing fetch shares one schedule ([`retry.py`](../backend/app/services/tweet_ingest/retry.py)): three attempts, pausing 1 s then 3 s, never sleeping more than 6 s in total, honouring a longer `Retry-After` within that budget. Only a throttled or unreachable upstream earns a retry; a post that is gone, a restricted one and a payload that will not parse come back on the first attempt.

### Mirrors and context links

`secondary_sources` ([`resolve_secondary_sources`](../backend/app/services/tweet_ingest/resolve.py)) holds the footage candidates the source slot did not take, in order, then the context links, with blanks and repeats dropped. The list is cut to 9, footage candidates first, so the declared source and the rest fit the 10 sources an event holds. At review the analyst keeps each one, moves its links onto another source, or drops it. Each becomes a source of its own on the row (see [What a detection writes](#what-a-detection-writes)).

A mirror is a footage candidate: a `direct` source of kind `unknown`. A context link is a `context` source of its host's kind.

### Context hosts

`CONTEXT_HOSTS` ([`urls.py`](../backend/app/services/tweet_ingest/urls.py)) is a closed list of hosts that never carry the filmed act. A host covers itself and its subdomains, and a path prefix narrows it where the host serves other products. A link on one of them is never a footage candidate, so it neither fills the source slot nor makes the source ambiguous, and the chase never fetches it.

| Host | Path | Kind | Title |
|---|---|---|---|
| Every host of an [imagery provider](imagery.md#providers) | the provider's | `aircraft` for an aircraft archive, `satellite` otherwise | the provider's name, such as Google Earth web or Copernicus Browser |
| `mapcarta.com`, `geoview.info`, `oct7map.com`, `3rbmap.com` | any | `other` | none |
| `wikipedia.org` | any | `article` | none |
| `gofundme.com` | any | `other` | none |

A Google Maps link sits on the provider list but reads as the coordinate first, so it never becomes a source.

A news or official site stays a footage candidate: it can host the only copy of the footage. The review raises a context source to `indirect` when the imagery shows the aftermath.

Two links count as one when they share an identity. An X status keys on its status ID, so `x.com`, `twitter.com`, trailing-slash and query variants of one status are one link. Every other host keys on host plus path plus the query minus tracking parameters (`utm_*`, `si`, `s`, `t`, `ref*`, `feature`, `fbclid`, `gclid`, `igshid`): `watch?v=AAA` and `watch?v=BBB` are two links, `watch?v=AAA&si=…` is one link shared twice. The candidate whose identity matches the resolved `source_url` is excluded.

### Warnings

A warning is not a refusal: the detection lands either way, and review answers it. `Outcome.warnings` counts one per code over the detections of the pass, from both halves of the engine. `resolve_threads` raises what it could not settle from the post:

| Warning | Raised when |
|---|---|
| `source_ambiguous` | Several footage candidates, so `source_url` stayed empty and each landed as a source of its own. |
| `source_missing` | No footage candidate: no quote, and no link off the context hosts. A context link does not count. |
| `several_coordinates` | One thread carried several coordinates, so it produced one detection each. |

`persist_detections` raises what the row it wrote ended up with, on every created or updated row:

| Warning | Raised when |
|---|---|
| `source_footage_missing` | No `direct` or `indirect` source carries a file, the set the [evidence floor](api.md#evidence-floor) reads: a link-only source, a media-less or restricted source post, or a fetch that came back short. |
| `source_fetch_failed` | Same empty source slot, but the chase died on an upstream that would not answer, the retries already spent. The footage may well exist, so importing the post again later is a repair; the two footage codes never appear together. |
| `source_date_unknown` | The source's post date is unknown: a source off X whose chase served no date. The provisional event date anchors on the analyst's own post alone. |
| `duplicate_media` | The row's media already exists on another event, by exact `Media.sha256` equality against every event outside the pass. |

Review answers an empty source slot from the edit form: the source's post link imports its file, or a proof image that is the footage fills the slot with a copy (see [source blocks](design.md#source-blocks)).

The footage and date warnings are dropped on a detection already carrying `source_ambiguous` or `source_missing`, since an empty source slot already says why there is neither footage nor date. Only created and updated rows count, so a pass that wrote nothing reports no warnings.

A request the bot opened carries two of these codes, which [`detection.open_request`](../backend/app/services/detection.py) raises on the same rules the detections follow: `source_date_unknown`, when the chase for the source served no date, and `duplicate_media`, over the footage the request stored. The remaining codes cannot apply, since a request is born with a source and the footage that fills its source slot: even when the chase answered with nothing to take, the analyst's own copy backs the slot instead, so `source_fetch_failed` and `source_footage_missing` never reach the row. Each reads the same sentence from the same table, in the bot's ✅ reply.

The bot names a refusal back in its [reply](#the-bot), and so does the paste in its response ([OpenAPI contract](api.md#openapi-contract)); the archive reports counts in its [outcome email](#archive-import-worker), since an export refusing several threads for different reasons would be picking a winner. Every code has exactly one wording, in `resolve.WARNING_MESSAGES` and `REFUSAL_MESSAGES`, and every surface reads it; a code added without a sentence fails `test_engine_copy`. Branch on the code, which is stable, not on the sentence.

## Grammar table

Each row is one input shape and the outcome the engine produces for it. The three entries read one grammar, so a change that splits an entry off shows up here as a row that stops matching. A shape in backticks names the fixture that pins the row, under [`tests/ingest_contract/`](../backend/tests/ingest_contract/); a refusal carries the code the bot's failure reply names, and where an entry cannot reach a shape the outcome says so. Outcomes read with the chase on, which is how the import worker runs the archive, and the warnings that apply to every row stay out of the cells.

| Input shape | Outcome |
|---|---|
| No coordinate anywhere (`no_coord`) | `0`, no coordinate (`coords_missing`) |
| No coordinate, an own video and a sole Telegram link (`mirror_telegram_no_coord`) | `0`, no coordinate (`coords_missing`); the bot opens 1 request, source is the chased t.me post; the paste and the archive refuse without a request |
| No coordinate, no media and a sole third-party X status link (`mirror_x_status_no_coord`) | `0`, no coordinate (`coords_missing`); the bot opens 1 request, source is the chased status and its video is the footage; the paste and the archive refuse without a request |
| No coordinate, an own video and a sole link off the chase vocabulary (`mirror_other_host_no_coord`) | `0`, no coordinate (`coords_missing`); the bot opens 1 request, source is the link as the post wrote it with no date, the own video is the footage; the paste and the archive refuse without a request |
| Coordinate inside prose, no link and no quote (`referenceless_annotation`) | 1 detection, source empty |
| Coordinate inside prose behind an `@mention` prefix (`mention_prefix`) | 1 detection, source empty |
| Coordinate alone on its line, or beside its maps link, no other link and no quote | 1 detection, source empty, title empty |
| Two coordinates inside prose (`multi_coord`) | 2 detections |
| Four or more coordinates in the text | one detection per coordinate |
| Hemisphere or DMS coordinate | 1 detection |
| Google Maps `@lat,lng` link carrying the only coordinate | 1 detection |
| Coordinate out of bounds and nothing else | `0`, coordinate out of bounds (`coords_invalid`) |
| Coordinate only in the quoted post (`quote_coord_in_quoted`) | `0`, no coordinate (`coords_missing`); no request for the bot, a coordinate in the quoted post is a geolocation |
| `T:` / `C:` / `S:` marker lines (`marker_lines`) | 1 detection, the markers kept as text |
| `Source:` line naming one of two links | 1 detection, source empty, two mirrors |
| Third-party X status link, a Google Earth link and a Wikipedia link (`context_links`) | 1 detection, source is the status dated off its ID, two context sources: `satellite` titled Google Earth web, then `article` |
| Sole Copernicus Browser link (`context_link_only`) | 1 detection, source empty (`source_missing`), one `satellite` context source titled Copernicus Browser |
| Two links, no `Source:` line | 1 detection, source empty, two mirrors |
| Sole link off the chase vocabulary (Instagram, an article) | 1 detection, source is the link |
| Sole X profile link (`x_profile_link`) | 1 detection, source empty |
| Sole Google Maps link | 1 detection, source empty |
| Sole link back to the analyst's own status | 1 detection, source empty |
| Quote plus one other link | 1 detection, source is the quote, one mirror |
| Two quotes in one thread (`two_quotes`) | 1 detection, source empty, both quoted statuses as mirrors, no source media |
| Sole X status link (`x_status_link`) | 1 detection, source is the chased status, with its date and video |
| Sole Telegram link (`telegram_link`) | 1 detection, source is the link, with the chased date and media |
| Sole YouTube link (`youtube_link`) | 1 detection, source is the link |
| Own-status link, profile link and one third-party status (`self_reference_link`) | 1 detection, source is the third-party status |
| Coordinate in the post, quoted post carries a photo (`quote_coord_in_op`) | 1 detection, source is the quote, its photo as source media |
| Coordinate in the post, quoted post carries a video (`quoted_video`) | 1 detection, source is the quote, its video as source media |
| Own video, coordinate, no link and no quote (`self_video_no_signal`) | 1 detection, source empty, the video as source media |
| Coordinate in the post, source link in the analyst's own reply (`self_reply_geo_then_source`) | 1 detection, source is the reply's link |
| Bare `@ViditBot` reply under the analyst's own thread, coordinate two or more posts up | 1 detection, read from the posts [the climb](#what-acquisition-reads) re-anchors on; `n/a` for the archive, which reads every edge off the export |
| Bare `@ViditBot` reply, coordinate above the climb's ceiling or behind a parent X does not serve | `0`, read cut short (`thread_truncated`); `n/a` for the archive, which reads every edge off the export |
| Self-thread, video in the head, coordinate in the reply (`self_thread`) | 1 detection, source empty, the head video as source media; archive only, `n/a` for the two live entries |
| Parent by another author carries the coordinate | `0`, no coordinate (`coords_missing`); `n/a` for the archive, whose export holds the analyst's own tweets only |
| Retweet, text opening `RT @<handle>:` | `0`, dropped; the archive drops it before detection, the live entries read no coordinate (`coords_missing`) |

The `self_thread` fixture ships export entries rather than syndication bodies, so the two live entries cannot be pointed at it. The same two-post shape reaches them through the one-hop acquisition, which the `self_reply_geo_then_source` row covers.

## `detected`: a partial detection by definition

A machine-produced event starts in the `detected` status and may lack a source, a source file, a source URL, or a location. Which entry produced it is recorded as `via` (`bot`, `paste` or `archive`) on its [`event_detections`](../backend/app/models/event.py) row, stamped once at creation and read-only on the wire as `detected_via`.

A `detected` row is **public on every read surface from the moment it lands**, badged as a machine detection and attributed to the importing account (see the `EventStatus` block in [`event.py`](../backend/app/models/event.py)). Review gates the vouching, not the visibility. The owner either completes the detection and promotes it to `geolocated`, or rejects it, which closes the row (`before_closed_status = 'detected'`) and takes it off the map while keeping it in the located catalog as an audit row. The promotion runs the [evidence floor](api.md#evidence-floor) of a direct submit, so the owner names the kind of every source and supplies a URL for every source, and a detection whose sources carry no file cannot publish until one is added.

### What a detection writes

[`detection.persist_detections`](../backend/app/services/detection.py) turns the `Detection`'s source fields into [sources](api.md#sources) on the row, in the order below. No machine source carries a capture time or a capture position. A footage source is `direct` and of kind `unknown`, with no title: the review names the kind at the form.

| `Detection` field | Becomes |
|---|---|
| `source_url`, its post date, and the source media | One `direct` source holding the footage file and one link with that URL and date. With footage and no `source_url`, the source holds the file and no link: the source is incomplete, and the review adds a link before the detection publishes. With neither, no source |
| Each mirror in `secondary_sources` | One `direct` source of kind `unknown`, with that one link, dated when it is an X status, and no file |
| Each context link in `secondary_sources` | One `context` source of its [host's](#context-hosts) kind and title, with that one link and no file |
| Proof images | `media` rows on the event, inline in the proof body; never a source |

A source the import wrote is no different from one an analyst wrote: the review edits or drops it like any other.

## The bot

The bot adds a delivery and a reply on top of the engine. It reads no grammar of its own, and [`/import#bot`](../frontend/src/app/import/page.tsx) states the same rules for analysts.

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef store fill:#0b5c5b,stroke:#083f3e,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`one delivery, one write only the bot makes, or one gesture`"]:::spec
    l2["`shared with the other entries`"]:::shared
    l3["`the one queue and pipeline both deliveries meet in`"]:::core
    l4[("`what the bot writes`")]:::store
    l1 ~~~ l2 ~~~ l3 ~~~ l4
  end

  subgraph deliveries [Two deliveries, one queue]
    direction LR
    wh["`**/webhooks/x**
    nominal: X posts the mention and the endpoint queues it in the request`"]:::spec
    catch["`**catch_up**
    safety net: the import worker pulls the mentions timeline once a day at 12:00 UTC, from its own cursor`"]:::spec
  end

  cursor[("`**bot_catch_up_cursor**
  the newest mention the last pull read, and when it ran`")]:::store
  enqueue["`**enqueue_mentions, _settled_before_queue**
  drops, with no row, the bot's own posts and a reply under the bot's post whose only tag is X's prefix`"]:::spec
  queue[("`**bot_mentions**
  one row per mention, ON CONFLICT DO NOTHING; the queue and, once done, the ledger: a mention is processed, billed and answered at most once`")]:::store
  drain["`**drain_mentions**
  the import worker claims queued rows, oldest first`"]:::core
  one["`**linked_owner, acquire_thread, the engine**`"]:::core
  engine["`**resolve_threads, persist_detections**`"]:::shared
  request["`**open_request**
  events.submit_request, a requested row over the thread's footage`"]:::spec
  reply["`**compose_reply, compose_request_reply**
  one in-thread reply, linkless and unique, capped per trailing hour in total and per author`"]:::spec

  wh --> enqueue
  catch --> enqueue
  cursor -- "since_id" --> catch
  catch -- "advances after the enqueue commits" --> cursor
  enqueue --> queue
  queue --> drain --> one
  one --> engine --> reply
  engine -- "no coordinate, a source link, footage" --> request --> reply
  drain -- "lands done with its outcome" --> queue
```

The webhook is signature-verified (`/webhooks/x`, see [`routers/webhooks.py`](../backend/app/routers/webhooks.py)) and hands each mention to `enqueue_mentions`, which inserts a `queued` [`bot_mentions`](../backend/app/models/bot_mention.py) row per mention. Both paths insert through `enqueue_mentions` with `ON CONFLICT (mention_post_id) DO NOTHING`, so a mention both paths saw is one row.

`enqueue_mentions` first drops every mention the text alone settles, and writes no row for it: the bot's own posts, and a reply to the bot's own post whose only `@ViditBot` sits in X's reply prefix (see [A reply only inherits its parent's tag](#the-bot)). It logs one count of dropped mentions per batch. A mention whose tag only its parent can settle stays queued.

The catch-up runs inside the always-on [import worker](#archive-import-worker), and only when `X_BOT_BEARER_TOKEN` and `X_BOT_USER_ID` are set. The pull runs once a day at 12:00 UTC (`CATCH_UP_SLOT`). A pull is due when [`bot_catch_up_cursor`](../backend/app/models/bot_mention.py) holds no row, or when its `pulled_at` is earlier than the latest 12:00 UTC: today's from 12:00 UTC on, yesterday's before. The worker keeps the next slot in memory and checks the stored pull when it starts, every hour, and as soon as the clock passes the slot, so the pull starts in the first worker pass after 12:00 UTC, not on the next hourly check. A worker that was down at 12:00 UTC pulls when it comes back, a restart after the day's pull reads nothing, and a pull that failed is retried on the next hourly check. `IMPORT_WORKER_ONCE=1` forces one pull. The pull takes the paid mentions read (see [`x_api.py`](../backend/app/services/x_api.py)) from the cursor's `newest_post_id`, with no overlap, so the catch-up bills each mention once. The cursor advances to the newest mention the pull returned once the enqueue has committed. A pull that fails leaves the cursor in place, and the next pull reads the same mentions again. With no stored cursor, the pull starts one day behind the table's highest `mention_post_id`: the webhook feeds the table too, so a mention it dropped can sit below one it delivered.

While `X_WEBHOOK_ENABLED` is true, a mention the catch-up queues fresh means the webhook missed it, and the worker logs a warning and captures a Sentry message (`webhook gap`). A dropped mention is never queued, so it raises no gap.

The worker drains the queue with `drain_mentions`, oldest first. A claim uses `FOR UPDATE SKIP LOCKED`, sets the row `running`, adds one to `attempt_count` and stamps `processed_at`, so a second worker skips the row. A row that stays `running` for more than an hour (`STALE_RUNNING_AFTER`) is claimed again, since its worker died. A row claimed after its third attempt, or whose `payload` is malformed, lands `failed` and is never retried. A pipeline exception lands the row `done` with the outcome `failed`, captured to Sentry. Any other exception puts the row back to `queued` and propagates, so the worker backs off. Each drain that processed mentions writes one summary line to the log, with the count of each outcome.

A row that lands `done` carries its `outcome` whatever the result, and the worker clears its `payload`, so the table is the ledger the reply caps read. A mention is processed once: whichever path queues it first owns the row, and the other inserts nothing. A row with the outcome `failed` retries only when an operator deletes it. A mention from a handle with no [linked account](#the-contract) is ledgered `no_account` and produces nothing: no user row, no detection, no reply; the tag itself is the consent for sync. A mention that opened a request is ledgered `requested`, one that landed on a row the analyst already holds is ledgered `skipped`, and one whose tag its author never typed is ledgered `inherited`. When syndication refuses the tagged post outright, because it is deleted, protected, age-restricted or withheld, the mention lands `no_detection` and the failure reply names the restriction.

**A reply only inherits its parent's tag.** X opens a reply with the parent's author and the parent's mentions minus the replier, so an analyst answering a colleague whose post tagged the bot mentions the bot without typing a character. A mention counts as a tag only where its author typed it. On a post that is not a reply, every `@ViditBot` is typed. On a reply, one sitting past that leading run of mentions is typed, which is every analyst who writes their sentence and tags after it, the dot-mention `.@ViditBot` included, since the period is a character X never writes into a prefix. A reply to the bot's own post whose only `@ViditBot` sits inside the run inherited it from the bot's post, so it never enters the queue. Any other reply whose only `@ViditBot` sits inside the run is settled by its parent, read once through syndication: a parent that mentions the bot is where the tag came from, so the bot acquires nothing, answers nothing and ledgers the mention `inherited`. A parent that mentions the bot nowhere leaves the tag typed, which is what keeps the bare `@ViditBot` under the analyst's own coordinate post, and [the climb](#what-acquisition-reads) it opens, working. A parent syndication will not serve reads as inherited as well, since silence beats a refusal on a thread the tag may never have been meant for. The rule holds inside the analyst's own thread: a follow-up under a post they already tagged inherits that tag, and a re-tag they mean is typed after the prefix. The parent read is the rule's only cost, one free syndication call, spent only where the text cannot settle it.

**A coordinate-less mirror post opens a request.** An analyst who re-uploads someone else's footage and links the original has posted everything a request needs except the geolocation, which is what a request asks for. The bot reads that off the same resolution the detections come from ([`resolve.RequestDraft`](../backend/app/services/tweet_ingest/resolve.py)) and writes it through [`detection.open_request`](../backend/app/services/detection.py), which calls `events.submit_request`, the function a person's request goes through: the row is owned by and credited to the analyst, stamped `requested_at`, carrying one `direct` source that holds the post it points at as its link and the thread's footage as its file, staged through the same upload a person's file takes, plus one source per mirror and per context link, with no coordinate. Six conditions hold together, and any one of them failing opens no request: the tagged post carries a usable id, the chase for the source did not fail transiently, the thread resolves a source, no quoted post carries a coordinate, the thread carries footage, and the title is not empty. The source's host decides what gets fetched, never whether a request opens: an X status and a public `t.me` post are chased, so their own clip and post date fill the row, and every other host is stored as the post wrote it with no date, which makes the analyst's own upload the only footage such a thread can offer. One of the six names itself back, as the `request_not_possible` the ❌ reply carries: the post points at a source and carries no footage to store. The other five leave the mention at `coords_missing`, and so does a post that declared no source at all, since a re-tag, a rewrite or a link is what answers each of those and none of them is a request the bot refused to open. A coordinate anywhere in the thread, own post or quoted post, is a geolocation, never a request. A coordinate-less thread whose read was [truncated](#what-acquisition-reads) opens no request either, since the coordinate may sit in a post the read never reached; the mention earns `thread_truncated`. The row also carries the [`event_detections`](../backend/app/models/event.py) row a detection carries, its `via` reading `bot`. What a re-tag does then depends on what it carries: a coordinate-less re-tag, of the same post or of a repost of it, lands on the row and moves nothing, so the bot stays silent; a tag carrying the coordinate the analyst has since worked out is a geolocation, so it takes the detections' path and lands a `detected` row beside the open request, which stays its owner's to withdraw. A soft-deleted row never matches: a takedown must not fence the owner off from mirroring that footage again.

The footage is the draft's ordered candidates, the source's media first and the analyst's own video behind it, and the first that fetches fills the slot. A source whose chase could not be read at all is refused rather than drafted, so the next tag retries it; a source whose chase answered with nothing to take is drafted anyway, the analyst's own copy filling the footage slot, so the row lands with footage and the reply carries no `source_fetch_failed`. A clip the evidence intake refuses earns the ❌ reply naming `footage_unusable`, never the one naming a missing coordinate.

A bot-opened request is the analyst's own from the moment it lands: it sits with their other open requests on their profile, where they edit it in place (`PUT /events/{id}/request`, see [OpenAPI contract](api.md#openapi-contract)) or withdraw it, on the same terms as one they opened by hand.

Only the bot opens requests. The paste and the archive never ask the engine for the second exit, so a coordinate-less post is a plain refusal on both and an export never holds a draft it would throw away.

**Response model.** The in-thread reply is the only gesture the bot makes: no like, no retweet. Replies are capped per trailing hour, in total and per author, and a reply weighs at most 280 characters in X's units (`bot.py`). The caps default to 40 per hour and 10 per author, and `BOT_MAX_REPLIES_PER_HOUR` and `BOT_MAX_REPLIES_PER_AUTHOR_PER_HOUR` set them per deployment, so you raise them for a traffic spike without a code change. The caps are seeded from the ledger, so they hold across drain passes and worker restarts. Past a cap the detection still lands, since detecting is unbilled, and only the reply is skipped and logged.

| Moment | Gesture | Condition |
|---|---|---|
| Detections created | In-thread reply, opening ✅: the detection count, a bare event ref, one ⚠ line per [warning](#warnings), in one fixed order | Always (budget permitting) |
| No detection created, an open one overwritten | The same ✅ reply, reading *updated* rather than *saved* and naming the detection it landed on | Always (budget permitting). A tag on a post the analyst edited since importing it is an answered tag, ledgered `updated` |
| No coordinate, on a footage-carrying thread that names a source | The same ✅ reply, naming a request rather than a detection | Always (budget permitting), when the author is linked and holds no row for that post or that source, a soft-deleted one aside |
| Nothing created | The same shape with an ❌ header and one ⚠ line naming the [refusal](#warnings); no recited lesson and no fix recipe (the guide lives behind the bio link) | Author linked AND the tagged tweet is not itself a reply to the bot (the loop guard: a courtesy answer to the bot's own reply auto-mentions it and must not earn another reply, forever) |
| Nothing created because the write path raised on every detection | The same ❌ reply, its ⚠ line stating that the case is unexpected and naming the admin contact | The same two conditions |
| A reply that only inherits the tag from its parent | Nothing | The tag sits inside the run of mentions X wrote and the parent mentions the bot, or cannot be read: not a tag, so nothing is acquired and the mention is ledgered `inherited` |
| Anything else | Nothing | A tag that matched a row and moved nothing on it (`skipped`), plus `no_account` and every unlinked author, stay fully silent |

Re-tagging repairs no warning, since it lands on the existing idempotency key and deduplicates; review does. Reply text is **linkless**, since X bills a link-carrying post about 13 times a plain one, so the clickable link lives in the bot bio. Every reply is **unique per mention**, using the success reference and a short mention tail on failures, since X refuses a tweet identical to a recent one (403 duplicate content); that 403 is logged without paging anyone.

Deployment, the webhook runbook and the CRC operator notes: see [`engineering.md`](engineering.md#scheduler-services) and [`engineering.md`](engineering.md#x-webhook-operations).

## The pasted-tweet import

An analyst pastes a post URL into the submit form and `POST /events/import-from-tweet` creates the detections the post carries, one per coordinate, owned by the analyst. The response returns the created, updated and skipped ids plus the [warnings](#warnings) review has to answer; the browser opens the first created detection when the run raised no warning, and otherwise stays on the page and states what it raised ([OpenAPI contract](api.md#openapi-contract)). A run that only skipped reads *Already imported*: the browser reads the first skipped row and links it where its state reads ([Submit](design.md#forms)).

**Own posts only.** The post's author must resolve to the caller's own [linked account](#the-contract); anything else answers `not_your_post`, and a third party's footage goes through the plain submit form as a source. The check runs on the pasted post alone, before the rest of the hop, so neither the parent hop nor the chase spends the shared syndication budget on a post that is not the caller's. A post X serves to nobody answers `post_unreadable`.

## Archive formats

An X "Download your data" export exposes the analyst's own reply edges and inline media, which syndication alone does not carry.

| What the export adds | How the backfill reads it |
|---|---|
| Self-threads | Reply chains stitched back through the reply-to edges, ordered by `created_at`, then by tweet ID ascending. The export holds only the analyst's own tweets, so every stitched record already shares the analyst's authorship, and a self-thread's combined text reads exactly as a single tweet's. An export stores timestamps at second precision and lists tweets newest first, so when a reply is posted in the same second as its parent the ID settles which one is the head: snowflake IDs are chronological at millisecond precision. The head anchors provenance, the title and the event date. |
| Quotes of the analyst's own tweets | An in-archive join, so it runs whether or not chasing is enabled. |
| Third-party quotes and status links | [The chase](#the-chase) over the stitched thread, when chasing is enabled. With the chase off (the pure-disk read), the link is still the source, stored link-only. |
| Photos and videos | Each media entry names the file the export wrote under `tweets_media/`, and video capture takes the highest-bitrate mp4 variant the export saved. |

## Archive import worker

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef store fill:#0b5c5b,stroke:#083f3e,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`archive-specific`"]:::spec
    l2["`shared with the other entries`"]:::shared
    l3["`a gate that stops the job`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  strip["`**the browser strip**
  the export cut down to the allowlist before anything leaves the machine`"]:::spec
  presign["`**POST /events/import-archive/presign**
  key archive-imports/&lt;user_id&gt;/&lt;uuid&gt;.zip, the owner id binding it to the caller; application/zip, size guard, 15 minutes`"]:::spec
  s3[("`**staging bucket**
  the browser POSTs the zip itself, never through the API`")]:::store
  job["`**POST /events/import-archive**
  HEAD-verifies the staged object, inserts an archive_import_jobs row`"]:::spec
  claim["`**claim_next**
  FOR UPDATE SKIP LOCKED, heartbeat every 5 minutes, stale after 30, failed after 3 attempts`"]:::spec
  gate["`**the owner gate**
  live, active, linked handle, checked before the download`"]:::core
  extract["`**archive_zip**
  hardened extract: 4 GB staged, 8 GB uncompressed, 200 MB per file`"]:::core
  read["`**read_tweets, stitch**
  retweets dropped, self-threads stitched, in-archive quote join`"]:::spec
  engine["`**resolve_threads, persist_detections**`"]:::shared
  mail["`**archive_import_complete_email**
  counts and warning counts, or a retry-safe failure notice`"]:::spec

  strip --> presign --> s3 --> job --> claim --> gate --> extract --> read --> engine --> mail
```

The archive-level numbers in [`archive_zip.py`](../backend/app/services/tweet_ingest/archive_zip.py) are guards, not policy; the product limits are the per-media caps.

| Guard | Value | Enforced by |
|---|---|---|
| Staged zip | 4 GB, under S3's 5 GB single-part POST ceiling | The browser strip, the POST policy, the enqueue HEAD check, and again at claim time |
| Uncompressed archive | 8 GB total, 200 MB per file | The extract, an anti-zip-bomb guard sized to never bind a legitimate export |
| Per-media | `MAX_IMAGE_SIZE`, `MAX_VIDEO_SIZE` | Persistence (see [the contract](#the-contract)) |

The zip never crosses the API, so the archive limit is not an HTTP body cap, and a request-size cap on a proxy in front of the API does not limit it. The dev upload endpoint stands in for S3 against local storage, using the same form shape.

**The job row.** [`archive_jobs.py`](../backend/app/services/archive_jobs.py) claims the oldest runnable row, the pattern the bot's [`bot_mentions`](../backend/app/models/bot_mention.py) queue drains with too, and re-checks the staged object's size, since the presign window outlives the enqueue. The terminal states are `done`, with assemble counts stamped, and `failed`, with a terse `error`; both delete the staged object, and the bucket's versioning keeps a noncurrent copy until the lifecycle rule expires it (see [`engineering.md`](engineering.md#deployment)). A job whose owner was soft-deleted, deactivated or left without a handle lands `failed`, so a suspended account accrues no detections, and so does a malformed upload, which the browser strip catches first and the worker validates last. `started_at` doubles as the liveness heartbeat, so a long import never crosses the stale window while it is alive and a reclaim never races a still-running first run, for example two worker instances overlapping during a rolling deploy. A reclaimed run duplicates nothing, because [re-import](#re-import) matching holds every row the first pass wrote.

**Email and runner.** The job typically finishes after the analyst has navigated away, so the outcome arrives by email: the counts (created, updated, skipped, failed) are disjoint buckets, and the warning counts cut across the created and updated ones, under a "what to look at first" heading above a link to the detections queue. The upload page also polls `GET /events/import-archive/{job_id}` while it stays open. During the browser strip and the upload, the page asks the browser to confirm before the analyst leaves, since closing it then discards the archive before any job exists; once the enqueue returns, leaving is safe. The worker polls forever, with a 5-second idle sleep and one fresh session per pass, and each pass also drains the bot's [`bot_mentions`](../backend/app/models/bot_mention.py) queue. In its first pass, in one pass every hour, and in the first pass after 12:00 UTC, the worker runs the [bot catch-up](#the-bot) before the drains, when the bot is configured and no pull has run since the latest 12:00 UTC. `IMPORT_WORKER_ONCE=1` runs a single pass over the queues with a forced catch-up, by hand or as a cron fallback. Deployment: see [`engineering.md`](engineering.md#scheduler-services).

### Re-import

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef store fill:#0b5c5b,stroke:#083f3e,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`what the pass reports back`"]:::spec
    l2["`a step`"]:::shared
    l3["`the decisive rule`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  detection["`**Detection**
  one coordinate, from the engine`"]:::shared
  match["`**_disposition**
  the owner's own rows, matched on the thread's post ids or on a source URL, plus the coordinate`"]:::core
  matrix["`**_row_disposition**
  a detection at version 0 updates in place; a row past version 0, closed, withheld or deleted is left alone`"]:::core
  fetch["`**fetch_media**
  three attempts, per-media caps, photos re-encoded`"]:::shared
  write["`**_persist_one / _upsert_one**
  one transaction per detection, every field compared before it is written`"]:::shared
  rows[("`**events**
  detected rows`")]:::store
  skip["`**skipped**
  the row it protected, or a write that moved nothing`"]:::spec
  warn["`**_write_warnings**
  footage, date and duplicate-media warnings, per written row`"]:::spec

  detection --> match --> matrix
  matrix -- "no match, or detected" --> fetch --> write --> rows
  matrix -- "protected row" --> skip
  write --> skip
  write --> warn
```

The coordinate compares to six decimal places, the rounding the extraction dedups on. The source URL leg collapses the delete-and-repost shape: two provenance posts declaring the same footage at the same coordinate are one detection.

The source URL leg matches a row when any link of any of its sources equals the detection's `source_url`, and it reads the version history as well as the live sources. The owner of a published row can correct its [sources](api.md#sources), and the version that edit files is what still carries the URL the row was imported under, so a re-import of the original post matches the row it already produced instead of creating a second one beside it. A [redacted](api.md#concurrency-and-versioning) version carries no URL, so it matches nothing.

The provenance leg is the thread's post IDs, not a URL and not the anchor alone. Not a URL, because one post spells the same URL several ways (`x.com` or `twitter.com`, the handle in any case, the handle-less `/i/web/status/` form), which would split one geolocation across two detections; `from_url` stays as the display value, written from the ID at the engine's exit. Not the anchor alone, because the entries anchor differently on one thread: in a 3-post self-thread A→B→C carrying the coordinate in C, the archive anchors on A while a bot tag or a paste on C reads [one hop](#the-contract) and anchors on B. Each row therefore stores every post ID of the thread it was read from (`event_detections.thread_post_ids`), and a detection matches when the incoming thread's IDs intersect a stored set; a row carrying none matches on its anchor ID alone.

[`detection._row_disposition`](../backend/app/services/detection.py) holds the matrix, and each row states why:

| Matched row | Outcome |
|---|---|
| Soft-deleted (`deleted_at`) | Skipped. An admin removal stands; a re-import never brings the event back. |
| Withheld (`hidden_at`) | Skipped, whatever its status. A takedown freezes the row for its owner too. |
| Past version 0 (`version_no` above 0) | Skipped, whatever its status. A person saved a version of the row: publishing files the detection as version 0 and the row becomes version 1, so a machine never overwrites published work, a retraction included. |
| `detected`, at version 0 | Updated in place. |
| `closed` | Skipped, whichever state it left. A rejected detection stays rejected, so nobody rejects the same post twice, and a withdrawn request is not the import's to reopen. |
| No match | A new `detected` row. |

**What an update rewrites.** The row keeps its id, its owner, its `created_at` and `detected_at` stamps, its `event_detections` row (`from_post_id`, `from_url`, `thread_post_ids` and `via`) and its place in the detections queue, so a bot tag landing on a detection the archive created updates it and still reads `archive`. The import overwrites what it owns: the title, the coordinate, the event date, the sources (the declared one with its post date, one per mirror and one per context link), the `post_at` of its `event_detections` row, the proof, and the media. A source list whose links, post dates, levels, kinds or titles moved is rebuilt whole, the footage file carried onto the new declared source. A person's only edit of a detection is its publish, which files the row as version 0 and moves it to version 1, so a row the import may still write carries no analyst work to lose.

**A protected row counts as `skipped`.** A re-run of an export, a paste or a bot re-tag that matches a row past version 0 writes nothing onto it and reports the row `skipped`, as for any protected row; the bot ledgers that mention `skipped` and stays silent. A bot re-tag of a post that opened a request lands on the open request and moves nothing.

**A short fetch keeps the stored media.** A media the fetch cannot turn into bytes leaves the resolution short of what the post declares, which reads exactly like a post whose media is gone, so the row's media stays as it stands; the other fields still update, and a pass that moves nothing else counts the row `skipped`. Media compares by `Media.sha256`, so re-running the same export leaves `updated_at` where it was and creates no storage objects.

## See also

- [`api.md`](api.md#openapi-contract) for the OpenAPI contract of `import-from-tweet` and `import-archive`.
- [`data-model.md`](data-model.md#models-and-database-invariants) and [`models/event.py`](../backend/app/models/event.py) for the `events` table columns and CHECK constraints.
- [`engineering.md`](engineering.md#scheduler-services) for the `worker` role the bot and the import worker run as, and [`engineering.md`](engineering.md#x-webhook-operations) for the webhook runbook.
- [`archival.md`](archival.md) for the archived copies an analyst records against a source's links.
