# Changelog

What shipped in each release, newest first. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

### Added

- OSA 0.4.0 exchange adds standalone source export (`GET /sources/{id}/osa` in JSON or `.osa.zip`), compact source export menus on source cards, and standalone source import via `POST /osa/import`.
- OSA 0.3.0 export menus (`.osa.json` and `.osa.zip`) appear on event pages, case pages, search selections, the map, and the feed, and `/submit?mode=osa` uploads `.osa.json` and `.osa.zip` files with optional conflict tagging, import summaries, and validation errors.
- Event, source, and case pages display populated OSA 0.3.0 fields (confidence, radius, footprint and proof-point map overlays, additional dates, topics, licenses, origin, publisher, withdrawal notices, and collected case sources) and edit them behind optional disclosures.
- OSA 0.3.0 exchange endpoints export single events (`GET /events/{id}/osa`), filtered event sets (`GET /events/osa`), and cases (`GET /cases/{id}/osa`) as `.osa.json` or `.osa.zip`, and import OSA 0.3.0 JSON or ZIP payloads via `POST /osa/import` using a session cookie or a Bearer API token.
- Cases carry OSA 0.3.0 metadata (`topics`, `license`, `origin`, `withdrawn`, `osa_id`), direct `case_tags` and `case_conflicts` links, and ordered collected sources via `POST /cases/{id}/sources` and `DELETE /cases/{id}/sources/{source_id}` with orphan-source cleanup.
- Events store OSA 0.3.0 location metadata (`location_confidence`, `location_radius_m`, `location_footprint`), `times` synced with `occurred_date`/`occurred_time`, `proof_points` synced with `capture_position`, `topics`, `license`, `origin`, `withdrawn`, and `osa_id`.
- `POST /uploads` and every media read carry `original_sha256` (the pre-strip digest when intake re-encoded the file) and `mime`; media reads also carry optional `credit` and `license`, writable on source and proof media.
- `GET /conflicts/suggested` returns your most used conflicts, filled with the platform's, and the event forms offer the top three as one-click pills under the conflict search.
- `/profile/{username}/detections` opens the active detection directly in the edit form beside a persistent queue rail on wide screens (with a compact bar and queue sheet on narrow screens) and syncs the selected detection in `?id=`; `/profile/{username}/detections/review` redirects there.
- `GET /users/{username}/followers` and `GET /users/{username}/following` return cursor-paged lists of live accounts, and clicking the follower or following counts on a profile opens a dialog with both lists.
- Settings mints personal API tokens, each shown once, and lists and revokes them; an API client sends one as `Authorization: Bearer` on the explicit API token allowlist (identity, event and case reads/writes, uploads, OSA exchange, taxonomy, and search, with no delete routes).
- The admin console runs the maintenance jobs (reap reset tokens, reap pending registrations, send completion digests) and lists their counts, redacts one filed version of an event, and hides or restores a collection by ID or link.
- `GET /events` takes `sort=occurred`: newest event date first, undated events last.
- `GET /auth/me` carries `is_admin` and `x_handle`, and `GET /users/{username}` carries the analyst's `organizations`.

### Changed

- Case pages expose the shared Share copy control in the top-right action bar.
- Approval lists, organization member lists, and admin invite code listings carry server-computed action eligibility flags, and OpenAPI specifies typed schemas for event snapshots, map points, and external links.
- CI checks static types on operator scripts alongside backend app code, enforces acyclic backend layering and frontend import boundaries, and runs dead-code and palette coverage checks inside the frontend lint job.
- OSA exchange upgrades to OSA 0.5.0 (removing `withdrawn`) and moves passive OSA metadata out of dedicated SQL tables and REST payloads into `osa_extensions` JSONB while preserving lossless OSA round-trips.
- Profile Cases sections place **See all** in the top-right header row beside the heading whenever at least one case is listed, matching Recent submissions, and modal dialogs share a neutral `<Dialog>` shell with a standard header and icon close button.
- Event, source, and case forms omit manual OSA metadata editors while keeping read-only display of populated OSA fields and preserving server-stored OSA values on edit.
- Breaking: sources link to events via `event_sources` with `role` and nullable OSA `capture_device` (replacing `level` and `kind`), accept media-only evidence and OSA metadata, store `posted_at_precision` and `archive_provider` on links, and rename filters and stats.
- External link icons on analyst profiles and organization pages sit in a row under the identity metadata line instead of the top-right header action bar.
- Breaking: collections are renamed to cases across the API, schemas, database and web app (`/cases`, `/events/{id}/cases`, `/users/{username}/cases`, `/admin/cases/{id}/moderation`, `type=case`, `kind=case`); `/collections` web URLs redirect permanently (301) to `/cases`.
- Breaking: `POST /events`, `POST /events/requests`, `PUT /events/{event_id}/request` and `POST /events/{event_id}/versions` take `application/json` bodies instead of multipart forms, and proof images stage through `POST /uploads` with `purpose=proof` and are cited by `storage_url` in `proof`.
- Breaking: `POST /events/{id}/report`, `POST /collections/{id}/report` and `POST /sites/{id}/report` become `POST /reports`, whose body names `kind` and `target_id`.
- Breaking: `PATCH /admin/users/{id}/x-handle` and `PATCH /admin/users/{id}/invite-minting` become `PATCH /admin/users/{id}` with a partial body of `x_handle` and `invite_minting`.
- Breaking: `POST /organizations/{slug}/invite/accept` and `/invite/decline` become `/invites/accept` and `/invites/decline`.
- Breaking: `POST /events/{id}/request` becomes `PUT /events/{id}/request`.
- Breaking: `GET /users/{username}/collections` pages by `limit` and `cursor` with a `Link` header and answers a bare array, instead of `page`, `per_page` and an envelope.
- Breaking: `GET /events/{id}/collections` and `POST /uploads` answer a bare array instead of `{items}`.
- Breaking: `AdminEventDeleteResponse` returns `event_id`, `AdminUserDeleteResponse` returns `cascaded_events`, the admin log names events as events, and the path parameters are `{event_id}` and `{invite_code_id}`.
- A pull request adds its changelog entry without the PR link; `scripts/changelog.py release` adds every link when a release is cut.
- A new API response field needs no entry in the backend dead-code allowlist: the dead-code check skips the Pydantic schemas.
- A serial backend test run works on its own copy of the migrated test database instead of the database `DATABASE_URL` names, and every test run drops the copies it made when it ends ([#888](https://github.com/vidithq/vidit/pull/888)).
- A share card draws a picture only from the media host set in `NEXT_PUBLIC_MEDIA_HOST`, or from the API's own origin; an instance that leaves the variable unset and serves media from another host shows the monogram instead ([#885](https://github.com/vidithq/vidit/pull/885)).

### Removed

- Breaking: `POST /events/batch-complete` and `DELETE /admin/collections/{id}` are gone; hide a collection with `PATCH /admin/collections/{id}/moderation`.
- Breaking: `GET /events/{id}/site-suggestions` is gone; call `GET /sites/suggestions` with the event's `lat` and `lng`.
- Breaking: `GET /admin/me` and `GET /users/me/x-handle` are gone; read `is_admin` and `x_handle` on `GET /auth/me`.
- Breaking: `GET /users/{username}/events` is gone; call `GET /events?author={username}&status=geolocated&sort=occurred`.
- Breaking: `UserProfile.geolocations_count` is gone; read `geolocated_count` on `GET /users/{username}/stats`.

### Fixed

- Multi-minute archive import jobs run on an isolated worker thread so notification deliveries and bot mentions never stall behind large archive backfills.
- The background worker automatically reaps expired password reset tokens and unconfirmed pending registrations at startup and every hour.
- OSA updates and imports clean up unreferenced media reliably and share unified row locking and error handling across endpoints.
- The models declare every database index, so a generated migration no longer proposes dropping the search, map and partial indexes, and CI fails when the models and the migrated schema differ ([#884](https://github.com/vidithq/vidit/pull/884)).
- `docs/design.md` holds only the design decisions the code does not state, at under a quarter of its former size, and CI fails a pull request that takes it past its byte budget ([#886](https://github.com/vidithq/vidit/pull/886)).

## v0.8.3, 2026-11-24

### Added

- The OpenAPI spec lists every error code in the `ErrorCode` schema and the typed error body as `CodedErrorResponse` ([#835](https://github.com/vidithq/vidit/pull/835)).

### Changed

- The landing headline and the default link preview read "An open archive of conflict geolocations", and the preview subhead matches the landing paragraph ([#862](https://github.com/vidithq/vidit/pull/862)).
- A new username holds only ASCII letters, digits, underscores and hyphens, so the author filter reaches every new account; the registration form states the rule and refuses another character before it submits ([#858](https://github.com/vidithq/vidit/pull/858)).
- The admin event routes answer an unknown event with the error code `event_not_found`, the code every other route uses, instead of `geolocation_not_found` ([#835](https://github.com/vidithq/vidit/pull/835)).
- A request body over the size cap answers 413 with the typed body, code `upload_too_large` and the same message, instead of a plain string `detail` ([#835](https://github.com/vidithq/vidit/pull/835)).
- The OpenAPI spec lists the values of `view` on `GET /events` and `readiness` on `GET /events/detections`; an unknown value still answers 422, now with the standard validation body that names the parameter ([#835](https://github.com/vidithq/vidit/pull/835)).
- An event's tags and a source's tags read in alphabetical order on every page and in the API, instead of the order they were added ([#836](https://github.com/vidithq/vidit/pull/836)).
- The bot reads its mentions once a day at 12:00 UTC from where its last read stopped, so each mention is read once and a worker restart reads none; the bot's own posts, and replies under them that only inherit the tag, no longer enter the queue ([#830](https://github.com/vidithq/vidit/pull/830)).
- An analyst's profile and an organization's page fill the full page width on a wide screen, and the profile's Insights card shows the source origin bar and the event dates grid side by side ([#856](https://github.com/vidithq/vidit/pull/856)).
- The Discord links in the sidebar, the beta banner and the About page open the new invite ([#846](https://github.com/vidithq/vidit/pull/846)).

### Removed

- `/profile` and `/geolocations/new` no longer resolve: open your profile from the sidebar, and submit from `/submit` ([#835](https://github.com/vidithq/vidit/pull/835)).

### Fixed

- Pressing Enter in the link popover of a collection description or an event's proof adds the link instead of submitting the whole form ([#864](https://github.com/vidithq/vidit/pull/864)).
- A reader west of UTC sees an event's date on its own day, not the day before, and every date on the site reads the same for every reader ([#835](https://github.com/vidithq/vidit/pull/835)).
- The **New collection** button in the **Add to collection** popovers shows one icon instead of two ([#835](https://github.com/vidithq/vidit/pull/835)).
- The API reference lists the 30/hour limit on `POST /admin/users/{id}/restore` and counts `POST /collections/collectable-events` in the per-user read quota, and CI fails when the rate-limit tables and the code disagree ([#835](https://github.com/vidithq/vidit/pull/835)).
- When the browser blocks site data, reading or changing the help tooltip, theme or accent choice no longer throws an error; the choice lasts for the visit ([#835](https://github.com/vidithq/vidit/pull/835)).

## v0.8.2, 2026-10-30

### Fixed

- While a GIF splits into its frames, the proof image block or the source file slot that picked it shows *Splitting villaggio.gif into 3 frames…*, then says how many images it became ([#819](https://github.com/vidithq/vidit/pull/819)).

## v0.8.1, 2026-10-29

### Added

- `GET /feed` takes the date, media, author and location guess filters, `GET /search` takes `has_coords` and `GET /events` takes `media`; `GET /search/dates` and `GET /feed/dates` count the matching events per day ([#813](https://github.com/vidithq/vidit/pull/813)).
- `GET /sites`, an event's site links and the site suggestions carry each site's picture in `media`, the image of its first source in source order that is not graphic; a site search hit carries the same picture ([#813](https://github.com/vidithq/vidit/pull/813)).
- `GET /search/sections` returns the top hits of each kind in one request, each section the first page of that kind's list with its cursor ([#813](https://github.com/vidithq/vidit/pull/813)).
- Search finds sites by their name or by the title or note of one of their sources, and the search page's Show field picks every kind: Requested, Detected, Geolocated, Sites, Collections, Analysts and Organizations ([#807](https://github.com/vidithq/vidit/pull/807)).
- On the event forms, each source carries Move earlier and Move later, and readers see the sources in the order the author set ([#804](https://github.com/vidithq/vidit/pull/804)).
- An admin can restore a soft-deleted account from the onboarding table: the account and the events its soft delete hid come back ([#793](https://github.com/vidithq/vidit/pull/793)).
- On the search page, a typed coordinate pair offers to open that point on the map, and on All a query that names an analyst or an organization exactly puts a link to their page right under the search field ([#791](https://github.com/vidithq/vidit/pull/791)).
- When a search finds nothing, the search page suggests the closest spelling that finds results, such as *Khan Yunis* for *Khan Younis* or a handle missing a letter ([#790](https://github.com/vidithq/vidit/pull/790)).
- A map control beside the zoom buttons picks the basemap: Auto, which follows the theme, Dark, Light, Streets or Terrain; the browser keeps the choice ([#709](https://github.com/vidithq/vidit/pull/709)).
- On the Dark and Light basemaps, the same control sets the label language (Latin, local or both), the label density, and whether region borders and roads show ([#709](https://github.com/vidithq/vidit/pull/709)).
- The basemap control turns building footprints on or off on the Dark and Light basemaps ([#709](https://github.com/vidithq/vidit/pull/709)).
- The Dark and Light basemaps can highlight military areas and airports, with their runways, from zoom 10; the highlight is off by default and the basemap control turns it on ([#709](https://github.com/vidithq/vidit/pull/709)).
- A coordinate grid overlay, off by default, draws latitude and longitude lines with their labels on every basemap, finer as you zoom in ([#709](https://github.com/vidithq/vidit/pull/709)).
- The Dark and Light basemaps draw disputed country borders dashed, and the basemap control can draw them solid ([#709](https://github.com/vidithq/vidit/pull/709)).
- A Relief switch on the Dark and Light basemaps shades hills and mountains from open elevation data; it is off by default ([#709](https://github.com/vidithq/vidit/pull/709)).
- A Satellite basemap draws the cloud-free Sentinel-2 mosaic of 2016 by EOX ([#709](https://github.com/vidithq/vidit/pull/709)).
- Two map overlays, off by default, show NASA data of the day before on every basemap: true-colour satellite imagery and fire detections ([#709](https://github.com/vidithq/vidit/pull/709)).
- An instance can serve the basemap tiles, icons and relief from its own S3-compatible bucket: the backend's `update-map` command copies them there on a schedule, and `NEXT_PUBLIC_MAP_ASSETS_URL` points the map at them ([#709](https://github.com/vidithq/vidit/pull/709)).
- You can attach a GIF as a source file or a proof image: each of its frames is stored as a PNG image of its own, up to 6 frames; a longer GIF is refused with a request for a video or fewer frames ([#744](https://github.com/vidithq/vidit/pull/744)).
- Type a latitude and a longitude, or paste a Google Maps link, to centre the map there: from a map control beside the basemap control on the map, and above the contour map of the site forms; a pair out of bounds says why ([#748](https://github.com/vidithq/vidit/pull/748)).
- The tag field of the event and source forms suggests your most used tags, or the platform's, in one line of one-click chips under the search; `GET /tags/suggested` lists them ([#725](https://github.com/vidithq/vidit/pull/742)).
- When a detection's proof holds the footage its source lacks, the edit form copies that proof image into the empty source file slot in one click; `POST /uploads/from-proof` stages the copy ([#746](https://github.com/vidithq/vidit/pull/746)).
- A pulsing dot above the basemap control shows while the daily satellite imagery or the fire detections are still loading, including after you move the map ([#758](https://github.com/vidithq/vidit/pull/761)).
- In the basemap control, a `?` beside each basemap, label setting, layer and overlay says what it shows and links to the source of its data or tiles ([#757](https://github.com/vidithq/vidit/pull/757)).
- When the basemap's tile server does not respond, offline or with one provider down, a line over the map says so instead of leaving it blank ([#792](https://github.com/vidithq/vidit/pull/792)).
- Saving a site edit asks for an optional version note, like an event edit, and the site's history shows it ([#800](https://github.com/vidithq/vidit/pull/800)).

### Changed

- `/palette` shows High level and Low level primitives from the import graph, the filter panel as one demo, and its check fails on a missing entry, a wrong tier or a primitive only one component uses ([#814](https://github.com/vidithq/vidit/pull/814)).
- `docs/design.md` names one primitive per job (show an item, pick from a vocabulary, enter a date, remove, delete, show an error...), and lint fails on a raw `<select>`, `<textarea>` or date input, `confirm()` or a retired primitive ([#814](https://github.com/vidithq/vidit/pull/814)).
- `/palette` lists the shared components by category, one file each, with a table of contents and a filter by name; each entry shows its live demos only, and `docs/design.md` holds the details ([#814](https://github.com/vidithq/vidit/pull/814)).
- On the event and site forms, the coordinates field sits under the map, the title fields drop their character counter, and the suggested tags show as many as fit on two lines with no Show more ([#814](https://github.com/vidithq/vidit/pull/814)).
- The Filters header and the phone's filter bar show how many results match, such as *284 results*, on the map, search, the feed and the Requests board; `GET /search/dates` and `GET /feed/dates` return that `total` ([#814](https://github.com/vidithq/vidit/pull/814)).
- A removal uses the cross and acts at once; a deletion or a revocation uses the trash and confirms in place: revoking an invite code shows the trash instead of a ban sign ([#814](https://github.com/vidithq/vidit/pull/814)).
- `GET /feed` and `GET /feed/dates` take the Show filter as `status` (`geolocated`, `requested`, `detected`), the same parameter and values as `GET /search` and `GET /events`, and no longer accept `kind` ([#814](https://github.com/vidithq/vidit/pull/814)).
- The Requests board keeps its filters in the page URL, like the map, search and the feed ([#814](https://github.com/vidithq/vidit/pull/814)).
- Every field that picks from a list, in the filter panel and on the forms (kinds, levels, reasons, effects, conflicts, tags), lists its options on focus, closes after a pick and shows the picks as removable pills ([#814](https://github.com/vidithq/vidit/pull/814)).
- Every field that finds an event, a site, a collection, an analyst or an organization lists its matches the same way, and Find a collection now runs the collection's own action on a pick ([#814](https://github.com/vidithq/vidit/pull/814)).
- One filter panel serves the map, search, the feed and the Requests board: collapsible groups What, When (the Event date and Added timelines), Source, Where and Who; Conflict, Tags and accounts search in their line; a phone opens it in a sheet ([#813](https://github.com/vidithq/vidit/pull/813)).
- Search, the feed and the Requests board show the filter panel under the map's Filters header, open by default and closed on the map; each surface remembers your choice, and the map header drops its point count ([#813](https://github.com/vidithq/vidit/pull/813)).
- The feed keeps its filters in the URL, and its Following choice is a switch in the filter panel; search lists an analyst or an organization the query names once, first in its section ([#813](https://github.com/vidithq/vidit/pull/813)).
- Every list shows an event, a request, a site or a collection one way, as a compact row, a list row or a feed card: its picture or its kind's icon, the title, a line with the kind, date, analyst and place, then its state ([#813](https://github.com/vidithq/vidit/pull/813)).
- Breaking: `GET /search` returns one ranked list, `hits`, with one `cursor` that pages it, in place of five groups with their totals; `type` repeats to pick the kinds, and `status` narrows only the events ([#807](https://github.com/vidithq/vidit/pull/807)).
- The search page lists the top hits of each kind under its name, and See all opens one kind's list with Show more; the URL keeps the query and the kind, so Back and shared links work. The profile's links into search read See all ([#813](https://github.com/vidithq/vidit/pull/813)).
- The Links help on the source forms holds two sentences, and the methodology guide says how to link, archive and permalink a source ([#804](https://github.com/vidithq/vidit/pull/804)).
- The suggested tags under a tag field wrap instead of running off the card, the first 6 then one Show more ([#804](https://github.com/vidithq/vidit/pull/804)).
- A minor destructive action, such as dismissing a notification, acts at once from a red cross; an important one, such as removing a co-geolocator or deleting an approval, asks for a second click in place instead of a dialog ([#803](https://github.com/vidithq/vidit/pull/803)).
- The version history starts every title on one line, Current included, and drops the count above the list; the invitation cards no longer point at Accept and Decline, and the geolocator invite picker states the limit of 10 geolocators ([#803](https://github.com/vidithq/vidit/pull/803)).
- A site zone covers at most 1,000 km², down from 10,000 km²: the contour editor says so while you draw, and areas read with thousands separators ([#800](https://github.com/vidithq/vidit/pull/800)).
- Filing a source on a site opens the site page, like the other submit forms, in place of a separate confirmation page ([#800](https://github.com/vidithq/vidit/pull/800)).
- The event forms' Location block shows the event page's map under the coordinates: click the map or drag the pin to set the coordinates, and typed coordinates move the pin ([#801](https://github.com/vidithq/vidit/pull/801)).
- Site suggestions reach 10 km from the event instead of 2 km, and sites found by a name search show under their own Search results heading ([#801](https://github.com/vidithq/vidit/pull/801)).
- The edit form of an open request no longer offers Linked sites, since only a published event links to a site ([#801](https://github.com/vidithq/vidit/pull/801)).
- The status filter is called Show everywhere and stays in view with Conflict and Tags; filters apply at once on a phone, each active-filter pill names its filter, and the feed's Following or All choice moves into the filter panel ([#799](https://github.com/vidithq/vidit/pull/799)).
- Errors read in plain words in one shared notice: when Vidit does not respond, the map, search, lists and pages say so with a Retry, a refused field shows its reason under it, and upload limits read in MB ([#795](https://github.com/vidithq/vidit/pull/795)).
- Every button with a text label shows the icon of its action, and the same action shows the same icon everywhere, the event forms' publish and save buttons on a phone included ([#794](https://github.com/vidithq/vidit/pull/794)).
- On a request page, the asker sees Edit, which opens the request's form, and every other reader sees Geolocate; the asker no longer gets both for the same page ([#794](https://github.com/vidithq/vidit/pull/794)).
- Search finds results while you type: the last word matches as the start of a longer word, so a partial place name or handle already lists what it begins, and accents no longer matter (`cafe` finds `Café`) ([#788](https://github.com/vidithq/vidit/pull/788)).
- The settings page shows labels only, with each explanation behind its `?`, and a section says *Saved* for a moment once a setting reaches your account ([#792](https://github.com/vidithq/vidit/pull/792)).
- The help of the dashed disputed borders switch says the map data, not Vidit, decides which borders are disputed, and what the switch does ([#792](https://github.com/vidithq/vidit/pull/792)).
- Search reads quotes as a phrase, `OR` as either word and `-word` as a word to exclude, and a query shorter than 4 characters no longer matches every source link that holds it ([#787](https://github.com/vidithq/vidit/pull/787)).
- The event page, the detection queue and the two event groups of search each read one shared eager-load set instead of restating it, and `docs/engineering.md` lists those sets ([#779](https://github.com/vidithq/vidit/pull/779)).
- On the search page, the Tags filter narrows the Collections group to the collections that hold the tag instead of emptying it, and the Collections scope offers Tags beside Author ([#778](https://github.com/vidithq/vidit/pull/778)).
- The event page's Add to collection matches the search page's: each collection shows its cover, a field finds one by title once you hold six or more, and New collection sits at the foot of both ([#774](https://github.com/vidithq/vidit/pull/774)).
- You link and unlink an event's sites in its submit and edit forms, with a site search and the sites nearby; the event page lists them as Linked sites, and the site page keeps only Link one of my events in its action bar ([#765](https://github.com/vidithq/vidit/pull/777)).
- A satellite or aircraft source no longer shows amber imagery warnings on the event page, the map side panel, a site page or the source forms; the `?` help of Links and Captured says what lets a reader reopen the image ([#771](https://github.com/vidithq/vidit/pull/772)).
- The sidebar's GitHub, X and Discord icons show in the accent colour, in the rail and in the phone drawer ([#764](https://github.com/vidithq/vidit/pull/766)).
- A collection's page and its create and edit forms share the event page's layout: the description and events on the left, 20 at a time, and the map with the current event and the details on the right, in view while you scroll ([#732](https://github.com/vidithq/vidit/pull/754)).
- The Submit page opens on six tiles across the full width: Geolocation, Request, From an X post, Bulk import, Site and Collection, each with a drawing of the result, when to pick it and what it needs ([#728](https://github.com/vidithq/vidit/pull/752)).
- The filter panel groups its filters under labels (Layers, Event, Source and people), and filters that belong together share one row, so the map shows five rows for its eleven filters; search, the Requests board and the feed group the same way ([#750](https://github.com/vidithq/vidit/pull/750)).
- On the map, Sites is one more filter chip after Requested, Detected and Geolocated, in a row now labelled Show, counted, removed and cleared like the other filters; the filter panel drops its group headings and its New site link ([#763](https://github.com/vidithq/vidit/pull/768)).
- On a wide screen, the About page keeps the prose in its main column and moves Guides, Stay in touch and Legal to the right rail, which stays in view while you read; on a phone the links follow the prose ([#735](https://github.com/vidithq/vidit/pull/749)).
- On the map, sites take the event point colour, show as rings below zoom 10 (around a cluster or alone) and as zones from zoom 10 ([#756](https://github.com/vidithq/vidit/pull/760), [#810](https://github.com/vidithq/vidit/pull/811), [#813](https://github.com/vidithq/vidit/pull/813)).
- The contour editor no longer draws the nearby sites ([#756](https://github.com/vidithq/vidit/pull/760)).
- A site on the map previews its name when you rest the mouse on it and opens the same side panel as an event; the map draws sites without names ([#747](https://github.com/vidithq/vidit/pull/747)).
- The site side panel on the map reads like the event side panel: the site name links to its page, the owner sits under it, and the latest source shows with its image, above the location and the details ([#755](https://github.com/vidithq/vidit/pull/759)).
- `POST /uploads` answers an `UploadList` whose `items` holds one `UploadRead` per staged file, one per frame for a GIF ([#744](https://github.com/vidithq/vidit/pull/744)).
- The map draws OpenFreeMap tiles, which need no API key, and credits OpenMapTiles and OpenStreetMap contributors ([#709](https://github.com/vidithq/vidit/pull/709)).
- The map labels only countries and capitals when zoomed out, hides region borders, and shows one name per label, in Latin script ([#709](https://github.com/vidithq/vidit/pull/709)).
- Map labels use the app font, Montserrat, served with the app ([#709](https://github.com/vidithq/vidit/pull/709)).
- The basemap icons are served with the app, or from the instance's own map files when it serves them ([#709](https://github.com/vidithq/vidit/pull/709)).
- In search, you can check your own geolocations, or select every match, and add them to one of your collections at once or open a new collection with them, up to 500 events; `POST /collections/{id}/events` takes event ids or a search ([#702](https://github.com/vidithq/vidit/pull/702)).

- The map's Sites switch moves into the filter panel as its first section; while sites show, the Filters button counts them and a Sites pill turns them off ([#720](https://github.com/vidithq/vidit/pull/720)).
- Search, feed and requests show the active filters at the top of the filter panel on a wide screen, and search puts the result count at the head of the list ([#702](https://github.com/vidithq/vidit/pull/702)).
- The feed's Kind filter offers Detections as a third chip beside Geolocations and Requests, in place of the Show detections switch; no chip still lists all three ([#702](https://github.com/vidithq/vidit/pull/702)).
- Search loads every matching geolocation: **Load more** under the Geolocations group appends the next page, and `GET /search` pages that group with `geolocations_cursor` ([#696](https://github.com/vidithq/vidit/pull/696)).
- Sites: map an area of interest such as a depot with its dated satellite images and contours, link your events to it with their effect, and read its history on its page; sites show on the map and can be reported ([#644](https://github.com/vidithq/vidit/pull/644)).
- In the event form, a source link row imports the file of an X, public Telegram or TikTok post in one click, and a post with several files lets you pick one; `POST /uploads/from-link` stages it like an upload ([#697](https://github.com/vidithq/vidit/pull/697)).
- Sites work like events: each source filed or removed and each owner edit saves a version you browse in the history, the owner edits name, kind, sources, contours and links on one page, and Submit offers Site and Collection tiles ([#718](https://github.com/vidithq/vidit/pull/718)).
- The profile's source origin counts a platform's aliases as one host: `twitter.com` links count under `x.com`, `youtu.be` under `youtube.com`, and `telegram.me` under `t.me` ([#743](https://github.com/vidithq/vidit/pull/743)).
- In the event form, the fold under each source that holds the capture time, capture position, tags and graphic flag reads Capture details instead of More details ([#741](https://github.com/vidithq/vidit/pull/741)).
- More page actions sit in the top right action bar: Post request on the Requests board, Geolocate on a request, Link to a site on your event, New collection and Sign out on your profile, and Create the detection and Import archive on Submit ([#751](https://github.com/vidithq/vidit/pull/751)).
- You approve, decline an approval request, and answer a geolocator or organization invitation from the page's top right action bar; with several identities to approve as, one Approve opens a menu of them ([#753](https://github.com/vidithq/vidit/pull/753)).

### Removed

- The shared components drop the variants only `/palette` used: the avatar row's `+N` overflow and the bare combobox demo ([#814](https://github.com/vidithq/vidit/pull/814)).
- The landing page no longer shows a roadmap; the open epics on GitHub list what is planned ([#767](https://github.com/vidithq/vidit/pull/770)).

### Fixed

- A compact item (the map's pin preview, the pickers, the link dialogs) gives its title two lines and ends its detail line in an ellipsis, so the status badge never covers the analyst's name; a list item's long analyst name wraps on a phone ([#814](https://github.com/vidithq/vidit/pull/814)).
- The site forms refuse a contour whose corner touches another edge or whose edges overlap, which the server refused after the submit ([#814](https://github.com/vidithq/vidit/pull/814)).
- On the map, no Show chip selected shows every event and every site, and selected chips show only what they name: Sites alone hides the events, and Clear all brings the sites back. No zones date sits under the chips ([#808](https://github.com/vidithq/vidit/pull/808)).
- A GIF inserted into a proof shows one image per frame, and one past 6 frames is refused under the editor with the reason ([#804](https://github.com/vidithq/vidit/pull/804)).
- The submit form keeps its draft across a reload, files and proof images included, until you publish ([#804](https://github.com/vidithq/vidit/pull/804)).
- Pasting an X post you already imported says *Already imported* and links the existing detection, request or event ([#802](https://github.com/vidithq/vidit/pull/802)).
- Bulk import refuses a file that is not a zip as soon as you pick or drop it, with one message, instead of failing after the import starts ([#802](https://github.com/vidithq/vidit/pull/802)).
- The Detections queue names a detection short of evidence *Incomplete* everywhere, drops the line under its title, and each row is a link you can open in a new tab ([#802](https://github.com/vidithq/vidit/pull/802)).
- A source shows when it was posted on its own Posted row, so an unknown post date no longer reads as an unknown capture date ([#800](https://github.com/vidithq/vidit/pull/800)).
- The site edit form no longer shows a missing count on Save before you change anything ([#800](https://github.com/vidithq/vidit/pull/800)).
- A latitude or longitude out of bounds or not a number says why under the coordinate fields, and the greyed map link names the real reason ([#801](https://github.com/vidithq/vidit/pull/801)).
- The map credits on small maps fit on one line in smaller type instead of wrapping over what the map shows ([#801](https://github.com/vidithq/vidit/pull/801)).
- The File a source page of a site has the Go to coordinates field above its zone map, like the site forms ([#801](https://github.com/vidithq/vidit/pull/801)).
- Search on All with a tag lists the collections carrying it instead of switching to Events, and a highlighted term reads in the light theme; the conflict list closes on a pick, and the map's filter panel stays clear of the attribution on a phone ([#799](https://github.com/vidithq/vidit/pull/799)).
- The home page ends on links to the legal notice and the privacy policy, and the About page sets its Commitments text at the size of its other sections ([#797](https://github.com/vidithq/vidit/pull/797)).
- Vercel Web Analytics and Speed Insights load only when the build sets `NEXT_PUBLIC_VERCEL_ANALYTICS=true`, so an instance hosted elsewhere no longer makes failing `/_vercel/*` requests ([#797](https://github.com/vidithq/vidit/pull/797)).
- On a profile, Insights and Coverage show each count once; Follow and Unfollow move the followers count at once and put it back on an error; Edit profile shows the avatar once and a refused website under its field ([#798](https://github.com/vidithq/vidit/pull/798)).
- Opening a page that needs an account while signed out, such as a new collection, a site edit or your profile, sends you to sign in and then back to that page ([#796](https://github.com/vidithq/vidit/pull/796)).
- When your session ends because its cookies expired or were cleared, the next page you open says so, the sign-in page included ([#796](https://github.com/vidithq/vidit/pull/796)).
- An unsubscribe link opened without its token says the link is incomplete and points to Settings, instead of showing a disabled button ([#796](https://github.com/vidithq/vidit/pull/796)).
- A collection's owner no longer sees Report on their own collection ([#794](https://github.com/vidithq/vidit/pull/794)).
- On a phone, the pinned actions and the menu button sit on one full-width bar once the page scrolls, so fields and lists no longer show between them ([#794](https://github.com/vidithq/vidit/pull/794)).
- On a wide screen, the pinned actions stay on one line, such as Approve, Accept and Decline on an invitation ([#794](https://github.com/vidithq/vidit/pull/794)).
- Share shows Link copied in its tooltip when it copies the link, on a tap too ([#794](https://github.com/vidithq/vidit/pull/794)).
- The content reports queue names a reported event by its title and author, and the Manage an event picker shows each event's date and author, so two events with the same title stay apart ([#793](https://github.com/vidithq/vidit/pull/793)).
- An admin opening a withheld event or collection sees that it is withheld and since when, as on a withheld site ([#793](https://github.com/vidithq/vidit/pull/793)).
- The admin console marks a soft-deleted account and offers only the actions that apply to it, sums up what a hard delete erased, and names the action on each event receipt instead of hard or soft ([#793](https://github.com/vidithq/vidit/pull/793)).
- The search field's placeholder fits on a phone, search result cards no longer leave an empty band under their details, and an empty collection shows its icon in the Add to collection picker instead of a cramped *no media* ([#789](https://github.com/vidithq/vidit/pull/789)).
- A click on the pill or knob of a switch row now toggles it, not only a click on its label ([#792](https://github.com/vidithq/vidit/pull/792)).
- The Light basemap's Region borders switch now draws the borders at every zoom, in a grey that shows on the light map ([#792](https://github.com/vidithq/vidit/pull/792)).
- The API reference now marks a collection's `title` and `description` as required on create, with their limits, and lists a missing field among the 422 causes ([#783](https://github.com/vidithq/vidit/pull/783)).
- Search finds an analyst's work by their handle: on All and Events, a word that is an analyst's username lists the events credited to them, the other words narrow those events, and the Analysts group keeps the analyst ([#769](https://github.com/vidithq/vidit/pull/769)).
- The event edit and submit forms no longer scroll sideways when the tag field suggests more tags than fit on its line ([#775](https://github.com/vidithq/vidit/pull/776)).
- A Telegram post whose text holds a custom emoji now imports with its photo instead of the date alone ([#697](https://github.com/vidithq/vidit/pull/697)).

## v0.8.0, 2026-10-25

### Added

- An event holds up to 10 sources, each with a level (direct, indirect or context), a kind (such as drone, aircraft or satellite), a capture time and position, a graphic flag, tags, a file, and up to 10 links with their post time and archived copy ([#693](https://github.com/vidithq/vidit/pull/693)).
- `POST /uploads` stages one source file before the event write that uses it; a staged file nobody uses is deleted after 24 hours ([#693](https://github.com/vidithq/vidit/pull/693)).
- Search matches source titles and source URLs, and the map, list, search and feed filters take `source_kind` and `level` ([#693](https://github.com/vidithq/vidit/pull/693)).
- The event page and both event forms show the sources side by side in one row with arrows, each reading title, level, kind, links, capture time, capture position, then tags; a lone source shows its file beside them on a wide screen ([#693](https://github.com/vidithq/vidit/pull/693)).
- In the event form, each source link is one row with its post time and archive box, the capture details fold under More details, removing a source takes a second click, and a publish attempt shows the first source with a missing field ([#693](https://github.com/vidithq/vidit/pull/693)).
- A satellite or aircraft source warns, without blocking, when no imagery provider lets a reader reopen the image at its date; the form names the provider, how to reopen the image and its credit, and `POST /sources/check` runs the check ([#693](https://github.com/vidithq/vidit/pull/693)).
- Submitting a geolocation or publishing a request or a detection invites the co-geolocators you pick by the byline, in the same write; `POST /events` and `POST /events/{id}/versions` take `geolocator_invites` ([#693](https://github.com/vidithq/vidit/pull/693)).
- The feed shows machine detections from the analysts you follow, or from everyone on All, and a **Show detections** switch in its Kind filter hides them; `GET /feed` takes `kind=detected` ([#693](https://github.com/vidithq/vidit/pull/693)).

### Changed

- Every event write takes a `sources` list in place of the source URL, mirror, snapshot, capture position, post time, graphic flag and file fields, and event reads serve `sources` in place of the source and archive fields ([#693](https://github.com/vidithq/vidit/pull/693)).
- Publishing needs a direct or indirect source with a file and a conflict; no tag is required. Every source needs a kind, `unknown` included. A request needs a direct or indirect source with a file ([#693](https://github.com/vidithq/vidit/pull/693)).
- The analyst who publishes a request can correct its sources, and batch completion takes a source kind per detection in place of a capture-source tag ([#693](https://github.com/vidithq/vidit/pull/693)).
- The graphic flag belongs to each source, and an event is graphic when any of its sources is; the admin moderation flag sets or clears it on every source ([#693](https://github.com/vidithq/vidit/pull/693)).
- A request or a detection is version 0, published from its edit form through `POST /events/{id}/versions`; the published event is version 1, and the history and the version selector name version 0 *Request* or *Detection* ([#693](https://github.com/vidithq/vidit/pull/693)).
- `POST /events/{id}/versions` takes an optional `version_no`, the version the form was loaded at, and answers 409 `version_mismatch` when the event has moved past it ([#693](https://github.com/vidithq/vidit/pull/693)).
- A re-import or a bot re-tag never writes over an event that has a saved version ([#693](https://github.com/vidithq/vidit/pull/693)).
- Profile stats count events per source kind, the source hosts read each event's first source URL, and `GET /tags` lists the tags on live events or their sources ([#693](https://github.com/vidithq/vidit/pull/693)).
- API and database fields follow one naming convention: events use `occurred_date`, `occurred_time` and `coords`, media use `kind`, conflicts use `is_ongoing`, and foreign keys end in `_id`. The old field names no longer work, with no alias ([#693](https://github.com/vidithq/vidit/pull/693)).
- An organization invitation is withdrawn by the invitee's username instead of an invitation id, and the organization and event invitation lists report `invited_at` in place of `created_at` ([#693](https://github.com/vidithq/vidit/pull/693)).
- Approvals are final: Approve asks you to confirm first, joining an event as a co-geolocator deletes your approvals of it, and a site admin can delete an approval, after which its reviewer or organization can approve that version again ([#693](https://github.com/vidithq/vidit/pull/693)).
- Approvals show under the event actions as the reviewers' pictures with a check badge, and a geolocator asks for one from a **Request approval** action ([#693](https://github.com/vidithq/vidit/pull/693)).
- Notification settings are one email switch per kind, and the in-app notification list always shows every kind ([#693](https://github.com/vidithq/vidit/pull/693)).
- A site admin links an X handle to an account ([#693](https://github.com/vidithq/vidit/pull/693)).
- The worker runs the hourly bot mentions catch-up when it has the bot's X read credentials, so the backend image has no `bot` command and the bot needs no schedule of its own. Mentions queued by the webhook and the catch-up share one table ([#693](https://github.com/vidithq/vidit/pull/693)).
- To upgrade, stop the worker, then run the database migrations, which move every event onto sources and lose data on downgrade. Give the worker the bot's X read credentials, and call `reap-password-reset-tokens` in place of `reap-auth-tokens` ([#693](https://github.com/vidithq/vidit/pull/693)).
- The event page and both event forms share one layout: the title, which a form's Title field replaces, and the geolocators, the actions pinned top right over the approvals, then sources and proof beside location and Details ([#693](https://github.com/vidithq/vidit/pull/693)).
- Submit opens on three cards, Single event, From an X post and Bulk import, in place of the mode switch; the chosen path stays in the address, and the back arrow returns to the cards ([#693](https://github.com/vidithq/vidit/pull/693)).
- Both event forms pin their buttons on one line with a count of what each publish still misses, ask for a second click on every publish, and check a write in the same order with the same messages ([#693](https://github.com/vidithq/vidit/pull/693)).
- A submit with blank required fields turns them red in place and reads the list to a screen reader, with no box listing them ([#693](https://github.com/vidithq/vidit/pull/693)).
- Saving a version asks for its optional note in a small panel on the Save button, and the owner closes the event from a red trash button beside it ([#693](https://github.com/vidithq/vidit/pull/693)).
- Latitude and Longitude sit on one line at every width, followed by the map and copy actions as separate buttons, in the Location card and in each source's capture position ([#693](https://github.com/vidithq/vidit/pull/693)).
- Tags and conflicts are picked through a search field that suggests matches as you type, in the event form, each source, and the filters of the map, search, the Requests board and the feed; the form offers to create a missing tag ([#693](https://github.com/vidithq/vidit/pull/693)).
- A remove control that asks before it removes shows a red trash, and one that removes at once shows a red cross, on the event forms and the approval stamps ([#693](https://github.com/vidithq/vidit/pull/693)).
- The author filter shows among the active filter pills, as **By** *username*, so one click removes it like any other filter ([#693](https://github.com/vidithq/vidit/pull/693)).
- On an event page, **Add to collection** and **Geolocators** open their panel over the page, anchored to the button, so nothing on the page moves ([#693](https://github.com/vidithq/vidit/pull/693)).
- The event title, source titles, the version note, the close reason and report details count the characters used against their limit; link fields stop at the API's cap, and an out-of-range capture position is flagged ([#693](https://github.com/vidithq/vidit/pull/693)).
- A write drops the capture position of an article, an official statement or an other source, since a document has none ([#693](https://github.com/vidithq/vidit/pull/693)).
- Deleting a collection that an open report names withholds it from everyone at once, keeps it in the admin reports queue marked Deleted by its owner, and erases it when its last open report is resolved ([#693](https://github.com/vidithq/vidit/pull/693)).
- The collection forms and the profile and organization edit modes pin Save and Cancel at the top right, and a collection's form flags its missing fields and adds events from a search list ([#693](https://github.com/vidithq/vidit/pull/693)).
- A report opens in a dialog, and removing or leaving a geolocator takes a second click ([#693](https://github.com/vidithq/vidit/pull/693)).
- Sign-in, registration, password reset, Change password and the invite form outline every blank required field at once and read the list to a screen reader, and the Settings accent colour picker moves between swatches with the arrow keys ([#693](https://github.com/vidithq/vidit/pull/693)).
- The admin console finds analysts and events by name, confirms every destructive action in a dialog (revoking an invite code included), groups row actions in a menu, and pages the reports queue with Load more ([#693](https://github.com/vidithq/vidit/pull/693)).
- `GET /admin/me` answers every signed-in analyst with their `is_admin` value instead of a 403 for an analyst who is not an admin ([#693](https://github.com/vidithq/vidit/pull/693)).

### Removed

- Push notifications: email and the in-app list are the two ways to get a notification, and the push settings, devices and keys are gone ([#693](https://github.com/vidithq/vidit/pull/693)).
- Revoking an approval, with its reason and its notification, and the optional note on an approval ([#693](https://github.com/vidithq/vidit/pull/693)).
- X handle change requests and the admin queue that answered them ([#693](https://github.com/vidithq/vidit/pull/693)).
- Product update emails, their sign-up and Settings consent, and the admin screen that sent them ([#693](https://github.com/vidithq/vidit/pull/693)).
- The `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`, `PRODUCT_UPDATE_EMAIL_DAILY_CAP` and `PRODUCT_UPDATE_EMAIL_BATCH_SIZE` settings; `NOTIFICATION_EMAIL_DAILY_CAP` must stay below `EMAIL_PROVIDER_DAILY_QUOTA` ([#693](https://github.com/vidithq/vidit/pull/693)).
- Capture-source tags and tag categories: each source's kind replaces them, and `POST /tags` takes only a name ([#693](https://github.com/vidithq/vidit/pull/693)).
- Archived copies of the post a detection came from and of the links in a proof body ([#693](https://github.com/vidithq/vidit/pull/693)).
- `POST /events/{id}/geolocate`: `POST /events/{id}/versions` publishes a request or a detection ([#693](https://github.com/vidithq/vidit/pull/693)).
- Answering a request from the submit page (`/submit?request_id=`) ([#693](https://github.com/vidithq/vidit/pull/693)).

### Fixed

- A browser whose session the server no longer accepts shows the reader as signed out, with *Your session ended. Sign in again.*, instead of failing every signed-in action with no explanation ([#693](https://github.com/vidithq/vidit/pull/693)).
- Version 0 of an event credits who opened the request or the detection, as its history does, not the current owner ([#693](https://github.com/vidithq/vidit/pull/693)).
- A proof image pasted before publishing no longer loads a broken address as the form closes ([#693](https://github.com/vidithq/vidit/pull/693)).
- One unread notification and one pending detection read in the singular, and the organization bio placeholder speaks of the organization ([#693](https://github.com/vidithq/vidit/pull/693)).

## v0.7.4, 2026-10-22

### Changed

- The backend image runs each role with one command, `api`, `migrate`, `worker`, `bot` or `sync-conflicts`, so a host only chooses which command to run and when ([#659](https://github.com/vidithq/vidit/pull/659)).
- The landing roadmap lists the planned outcomes with an In progress or Planned status instead of versions and links to the changelog for what shipped, and the contributor docs point to the issues and their epics for planning ([#635](https://github.com/vidithq/vidit/pull/635)).
- A frontend build loads media images from a CDN only when `NEXT_PUBLIC_MEDIA_HOST` names it, and the config examples, comments and docs describe what any instance sets instead of one instance's hosting ([#661](https://github.com/vidithq/vidit/pull/661)).

### Removed

- The repository no longer carries the vidit.app deploy workflow, its hosting config, the backup job or `make import-prod`; the docs describe what any instance runs: the backend roles, their schedules, backups and restores ([#660](https://github.com/vidithq/vidit/pull/660)).
- The promo video and guide screenshot tooling is maintained separately and no longer ships in this repository; the guide screenshots stay ([#648](https://github.com/vidithq/vidit/pull/648)).

### Security

- The backend image no longer copies local `.env` files, virtual environments, local media or datasets from the build directory ([#661](https://github.com/vidithq/vidit/pull/661)).
- The frontend test tooling runs on Vite 8.3.5, which fixes advisories that let a page or a crafted path read files or run commands through a running Vite dev server ([#654](https://github.com/vidithq/vidit/pull/654)).
- The backend decodes uploaded images with Pillow 13.0.0, which fixes a heap buffer overflow in its JPEG decoder that a crafted upload could trigger ([#653](https://github.com/vidithq/vidit/pull/653)).

## v0.7.3, 2026-10-21

### Security

- The backend no longer trusts the emSign ECC Root CA - G3, whose eight eMudhra intermediates were compromised in October 2026, so a certificate forged with those keys cannot intercept its calls to email, storage, X or Sentry ([#647](https://github.com/vidithq/vidit/pull/647)).

## v0.7.2, 2026-10-19

### Changed

- The admin console no longer has the catalogue feed or maintenance panels, and one "Manage an event" panel replaces the event moderation and event delete panels ([#617](https://github.com/vidithq/vidit/pull/617)).

### Fixed

- The archive import page asks you to confirm before you close or reload it while your archive is still being prepared or uploaded, since leaving then loses the upload ([#618](https://github.com/vidithq/vidit/pull/618)).

## v0.7.1, 2026-10-18

### Added

- From Settings, you can mint up to five invite codes a day, each bound to the invitee's X handle, and revoke an unused one; admins see who minted each code and can turn minting off for an analyst ([#609](https://github.com/vidithq/vidit/pull/609)).
- The Getting started page shows a new analyst around Vidit in six linkable sections of annotated screenshots and icons; the registration success screen and the confirmation email lead to it ([#611](https://github.com/vidithq/vidit/pull/611)).

### Changed

- The test CI finishes in under 2 minutes instead of 4: the backend suite runs on three runners, the frontend checks run as parallel jobs, and the narrow-viewport smoke tests run against a production build with two workers ([#613](https://github.com/vidithq/vidit/pull/613)).
- The rail shows Requests only to a signed-in reader; a request page still opens from a shared link ([#611](https://github.com/vidithq/vidit/pull/611)).
- The import guide numbers the parts of a sample post instead of listing them, the methodology guide opens on a real annotated proof, and each guide states a fact once and links the others ([#611](https://github.com/vidithq/vidit/pull/611)).
- The landing roadmap lists v0.8 cleanup and restructuring, v0.9 moderation, v0.10 search and discovery, and a v1.0 that opens reader accounts while publishing stays with contributors ([#607](https://github.com/vidithq/vidit/pull/607)).

### Fixed

- The import completion email tells you to use Start reviewing and go through detections one by one, instead of describing a page-at-a-time publish the queue no longer offers ([#612](https://github.com/vidithq/vidit/pull/612)).
- The account picker's suggestions show in full wherever the picker sits, such as the Request approval field in an event's Approvals card, and open above the field near the bottom of the screen ([#602](https://github.com/vidithq/vidit/pull/602)).

## v0.7.0, 2026-10-17

### Added

- Every list on the organization page and the admin Organizations panel is a row of blocks with neutral text, a muted meta line and an orange arrow, its controls inside the row; a member or invitee row opens the profile ([#595](https://github.com/vidithq/vidit/pull/595)).
- From `lg` up the back arrow sticks in the gutter left of the title while the page scrolls, and the right rail sticks at its resting top, so neither moves ([#595](https://github.com/vidithq/vidit/pull/595)).
- A notification only links to where you act, the event or organization page; a geolocator invitation sits atop the event page's rail, and each row has neutral text, an orange arrow and its delete button inside ([#595](https://github.com/vidithq/vidit/pull/595)).
- Each notification leads with the picture of the analyst behind it, or the organization's logo where the organization acts; a row with no one behind it keeps its icon ([#595](https://github.com/vidithq/vidit/pull/595)).
- Every member of an organization approves in its name, revokes its approval with one Revoke as click, hears of its approval requests and answers them; org managers keep inviting, removing and promoting ([#595](https://github.com/vidithq/vidit/pull/595)).
- The version selector opens a compact list as wide as its button: v2, v1, then History as an icon ([#595](https://github.com/vidithq/vidit/pull/595)).
- The request page holds Geolocate in an Actions card in the right rail, after the request on a phone; Edit, Share and Report stay in the header ([#595](https://github.com/vidithq/vidit/pull/595)).
- The submit page holds its requirement lists and publish actions in a right rail, as the edit page does, and on a phone they follow the fields ([#595](https://github.com/vidithq/vidit/pull/595)).
- The map, search and feed filter by approval: approved only, or approved by an analyst or an organization, on the live version ([#595](https://github.com/vidithq/vidit/pull/595)).
- The event page keeps its header (back, title, byline, version selector, Share, Edit and Report) at the top of the screen while you scroll, from tablet width up ([#591](https://github.com/vidithq/vidit/pull/591)).
- One account picker, with pictures and keyboard navigation, picks analysts and organizations in approval requests, the Author filter, co-geolocator and organization invites and admin fields; a left-out exact match says why ([#592](https://github.com/vidithq/vidit/pull/592)).
- A site admin can delete an organization from the admin panel after typing its slug; its memberships, invites, approval requests and approvals go with it, and each event owner who loses its approval is notified ([#576](https://github.com/vidithq/vidit/pull/576)).
- An org manager approves and revokes approvals in an organization's name, a geolocator can ask an organization for approval, which any org manager answers, and the organization page lists its approvals and open requests ([#574](https://github.com/vidithq/vidit/pull/574)).
- Feed, Requests and search filters sit in a sticky right rail, or a Filters button on a phone; the feed filters by kind, conflict, capture source and tags, with its Following / All control under the title ([#588](https://github.com/vidithq/vidit/pull/588)).
- The event page gathers approving and the approval history in an Approvals panel instead of the header ([#578](https://github.com/vidithq/vidit/pull/578)).
- Search finds organizations by name, slug or bio: an Organizations scope on the search page lists each match with its picture, member count and bio, beside the analysts ([#577](https://github.com/vidithq/vidit/pull/577)).
- A geolocator can ask an analyst to approve a geolocation; the analyst approves on the event page and declines from their notifications, and Settings chooses who may send you requests: people you follow, everyone or nobody ([#573](https://github.com/vidithq/vidit/pull/573)).
- Analysts outside a geolocation's credit approve it one version at a time; any new version, an archive-only save included, asks reviewers to approve again, and a revoked approval keeps its public reason ([#572](https://github.com/vidithq/vidit/pull/572)).
- The Requests board filters by conflict, capture source, tags, author and whether a request carries a location guess, sorts newest or oldest first, and shows how long each request has been open ([#560](https://github.com/vidithq/vidit/pull/560)).
- A link to a site outside a short known list (archives, X, Telegram, YouTube and a few others) shows its full address and asks before you leave Vidit, and a URL in a profile bio is now a link ([#559](https://github.com/vidithq/vidit/pull/559)).
- An event owner can invite another analyst to share a geolocation's credit; every credited geolocator shows on bylines, profiles, the author filter and search, can shelve the event, and inherits it if the owner's account is erased ([#568](https://github.com/vidithq/vidit/pull/568)).
- A notifications page tells you when someone geolocates a request you opened or follows you, with an unread dot in the sidebar; theme, accent and help tooltips now follow your account across devices ([#562](https://github.com/vidithq/vidit/pull/562)).
- Notifications switched on for email now reach your verified address, under a daily cap that keeps room for sign-up and password emails; every email uses one branded layout ([#566](https://github.com/vidithq/vidit/pull/566)).
- Notifications can reach your browser or installed app as push notifications: enable a device in Settings and pick the kinds per channel; on iPhone and iPad, add Vidit to the Home Screen first ([#570](https://github.com/vidithq/vidit/pull/570)).
- Analysts who opt in, at sign-up or in Settings, get one email per major release with a one-click unsubscribe; admins compose, preview, test and send it from the console, paced under its own daily cap ([#571](https://github.com/vidithq/vidit/pull/571)).
- Settings shows the X handle bound to your account and lets you ask an admin to change it; admins approve or decline pending requests from the admin page, and you get a notification either way ([#567](https://github.com/vidithq/vidit/pull/567)).
- Organizations: a site admin creates one and names its first org manager, who invites mutual follows; the earliest member inherits the role if the last org manager is erased, profiles list their organizations, and links unfurl with a card ([#569](https://github.com/vidithq/vidit/pull/569)).

### Changed

- Outside the admin page a site admin sees what their own role allows: the organization page shows role controls, invites and approval requests only to its members and org managers, and `viewer_can_manage` follows the org manager role alone ([#595](https://github.com/vidithq/vidit/pull/595)).
- The event and request pages hold their actions in the right rail, top right beside the title and under it on a phone, and the organization page holds an invitation's Accept and Decline there; the title and byline scroll with the page ([#595](https://github.com/vidithq/vidit/pull/595)).
- The edit page moves Save, the version note, Close and the geolocators into a sticky right rail beside the fields, under them on a phone; geolocator changes still apply right away and make no new version ([#593](https://github.com/vidithq/vidit/pull/593)).
- An event page's header holds a version selector, Edit for the owner, a one-click Share and Report; an Approvals card beside the record shows the live approvals, close and credit move to the edit page, and icon buttons show their label on hover ([#583](https://github.com/vidithq/vidit/pull/583)).
- On a wide screen the page column sits centred, the nav rail counted as part of the left margin, so the space left and right of the content is equal; every page still starts its title at the same x.
- A profile shows the analyst's organizations as logos on the follower line, each linking to the organization and naming it with the analyst's role on hover or focus, so the coverage map opens the page ([#586](https://github.com/vidithq/vidit/pull/586)).
- App pages share one container, left-aligned after the sidebar: a page keeps its reading width, and a page with a right rail widens to hold it beside the same main column ([#588](https://github.com/vidithq/vidit/pull/588)).
- The timeline is now the feed: the page moves from `/timeline` to `/feed` (the old address redirects), the sidebar entry is "Feed", and `GET /timeline` becomes `GET /feed` with `feed_at` in place of `timeline_at` ([#585](https://github.com/vidithq/vidit/pull/585)).
- Settings lists each notification kind once, with an Email and a Push switch side by side, and closes the Push column with one reason when the server sends no push or your account has no push device ([#575](https://github.com/vidithq/vidit/pull/575)).
- The Approvals card sets its approver pictures apart in two rows of up to seven before a +N bubble, and its title explains in a tooltip that an approval covers one version; an incoming approval request reads as one line above Approve, with Decline beside it.
- Approvals are simpler: Approve approves in one click with no note, each stamp links to the reviewer's profile or the organization's page with the handle in a tooltip, and once your approval stands a Revoke button takes Approve's place, asking for no reason.
- Revoking an approval no longer needs a reason (the API still takes an optional one), the event owner gets a notification when an approval of their event is revoked, and the revoked approval's notice leaves the notifications page.
- A reviewer whose approval of the live version a site admin revoked reads why they cannot approve it again, and a stale version error offers Reload.
- Notification rows put Decline below the row so a phone keeps the event title readable, and an answered approval request shows Approved or Declined.
- The app checks admin status once per session instead of once per component.
- Push notifications are always on: the API refuses to start in a deployment without `VAPID_PRIVATE_KEY` and `VAPID_SUBJECT`, `make env` writes a development key pair, and Settings always shows the Push column.
- A reviewer who revoked their own approval can approve that version again, and Revoke takes one click. Approve buttons carry a stamp icon.
- Deleting a notification keeps its sent delivery rows (with no notification) so the daily email cap still counts them, and drops only the unsent ones.
- The edit page's explanatory sentences (what closing does, who sees the close reason, how shared credit works) move into `?` tooltips.
- Feed and list cards and the event page header show the owner as a picture and a name and each co-geolocator as a picture with the handle in a tooltip; the feed card's separate author circle is gone.
- A credit line with several analysts shows each one as a picture and a name side by side, with no "and" or comma, on event pages, cards and the Approvals card's request line.
- Each notification has a delete button that removes it from your notifications, with its queued email or push (`DELETE /notifications/{id}`).
- The feed lists requests beside geolocations, switches between analysts you follow and everyone, loads more as you scroll, and is back in the sidebar; its cards show both dates and label conflict and capture source tags ([#561](https://github.com/vidithq/vidit/pull/561)).

### Fixed

- The filter panel on the map, search, feed and Requests board opens with every section collapsed, except a section that holds an active filter, which opens expanded ([#584](https://github.com/vidithq/vidit/pull/584)).
- A shared profile link previews the analyst's detected count beside geolocated, followers and media, credited as on the profile, and shows a GIF, WebP or AVIF profile picture instead of a blank or the initial ([#581](https://github.com/vidithq/vidit/pull/581)).
- A Vidit link whose path starts with two slashes or a backslash, and a Google link other than the map check, now ask before you leave Vidit instead of opening another site in one click ([#565](https://github.com/vidithq/vidit/pull/565)).
- Notification emails get a per-actor cap and a one-click unsubscribe per kind, push devices can be revoked, former geolocators cannot approve, approval request refusals reveal no setting, and approving happens only on the event page ([#576](https://github.com/vidithq/vidit/pull/576)).
- Analyst rows in search show the bare username, without an `@`, and the matched part no longer stands apart from the rest of the name ([#577](https://github.com/vidithq/vidit/pull/577)).
- Paged lists (requests, feed, version history, invite codes) show a spinner while the next page loads and keep their rows with a Try again when it fails, and switching filters quickly no longer appends a page from the previous list ([#561](https://github.com/vidithq/vidit/pull/561)).
- When X fails to serve part of a thread, or the coordinate sits above the posts the bot reads, the bot and the post import say the thread was only partly read instead of reporting no coordinate ([#555](https://github.com/vidithq/vidit/pull/555)).
- Vidit usernames show without `@` everywhere, including bylines, admin panels, page titles and share cards; `@` now marks only X and GitHub handles ([#557](https://github.com/vidithq/vidit/pull/557)).
- A profile header no longer shows the owner's email, which reads on the Settings Account card; a bot-opened request's link is labelled Requested from on the edit forms, and a detections review pass ends on a recap of what it published ([#556](https://github.com/vidithq/vidit/pull/556)).

## v0.6.7, 2026-10-11

### Changed

- Proofs and collection descriptions use a block editor with a slash menu and are stored as sanitized HTML; existing bodies convert automatically, dropping list start numbers, code block languages and image titles ([#542](https://github.com/vidithq/vidit/pull/542)).

## v0.6.6, 2026-10-11

### Changed

- The roadmap lives in the GitHub Project, one epic issue per upcoming version; the vision moves to the README and the `planning/` folder is removed ([#529](https://github.com/vidithq/vidit/pull/529)).
- The README, CONTRIBUTING, issue templates, planning files and promo pipeline guide are deduplicated and checked against the code ([#373](https://github.com/vidithq/vidit/pull/373)).
- Dependabot waits a cooldown before opening a version-update PR (7 days for a major, 3 for a minor, 1 for a patch); security updates are unaffected ([#387](https://github.com/vidithq/vidit/pull/387)).
- The events service is a package with one module per write verb; callers import it from the same place ([#371](https://github.com/vidithq/vidit/pull/371)).

### Fixed

- Password forms stop input at 72 bytes and explain the limit in plain words, and `make install` installs the backend test tools so `make test` runs on a fresh machine ([#529](https://github.com/vidithq/vidit/pull/529)).
- Local storage refuses a key that escapes its root on delete too, which clears the CodeQL path-injection alerts ([#525](https://github.com/vidithq/vidit/pull/525)).
- The narrow-viewport smoke job no longer fails at random on the collection pages ([#374](https://github.com/vidithq/vidit/pull/374)).
- The map detail panel shows only the selected event, and a failed load shows the error with a Retry control ([#357](https://github.com/vidithq/vidit/pull/357)).
- A password over 72 bytes gets a validation error instead of a server error ([#358](https://github.com/vidithq/vidit/pull/358)).
- An upload no longer stalls the whole API, and a lock wait over 5 seconds answers 409 ([#359](https://github.com/vidithq/vidit/pull/359)).
- Image uploads decode under bounded memory, and profile pictures are capped at 25 megapixels ([#360](https://github.com/vidithq/vidit/pull/360)).
- Backend logs print app records one line each with a request id, and every response carries `X-Request-ID` ([#361](https://github.com/vidithq/vidit/pull/361)).

## v0.6.5, 2026-09-17

### Added

- A shared collection link unfurls as its own share card.
- A collection shows the tags of the events it holds.
- The collection page has a Share on X control.

### Changed

- A collection's description is written in the proof editor.

### Fixed

- A collection of video clips no longer shows broken tiles.
- Closed events no longer count in a profile's figures.
- A profile share card draws the avatar again.

## v0.6.4, 2026-09-15

### Added

- Collections: analysts group events into a collection, with a collection page, a profile section and an add-to-collection panel ([#343](https://github.com/vidithq/vidit/pull/343)).
- Collections appear as a search result group ([#343](https://github.com/vidithq/vidit/pull/343)).
- A collection page steps through its events and shows a Description card ([#343](https://github.com/vidithq/vidit/pull/343)).
- Creating and editing a collection use pages of their own, with a search to pick its events ([#343](https://github.com/vidithq/vidit/pull/343)).
- Anyone can report a collection, its owner can delete it from its page, and an admin can take it down ([#343](https://github.com/vidithq/vidit/pull/343)).

## v0.6.3, 2026-09-15

### Added

- Tagging @ViditBot on a mirror post without coordinates opens a request ([#342](https://github.com/vidithq/vidit/pull/342)).
- An open request can be edited by its owner and is listed on their profile ([#342](https://github.com/vidithq/vidit/pull/342)).

### Changed

- The import engine's warning and refusal messages say what to do next ([#342](https://github.com/vidithq/vidit/pull/342)).

### Fixed

- A reply that only inherits the tag from its parent post is no longer read as a mention ([#342](https://github.com/vidithq/vidit/pull/342)).

## v0.6.2, 2026-09-11

### Added

- A narrow-viewport test floor runs the four golden paths in Chromium at 375x812 and 320x568 ([#341](https://github.com/vidithq/vidit/pull/341)).

### Fixed

- Form fields render at 16px on a phone, so focusing one no longer zooms the page ([#341](https://github.com/vidithq/vidit/pull/341)).
- At 320px, the coordinate pair stacks, filter tap targets are full size, and the submit path, detail rows, settings, cards and date fields fit ([#341](https://github.com/vidithq/vidit/pull/341)).
- An embedded map no longer traps the page scroll ([#341](https://github.com/vidithq/vidit/pull/341)).
- The phone layout follows the dynamic viewport height and the display cutout, and the media lightbox clears the URL bar ([#341](https://github.com/vidithq/vidit/pull/341)).

## v0.6.1, 2026-09-10

### Fixed

- The admin onboarding table shows last activity instead of the last password login ([#335](https://github.com/vidithq/vidit/pull/335)).

## v0.6.0, 2026-09-10

### Added

- Phone navigation uses a floating chip and a drawer instead of the sidebar rail ([#333](https://github.com/vidithq/vidit/pull/333)).
- The map page on a phone uses a bottom sheet, a bounded filter column and a wider touch target around pins ([#333](https://github.com/vidithq/vidit/pull/333)).
- The segmented control stretches to full width on a phone ([#333](https://github.com/vidithq/vidit/pull/333)).

### Changed

- The roadmap makes v0.6 the phone-ready release and shifts the later milestones by one ([#332](https://github.com/vidithq/vidit/pull/332)).

## v0.5.9, 2026-08-24

### Added

- The admin console has a catalogue feed panel ([#305](https://github.com/vidithq/vidit/pull/305)).
- Admins can hard-delete unused invite codes, and the invite table is easier to read ([#314](https://github.com/vidithq/vidit/pull/314)).

### Changed

- An archived snapshot is checked for where it lives, not for what it captured ([#313](https://github.com/vidithq/vidit/pull/313)).
- Three more archive.today domains and Ghostarchive are accepted as archive providers.

## v0.5.8, 2026-08-20

### Fixed

- A bare `@ViditBot` reply under the analyst's own thread finds the coordinate post above it ([#303](https://github.com/vidithq/vidit/pull/303)).

## v0.5.7, 2026-08-20

### Added

- The v0.5 promo pipelines A and B run on a shared capture harness ([#280](https://github.com/vidithq/vidit/pull/280)).

### Changed

- The profile's Insights tiles open the rows behind them ([#301](https://github.com/vidithq/vidit/pull/301)).
- An owner retracts a published geolocation instead of deleting it, and the owner hard delete is removed.
- A published geolocation's evidence anchor is editable as a new version that records what the claim rested on and keeps the old source file.
- The follow feed shows published work only.
- The landing demo video is click-to-play.
- The bot's reply limits are settings.

## v0.5.6, 2026-08-19

### Added

- Correcting a published geolocation creates a new version instead of rewriting it, and a correction cannot drop below the publish floor.
- An archived copy added to a published record is a version of its own, recorded from the edit form.
- Every version is readable at its own address, the history is paged, and `/events/{id}` stays the canonical address.
- An admin can redact one version while the record still shows it existed, and can read a withheld row's history.
- A proof image that a past version still shows is never deleted.
- One edit form covers both owner edits; a version must change something and may leave the source post time blank.
- An event holds at most 100 versions, and evidence preservation does not count toward the limit.
- Each row is credited to the edit that produced it, and an untouched time input no longer rewrites a value it cannot hold.

### Fixed

- Generated icons ship at every declared size, so Google shows the site icon instead of a generic globe.

## v0.5.5, 2026-08-18

### Changed

- The bot, the paste flow and the archive backfill share one post grammar and answer the same way ([#292](https://github.com/vidithq/vidit/pull/292)).
- Pasting a post creates the detection directly instead of pre-filling a form ([#292](https://github.com/vidithq/vidit/pull/292)).
- One analyst-facing import guide lives at `/import` and states the conditions in one paragraph ([#292](https://github.com/vidithq/vidit/pull/292)).
- A detection says what it still needs, in the bot reply and in the email ([#292](https://github.com/vidithq/vidit/pull/292)).
- A machine detection is identified by its source post, not by that post's URL, so a tagged thread and the archive holding it are one detection ([#292](https://github.com/vidithq/vidit/pull/292)).
- The row a machine creates is called a detection everywhere, and it records which entry produced it ([#292](https://github.com/vidithq/vidit/pull/292)).
- A title line can carry text beyond coordinates and links, and the source and the footage must name the same post.
- A re-import never deletes media the fetch could not reach, and a transient fetch failure is retried.
- Warnings count the detections the pass wrote and read the same wherever they appear.
- The bot answers a tag that updated a detection or that it could not store, and the paste names an unreadable post as the bot does.
- A fresh detection shows on the map immediately, and imported photos are stored in one format.
- An archive import runs under the analyst's linked X handle or not at all.
- Linked accounts show as icon buttons in the profile header, and each must be a valid account handle.

### Removed

- The copy-link control on the public profile header.

## v0.5.4, 2026-08-17

### Security

- A profile picture is uploaded instead of linked from a URL its owner types ([#289](https://github.com/vidithq/vidit/pull/289)).

### Added

- The profile's Insights card shows where an analyst's footage comes from and states which population it describes.
- A public profile lists the work its analyst published, not the drafts they were handed, and `geolocations_count` counts the same work.
- The profile activity chart covers the analyst's whole history and reads as a calendar.

### Changed

- The public profile leads with the work, and its counts become one line of the identity block.
- The archive control opens one provider page instead of two.
- One mark identifies an archived copy everywhere.

## v0.5.3, 2026-08-14

### Fixed

- Tweet import reports the real cause for a post X will not serve: 404 for an age-restricted or withheld post, 503 for throttling ([#266](https://github.com/vidithq/vidit/pull/266)).
- A `Source:` designation written over two lines is read.

## v0.5.2, 2026-08-14

### Fixed

- A `Source:` designation is read past the post's own media link ([#264](https://github.com/vidithq/vidit/pull/264)).
- A locked URL field is a clickable link.

### Changed

- Re-importing an X archive updates the drafts it already produced, without restoring admin-removed events or rejected detections.

## v0.5.1, 2026-08-14

### Changed

- The sidebar identity row shows your profile picture ([#263](https://github.com/vidithq/vidit/pull/263)).
- The Railway deploy job exits on the deployment's final status ([#260](https://github.com/vidithq/vidit/pull/260)).

### Fixed

- The detections queue's Ready and Incomplete filter is applied by the server ([#261](https://github.com/vidithq/vidit/pull/261)).

## v0.5.0, 2026-08-13

### Added

- A graphic-content gate, anonymous reporting with takedown, and the legal pages ([#255](https://github.com/vidithq/vidit/pull/255)).
- `make import-prod` fills a local database from the latest production backup.
- A public archive-import guide, and every guide links back to its hub.
- Profile and event links unfurl as share cards.
- A review flow for imported drafts, and a digest email of drafts awaiting completion.
- Analysts archive a source link with a web archive from the form that declares it.
- The public profile is an analyst's portfolio ([#227](https://github.com/vidithq/vidit/pull/227)).
- Authenticated reads have a per-user quota ([#226](https://github.com/vidithq/vidit/pull/226)).

### Changed

- The profile opens on the detections queue, and its coverage map includes drafts.
- The media viewer covers the full screen from every page.
- Local Postgres runs the stock `postgis/postgis:16-3.4` image.
- The event share card's locator panel draws a coastline.
- Every list response is capped at 100 rows and pages with a cursor, and `/timeline` orders by submission.
- `GET /events/points` requires `?bbox=`, and the map fetches per viewport ([#223](https://github.com/vidithq/vidit/pull/223)).
- Every documented rate limit has a behavior test ([#226](https://github.com/vidithq/vidit/pull/226)).
- Events can carry secondary source links ([#229](https://github.com/vidithq/vidit/pull/229)).
- Analysts can download a detection's media from its source post, and paste, open or copy coordinates ([#232](https://github.com/vidithq/vidit/pull/232)).
- The bot's mention format no longer requires `T:` ([#230](https://github.com/vidithq/vidit/pull/230)).
- The product is labeled Beta instead of closed beta.
- Backups run daily, S3 media replicates across regions, and a dead-man's-switch ping watches the backup.

### Fixed

- The frontend and backend security checks match again.
- The promo capture scripts work against the current API ([#246](https://github.com/vidithq/vidit/pull/246)).
- The shared pages work on a phone.
- Self-thread imports keep the thread head, the source link and the video.
- Archive import skips retweets ([#222](https://github.com/vidithq/vidit/pull/222)).

### Removed

- Synthetic demo data, the claims ("N working") mechanic, `GET /auth/invites/{code}/check`, dead columns, and unused frontend and backend code.
- The second pagination style on `/timeline` and `/events/detections`.

### Security

- Proof-image sources reject obfuscated protocol-relative URLs.
- The localhost CORS pattern is dropped on a non-local deployment.

## v0.4.10, 2026-08-11

### Fixed

- Archive import accepts staged zips up to 4 GB, and an over-limit upload says so ([#220](https://github.com/vidithq/vidit/pull/220)).

## v0.4.9, 2026-08-10

### Added

- Two public guide pages ([#216](https://github.com/vidithq/vidit/pull/216)).

### Removed

- The trusted-contributor mechanism ([#217](https://github.com/vidithq/vidit/pull/217)).

### Changed

- The public pages are easier to discover and carry less noise ([#216](https://github.com/vidithq/vidit/pull/216)).

## v0.4.8, 2026-07-31

### Changed

- The landing roadmap shows only the near term ([#204](https://github.com/vidithq/vidit/pull/204)).

## v0.4.7, 2026-07-31

### Changed

- Bot replies give a pass or fail verdict with targeted fixes, and the relay form uses the reply's source link.

### Fixed

- Detection deduplication takes the declared source into account.
- The landing hero has a read path for signed-out visitors.
- A stray CSS class name no longer shows in the About page methodology text.
- The map no longer fails once a dateless event is geolocated.
- `/favicon.ico` is served, so Google shows the site icon.

## v0.4.6, 2026-07-23

### Added

- Bot mentions accept a bare three-line format and relay delivery, with a `/bot` guide ([#184](https://github.com/vidithq/vidit/pull/184)).
- An admin onboarding screen ([#182](https://github.com/vidithq/vidit/pull/182)).

### Changed

- `event_date` is optional at publish.

## v0.4.5, 2026-07-22

### Changed

- The bot stores any `S:` link as the source ([#178](https://github.com/vidithq/vidit/pull/178)).
- The backend test suite runs in parallel ([#180](https://github.com/vidithq/vidit/pull/180), [#181](https://github.com/vidithq/vidit/pull/181)).

### Fixed

- `GET /events` no longer scans the whole media table from the second request on ([#179](https://github.com/vidithq/vidit/pull/179)).

## v0.4.4, 2026-07-21

### Changed

- Card thumbnails fall back to the proof image.

## v0.4.3, 2026-07-21

### Fixed

- Search results show their media thumbnails.

## v0.4.2, 2026-07-21

### Added

- The promo video pipeline for v0.4.
- Frontend observability: a Sentry tunnel that ad blockers do not block, plus Vercel Analytics and Speed Insights.
- A lifecycle Status filter on the shared event filter panel ([#169](https://github.com/vidithq/vidit/pull/169)).
- Bot mentions arrive by webhook, with a defined response model.

### Fixed

- The Sentry tunnel works for anonymous readers.
- Every co-located map event is reachable through counted stack badges, a hover fan-out, pin previews and a smooth cluster handoff.

### Changed

- The bot accepts only a strict single-tweet mention format.
- The map has a zoom floor.
- Archive uploads go directly to S3 through presigned URLs, and per-media limits replace the archive size cap.
- Bot attribution goes only to admin-linked accounts.

## v0.4.1, 2026-07-17

### Changed

- Railway scheduled jobs share one scheduler config ([#143](https://github.com/vidithq/vidit/pull/143)).

## v0.4.0, 2026-07-17

### Added

- Archive import runs on a durable worker and sends a completion email.
- The map and search share one filter language.
- Search and the profile's Show more link filter by exact author, picked from a typeahead.
- The profile shows the author's geolocation stats.
- Anonymous visitors can read the site.
- The map filter offers Hide demo data only when demo rows are on the map.
- Tagging @ViditBot on X creates a `detected` draft and replies in the thread.
- Archive backfill: import your X data export to create `detected` geolocations.
- An owner review queue to edit, validate or reject machine-detected geolocations ([#96](https://github.com/vidithq/vidit/pull/96)).
- Admin metrics for detection quality: machine reject rate and pending missing-piece counts.
- Conflicts come from a synced reference list, and tags reduce to capture source plus free tags.
- One submit form, and "bounty" is renamed "request".
- A light theme and a selectable accent palette in Settings.
- A gold-path integration test and behavior tests for read rate limits.
- A `vulture` dead-code gate on the backend, and shared fixtures, components and query helpers for requests.

### Changed

- Machine detections may lack a source URL or post time, promotion requires a source, and archive import captures video.
- One event model covers requests, geolocations and detections, and the internal rename to `event` is complete.
- Events record `event_time`, `source_posted_at` and `detected_post_at` separately.
- `validated` is renamed `submitted`, the `state` field is renamed `status`, and a `detected` row is read-only until submitted.
- An incomplete form highlights every missing field at once with one shared notice.
- Frontend enum and composite response types are generated from the OpenAPI spec ([#103](https://github.com/vidithq/vidit/pull/103)).
- The design system gains three control primitives, and the sidebar rail and page frame are leaner.
- Shared validation constants for upload MIME types, coordinate bounds and password length ([#102](https://github.com/vidithq/vidit/pull/102)).
- Shared frontend mutation and auth-guard hooks ([#101](https://github.com/vidithq/vidit/pull/101)), shared backend router and service helpers ([#100](https://github.com/vidithq/vidit/pull/100)), and per-concern geolocation sub-routers ([#98](https://github.com/vidithq/vidit/pull/98)).

### Removed

- The legacy `/bounties` redirects and the request-to-geolocation promotion flow.

### Fixed

- `?` help tooltips no longer clip, fire only on the icon, and close on mouse-out.
- Empty date and time inputs no longer look filled.
- The back arrow walks back through history instead of bouncing between two pages.

### Security

- The tweet media proxy refuses redirects and scrubs logged URLs ([#99](https://github.com/vidithq/vidit/pull/99)).

## v0.3.4, 2026-06-25

### Changed

- The landing roadmap marks v0.3 as current ([#95](https://github.com/vidithq/vidit/pull/95)).

## v0.3.3, 2026-06-25

### Changed

- The landing roadmap shows versions instead of status tags ([#93](https://github.com/vidithq/vidit/pull/93)).
- Geolocation and request creation merge into one `/submit` page, grouped like the detail page, with import inside the form ([#93](https://github.com/vidithq/vidit/pull/93)).
- `?` field help comes from one concept registry, covers the detail page, and can be hidden ([#93](https://github.com/vidithq/vidit/pull/93)).
- Share buttons are a lighter control, and the three dates sit together on the detail page ([#93](https://github.com/vidithq/vidit/pull/93)).

### Added

- Requests gain an optional Proof field ([#93](https://github.com/vidithq/vidit/pull/93)).
- Geolocations record when the source posted the media, and requests can record an event date and a source date ([#93](https://github.com/vidithq/vidit/pull/93)).
- The first data model for machine-detected geolocations ([#90](https://github.com/vidithq/vidit/pull/90)).

## v0.3.2, 2026-06-21

### Changed

- The roadmap uses a single version ladder and shows the curated onboarding phase ([#80](https://github.com/vidithq/vidit/pull/80)).

## v0.3.1, 2026-06-21

### Added

- A profile can exist before its owner signs in.

### Changed

- TypeScript 6 with a current compile target ([#67](https://github.com/vidithq/vidit/pull/67)).

## v0.3.0, 2026-06-10

### Security

- Request creation applies the same evidence-intake checks as geolocations ([#44](https://github.com/vidithq/vidit/pull/44), [#55](https://github.com/vidithq/vidit/pull/55), [#56](https://github.com/vidithq/vidit/pull/56)).
- One shared rate limiter caps every write that had no limit ([#55](https://github.com/vidithq/vidit/pull/55)).
- Backend and frontend lockfiles are refreshed against open Dependabot advisories.
- Next.js 15.5 closes 13 open `next` advisories ([#1](https://github.com/vidithq/vidit/pull/1)).
- Changing a password invalidates existing sessions.

### Added

- The repository is public.
- A Vitest and Testing Library harness, with per-commit checks in one `ci.yml` ([#49](https://github.com/vidithq/vidit/pull/49)).
- Dependabot version updates and a CodeQL workflow, and GitHub Actions bumped to current versions ([#21](https://github.com/vidithq/vidit/pull/21), [#22](https://github.com/vidithq/vidit/pull/22), [#23](https://github.com/vidithq/vidit/pull/23)).
- DCO sign-off is required on contributions ([#16](https://github.com/vidithq/vidit/pull/16)).
- The landing, the About page and the sidebar link to the GitHub repository.
- Open Graph and Twitter card metadata on `/` and `/about`.
- A Request access control on the landing.

### Fixed

- The doc-sync workflow is simplified and renamed `docs-pairing` ([#7](https://github.com/vidithq/vidit/pull/7)).
- The Bounties nav item highlights on bounty sub-pages.
- Bounty video media shows its first frame instead of a blank tile.
- The bounty Working on row no longer appears mid-frame.

### Changed

- Config that enforced nothing and prose that described missing behavior are removed ([#55](https://github.com/vidithq/vidit/pull/55), [#57](https://github.com/vidithq/vidit/pull/57)).
- The map, profile, submit and admin pages split into components ([#50](https://github.com/vidithq/vidit/pull/50), [#51](https://github.com/vidithq/vidit/pull/51), [#52](https://github.com/vidithq/vidit/pull/52), [#53](https://github.com/vidithq/vidit/pull/53)).
- Shared `AuthCard` and `SingleEmailFlow` components and a `useApiResource` fetch hook ([#47](https://github.com/vidithq/vidit/pull/47), [#48](https://github.com/vidithq/vidit/pull/48)).
- Backend business logic moves from routers into services, with a shared S3 cleanup helper and typed admin errors.
- Sentry on Next.js reports request errors and supports Turbopack.
- Tailwind CSS 4 ([#34](https://github.com/vidithq/vidit/pull/34)) and ESLint 9 with flat config ([#33](https://github.com/vidithq/vidit/pull/33)).
- React 19 ([#32](https://github.com/vidithq/vidit/pull/32), [#38](https://github.com/vidithq/vidit/pull/38)) and Next.js 16 ([#31](https://github.com/vidithq/vidit/pull/31), [#37](https://github.com/vidithq/vidit/pull/37)).
- The `docs-pairing` CI check skips Dependabot PRs ([#24](https://github.com/vidithq/vidit/pull/24)).
- The tweet-import banner reduces to one button after import.
- `POST /tags` is idempotent for the same name and category.
- The promo recording logs in as a community analyst, with a click-only cursor, separate data wipes and matched timing.
- The README, the About page and the documentation structure are revised, and the landing demo video is wired up.
- The public roadmap goes from four milestones to three.

## v0.2.0, 2026-06-06

### Security

- CI actions are pinned by SHA with least-privilege permissions ([#102](https://github.com/vidithq/vidit/pull/102)).
- Per-IP rate limits key on the real client IP and resist `X-Forwarded-For` spoofing.
- Proof images reject protocol-relative URLs.
- Admin escalation through email letter case is fixed.
- Request bodies have a size cap ([#100](https://github.com/vidithq/vidit/pull/100)), and `POST /geolocations` caps the files per submission.
- S3 keys take their extension from the validated MIME type, not the filename.
- Bad date filter values return 422 instead of 500.
- `POST /geolocations` validates its fields before any S3 upload.
- `POST /tags` and bounty claims no longer fail on concurrent writes.

### Added

- The AGPL-3.0 license and contributor docs ([#102](https://github.com/vidithq/vidit/pull/102)).
- A public landing page at `/`.
- A tweet URL pre-fills the geolocation submit form ([#96](https://github.com/vidithq/vidit/pull/96)).
- Share buttons on the geolocation detail page and the map side panel.
- A fallback message on the map when WebGL is missing.
- Capture-source tags, with a map filter and a curated tag query ([#97](https://github.com/vidithq/vidit/pull/97)).
- A promo video pipeline built as code.

### Changed

- The map moves from `/` to `/map`.
- Authentication defaults to deny, replacing the closed-beta gate.
- The sidebar is the same on every page, and sign-in controls hide when you are signed in.
- Home and About are deduplicated and trimmed.
- A geolocation requires a conflict and a capture source, picked from two curated selectors and shown as chips ([#97](https://github.com/vidithq/vidit/pull/97)).
- Submit forms share tag and media preview components, and the media section becomes Source media with thumbnails ([#97](https://github.com/vidithq/vidit/pull/97)).
- The proof editor accepts initial content.
- The demo seeder attaches a capture source and a conflict ([#97](https://github.com/vidithq/vidit/pull/97)).
- The docs are reorganized into milestones and checked against the code ([#97](https://github.com/vidithq/vidit/pull/97), [#98](https://github.com/vidithq/vidit/pull/98)).

### Removed

- The closed-beta gate.

### Fixed

- Signed-in visitors no longer see a login form flash.
- `/i/web/status/` tweet URLs normalize to a valid canonical URL.
- The tweet media proxy streams and stops above the size cap, the tweet import cache is bounded, and tweet import can be canceled.

## v0.1.2, 2026-05-21

### Changed

- The Discord invite link is a new permanent invite ([#92](https://github.com/vidithq/vidit/pull/92)).

## v0.1.1, 2026-05-20

### Added

- Analysts can create free tags from the submit forms.
- Map filter chips allow several selections, and the tag filters on `/geolocations` and `/geolocations/points` accept several values.

### Changed

- `POST /tags` validates names more strictly.
- The points cache key no longer depends on the order of filter values.

## v0.1.0, 2026-05-20

### Added

- Protected pages redirect to sign-in at the edge, and an empty own profile invites a first submission.
- The submit form warns about possible duplicates nearby, through `GET /geolocations/possible-duplicates`.
- Frontend errors report to Sentry.
- Uploaded images get JPEG hero and thumbnail versions, and pages load the right size.
- Changing a password sends a heads-up email.
- Weekly automated database backups to S3, with a verified restore drill.
- `TRUSTED_PROXY_HOPS` sets how many proxy hops to trust when reading the client IP.
- Runbooks for observability and maintenance.
- A five-bucket orange palette and a shared `PageShell` layout on every in-app page.
- Shared code for author references, audit logging, author checks, form styles and source labels; resending a confirmation is audited.

### Changed

- Registration errors are structured.
- The points cache key is hashed.
- The S3 CORS rule allows `vidit.app`, and new objects get a 365-day Object Lock retention.
- Non-canonical frontend hosts redirect to `vidit.app`.
- The bounty list defaults to open bounties, the bounty detail page is redesigned, and fulfilling a bounty lets you edit the title and tags.
- Status pills, tag chips and tappable cards each share one style.
- Frontend module exports are tightened, a no-op Docker Compose setting is removed, and docs are corrected.

### Removed

- Unused schemas and constants, the `WipCard` component, the `react-globe.gl` dependency and an empty frontend Dockerfile.

### Fixed

- `/health` accepts `HEAD`, so uptime monitors report it as up.

## v0.0.9, 2026-05-13

### Added

- Signed-in users can change their password from Settings.
- Uploaded evidence records a SHA-256 hash.
- Error pages show a copyable error digest.
- Image uploads have EXIF and other metadata stripped, and uploads record their provenance.

### Changed

- The `?author=` filter accepts only username characters, which closes a LIKE-injection path.
- UI polish against the design guide, including a clickable trust badge and a report link on the beta banner.
- Back navigation lands on the right page within the app.

### Removed

- Bearer-token authentication; the cookie and CSRF pair is the only way in ([#28](https://github.com/vidithq/vidit/pull/28)).

### Fixed

- A transient `/auth/me` error no longer signs the user out.

## v0.0.8, 2026-05-13

### Fixed

- Dynamic pages no longer return 500 because of the icon font bundling.

## v0.0.7, 2026-05-13

### Fixed

- The icon routes added in [#60](https://github.com/vidithq/vidit/pull/60) no longer return 500 in production and break every page.

## v0.0.6, 2026-05-13

### Changed

- `python-jose` is replaced with `PyJWT`.
- A malformed `bbox` returns 422 instead of returning every row.
- Bounty fulfillment is race-safe and ignores tampered form values.

### Added

- Analysts can follow each other and read a personal timeline.
- Full-text search across geolocations, bounties and analysts.
- Bounties: post footage to geolocate, signal that you are working on it, and fulfill it with a geolocation.
- An admin panel that seeds demo bounties.
- Editable profiles with a bio, an avatar URL and external links.
- A favicon, an Apple touch icon and a web manifest.
- HSTS on every response and an audit log of auth events.

## v0.0.5, 2026-05-11

### Added

- Registration creates an account only after the email address is confirmed.
- Inline images in the proof editor ([#39](https://github.com/vidithq/vidit/pull/39)).
- Forgot-password and email-verification flows ([#41](https://github.com/vidithq/vidit/pull/41)).
- An admin page with invite codes, a trust signal, and soft delete for geolocations and users ([#45](https://github.com/vidithq/vidit/pull/45)).
- A demo data seeder with an admin panel.
- An admin maintenance panel that reaps expired tokens and orphan proof images.

### Removed

- The backend CLI scripts, replaced by the admin page.

### Changed

- The deploy runs `railway up` from the repo root ([#50](https://github.com/vidithq/vidit/pull/50)).
- A `doc-sync` CI workflow fails a PR that changes code without its docs.
- You can resend the confirmation email after losing the pending page.
- Auth pages move to flat URLs such as `/login` ([#41](https://github.com/vidithq/vidit/pull/41)).

### Security

- Authenticated pages no longer fetch third-party assets ([#40](https://github.com/vidithq/vidit/pull/40)).
- Recovery tokens are consumed atomically, so a token cannot be used twice.
- The unguarded invite-code endpoint is removed ([#45](https://github.com/vidithq/vidit/pull/45)).
- Admin search excludes deleted accounts, and login takes the same time whether or not the account exists.

## v0.0.4, 2026-05-06

### Added

- A script that creates an admin user without an invite code ([#36](https://github.com/vidithq/vidit/pull/36)).

### Removed

- The stub report button on `/about` ([#37](https://github.com/vidithq/vidit/pull/37)).

## v0.0.3, 2026-05-06

### Fixed

- The deploy build passes `NEXT_PUBLIC_API_URL` explicitly ([#35](https://github.com/vidithq/vidit/pull/35)).

## v0.0.2, 2026-05-06

### Added

- First public deploy: the frontend at `vidit.app`, the API at `api.vidit.app`, and media on S3 and CloudFront.
- Swappable storage with S3 and local backends ([#18](https://github.com/vidithq/vidit/pull/18)).
- A manual deploy workflow ([#33](https://github.com/vidithq/vidit/pull/33)).
- A closed-beta version badge ([#34](https://github.com/vidithq/vidit/pull/34)).
- An `/about` page ([#32](https://github.com/vidithq/vidit/pull/32)).

### Changed

- The product is renamed Vidit, and the backend builds from a Dockerfile on Railway ([#15](https://github.com/vidithq/vidit/pull/15), [#20](https://github.com/vidithq/vidit/pull/20)).
- The geolocation `analysis` field is renamed `proof` ([#31](https://github.com/vidithq/vidit/pull/31)).
- `CORS_ORIGINS` is set from the environment ([#23](https://github.com/vidithq/vidit/pull/23)).
- The backend refuses to boot with the default `JWT_SECRET` outside localhost.

### Security

- Login and registration rate limits, account lockout, and a hard failure without a JWT secret in production ([#27](https://github.com/vidithq/vidit/pull/27)).
- Session tokens move to an HttpOnly cookie with CSRF protection ([#28](https://github.com/vidithq/vidit/pull/28)).
- Proof content is sanitized on the server ([#30](https://github.com/vidithq/vidit/pull/30)).

### Fixed

- `postgres://` database URLs are normalized for SQLAlchemy 2 ([#21](https://github.com/vidithq/vidit/pull/21)).
- `$PORT` is expanded by the Dockerfile shell ([#22](https://github.com/vidithq/vidit/pull/22)).
- The auth gate matcher is tightened, forwards the invite code, and uses one cookie name ([#25](https://github.com/vidithq/vidit/pull/25)).

## 0.0.1, 2026-05-02

### Added

- Five MVP features on a local PostGIS: invite-only auth, the world map, geolocation submission, the geolocation page and the analyst profile.
- Filters by conflict and tag, a submission rate limit, and the Montserrat font.
- Placeholder pages and work-in-progress markers for upcoming features.
- CI on GitHub Actions for the backend and the frontend ([#4](https://github.com/vidithq/vidit/pull/4)).
