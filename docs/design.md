# Design principles and decisions

Vidit composes every surface from shared primitives, and theme and palette preferences repaint them together. Props, sizes, and examples live in [`components/ui/`](../frontend/src/components/ui) and [`components/records/`](../frontend/src/components/records); this page records the rules the code does not state.

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`surface or non-CSS consumer`"]:::spec
    l2["`shared primitive or token`"]:::shared
    l3["`single source of rule`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  subgraph pref [Reader display preferences]
    direction TB
    settings["`**Settings Display**
    theme and accent hue saved to account`"]:::spec
    attr["`**preferences.ts**
    caches choice, stamps data-theme and data-palette`"]:::core
    globals["`**globals.css**
    remaps neutral-* and orange-* Tailwind scales`"]:::core
    settings --> attr --> globals
  end

  canvas["`**lib/palette.ts**, **Map.tsx**
  hex colors for basemap and markers`"]:::spec

  subgraph build [UI composition layers]
    direction TB
    frame["`**PageFrame**, **PageShell**
    column width, rail, sticky top-right actions`"]:::shared
    consts["`**form-styles.ts**, **styles.ts**
    FORM_*, PORTAL_Z, ACCENT_SURFACE, WARNING_CALLOUT`"]:::shared
    ui["`**components/ui/**
    Button, Pill, Input, Card, Overlay, Callout, FloatingHint, Dialog, Item`"]:::shared
    records["`**components/records/**
    RecordShell, LocationCard, SectionHeader, PublishActions, Version*`"]:::shared
    frame --> ui --> records
    consts --> ui
  end

  page["`**Feature widgets & pages**
  domain folders (e.g. TagPicker, LinkListInput, Profile charts)`"]:::spec
  gates["`**ESLint**
  layer DAG and primitive gates`"]:::core

  globals --> ui
  globals --> consts
  attr --> canvas
  records --> page
  ui --> page
  consts --> page
  ui --> gates
  consts --> gates
```

A helper used by only one other shared component and no surface lives inside that component. Exceptions are listed in [Sanctioned one-offs](#sanctioned-one-offs).

## Philosophy

The interface stays spare by default and reveals detail on demand, without dashboard clutter or dark-ops tropes.

1. **Progressive disclosure**: start with the map and points; reveal filters, detail, and tools when requested.
2. **Clarity over aesthetics**: every visual element serves a function.
3. **Neutral and professional**: sober tone, no military-tech tropes.
4. **Controlled density**: move from map, to points, to detail panel, to full proof at the reader's pace.

## Theme

Dark is the default theme (`data-theme="light"` selects light), using uniform backgrounds, opaque panels, and one warm accent. [`preferences.ts`](../frontend/src/lib/preferences.ts) caches display choices per account in `localStorage` and stamps attributes on `<html>`, while [`globals.css`](../frontend/src/app/globals.css) remaps `neutral-*`, `red`, `amber`, and sets `color-scheme`. Two canvas consumers read hex from [`lib/palette.ts`](../frontend/src/lib/palette.ts): the basemap and map markers. Account preferences (`PATCH /users/me/preferences`, see [OpenAPI contract](api.md#openapi-contract)) override browser-cached values on sign-in.

## Colour palette

### Foundation

Dark defaults avoid pure black and white; light remaps the same `neutral-*` scale to a warm grey canvas with dark grey text (`neutral-100` = `#232323`) so large light surfaces do not glare.

| Role | Dark hex | Tailwind | Usage |
|------|----------|----------|-------|
| Background | `#0a0a0a` | `neutral-950` | Global background, behind the map |
| Surface | `#171717` | `neutral-900` | Panels, cards, modals |
| Surface elevated | `#262626` | `neutral-800` | Inputs, interactive elements, hover |
| Border | `#404040` | `neutral-700` | Separators, field outlines |
| Text primary | `#f5f5f5` | `neutral-100` | Titles, primary content |
| Text secondary | `#a3a3a3` | `neutral-400` | Labels, metadata |
| Text muted | `#737373` | `neutral-500` | Placeholders, disabled elements |

### Accent

Orange is the default accent; Settings offers blue, emerald, violet, and rose by remapping `orange-*` via `data-palette`. The accent stays **tinted-on-dark** rather than flat fills:

| Token | Usage |
|------|-------|
| `orange-400` | Interactive text: inline links, button labels, tappable-card hover, status pills |
| `orange-500` | Tinted fills and borders (`bg-orange-500/10`, `/15`, `/20`), solid map points, and state dots |

### Map points

| Role | Color | Usage |
|------|-------|-------|
| Point default | accent `500` | Submitted points |
| Point detected | accent `300` | Draft points (`draft`, distinguished by lightness) |
| Point selected | accent `500` and halo | Selected point |

### Semantic

| Role | Tailwind | Usage |
|------|----------|-------|
| Danger | `red-500` | Errors, field refusals, deletions |
| Success and info | `orange-500` | Confirmations and info notices (`FORM_SUCCESS_BANNER`), distinct from red destructive controls |
| Warning | `amber-500` | Non-blocking caution (`WARNING_CALLOUT` / `<Callout>`) |

## Accent recipe

Compose every accent treatment from [`styles.ts`](../frontend/src/components/ui/styles.ts), [`form-styles.ts`](../frontend/src/components/ui/form-styles.ts), or a primitive:

> If something carries the accent and isn't clickable, it's a bug. If something is clickable and isn't accent, it's a bug.

Carve-outs: navigation chrome stays neutral grey, destructive actions go red, `?` help is neutral, and chart magnitudes use `ACCENT_RAMP` (with `CHART_NEUTRAL` outside the ranking).

1. **Inline link (`TEXT_LINK`)**: accent text in copy or rows; non-navigating dismissals use ghost `<Button>`.
2. **Tappable surface (`TAPPABLE_HOVER`)**: neutral at rest; border and title turn accent on hover.
3. **Buttons (`<Button>`)**: every action; button-styled `<Link>` elements use `buttonClasses(variant)` with `<ActionIcon>`.
4. **Pills (`<Pill>`)**: status and category badges by `tone`; bare tags use neutral `<Pill>` directly.
5. **Active selection (`ACCENT_SURFACE`)**: selected nav rows and options; accent `<Pill>` shares this background.

## Layout

```
┌────┬─────────────────────────────────────────────┐
│    │  Filters │                    │   Detail    │
│rail│  panel   │        MAP         │   panel     │
│    │  (left)  │   (full screen)    │  on click   │
└────┴─────────────────────────────────────────────┘
```

- **Sidebar rail:** left nav (Submit, Feed visible when signed in). Below `sm` it collapses to a drawer ([Phone chrome](#phone-chrome)).
- **Panels:** opaque `neutral-900` (`border-neutral-700`), never glass or blur. When a selected map event fails to load, the detail panel shows an error and Retry instead of a stale event. Loaded [`MapSidePanel`](../frontend/src/components/map/MapSidePanel.tsx) cards act as clickable blocks with a neutral heading and trailing arrow while lifting interactive children (close button, byline, sources, links, proof) to `z-20`, and suppress the outer hover border and arrow highlight while hovering nested source blocks (`data-panel-nested`).

## Typography

- **Fonts:** Montserrat (`--font-sans`, `system-ui` fallback) for interface copy and headings; IBM Plex Mono (`--font-mono`, monospace fallback) for coordinates, hashes, identifiers, and technical metadata.
- **Sizes:** page `h1` `text-xl`; section titles up to `text-lg`; body `text-sm`; labels/meta `text-xs`; micro `text-[11px]`.
- **Weights:** `font-medium` for titles, `font-normal` elsewhere.

## Map

Every map uses [`<Map>`](../frontend/src/components/map/Map.tsx). A profile or case without mappable points omits its map card.

```mermaid
flowchart BT
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`basemap preset`"]:::spec
    l2["`overlay kept across swaps`"]:::shared
    l3["`event pins`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  subgraph stack [Draw order, bottom to top]
    direction BT
    basemap["`**BASEMAP_PRESETS** (Auto, Dark, Light, Streets, Terrain, Satellite)`"]:::spec
    imagery["`**SatelliteOverlays** (NASA GIBS daily imagery & fires, previous UTC day)`"]:::shared
    grid["`**CoordinateGrid**`"]:::shared
    sites["`**SiteLayers** & **layers.ts** (site zones, drawn zone)`"]:::shared
    pins["`**Map.tsx** (event points, clusters, site rings)`"]:::core
    basemap --> imagery --> grid --> sites --> pins
  end
```

**Basemap.** Vidit Dark and Light fork OpenFreeMap (`components/map/styles/LICENSE`). Each preset declares its brightness so point selection halos adapt to the basemap rather than the app theme. Satellite streams Google Map Tiles directly in the browser with dynamic viewport copyright when `NEXT_PUBLIC_GOOGLE_MAP_TILES_API_KEY` is configured, and falls back to EOX Sentinel-2 cloudless 2016 (naming its capture year) otherwise.

- **Sparse labels & Latin priority:** low-zoom views label only countries and capitals; labels prefer Latin names and fall back to local script.
- **Overlays & resilience:** military, airport, and fire overlays take non-accent `MAP_LAYER_COLORS`; an unreachable tile server shows an inline warning without blocking map interaction; `carryOverlays` preserves active overlays across style swaps.
- **Points:** single pins show compact `<Item>` hover previews on fine pointers only; clusters and points crossfade only during zoom transitions.
- **Go to coordinates:** parses lat/lng pairs or Google Maps URLs, keeping invalid input in place with `validate_coordinates` reasons.

**Sites layer.** `SiteLayers` and shared `layers.ts` render [site](#sites) zones below event pins at the end of the date filter window, and join event clusters below zoom 10:

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`map input`"]:::spec
    l2["`shared source`"]:::core
    l3["`rendered layer`"]:::shared
    l1 ~~~ l2 ~~~ l3
  end

  events["`filtered events`"]:::spec
  sites["`site centroids (zoom under 10)`"]:::spec
  source["`**CLUSTER_SOURCE**`"]:::core
  circle["`**clusters** (combined count)`"]:::shared
  ring["`**sites-cluster-ring** (presence indicator)`"]:::shared
  single["`**points-circle** / **sites-point**`"]:::shared
  events --> source
  sites --> source
  source --> circle
  source --> ring
  source --> single
```

- Zones use faint accent fills so inner pins stay readable; the main map never tints zones by latest link effect (shown in previews and panels instead), while a site's own detail map uses a distinct zone hue colored by latest effect.
- Clicking a site opens the same single side-panel slot used for events.
- The contour editor rejects self-intersecting or oversized rings client-side before close ([`api.md`](api.md#sites)).

## Components

### Primitives by job

Each UI job has one primitive. Use it everywhere; lint fails on raw HTML controls or upward layer imports ([Gates](#gates)). Shared UI primitives live in [`components/ui/`](../frontend/src/components/ui), shared record shells and field blocks live in [`components/records/`](../frontend/src/components/records), and domain-only widgets live in their feature folders (`TagPicker` in `event-form/`, `LinkListInput` in `sources/`, `SourceHostBar` / `ActivityHeatmap` / `StatTile` in `profile/`, `WithheldBanner` in `components/`). File paths are relative to `components/ui/`.

| Primitive | Job | File |
|---|---|---|
| `<PageShell>` `stickyActions`, `PageColumns`, `PageLoading`, `PageError` | Page shell and sticky top-right actions | `PageShell.tsx` |
| `<PageFrame>`, `PageCenter` | Page column width and centring | `PageFrame.tsx` |
| `<Card>` (`dense` on event cards) | Panel or section card | `Card.tsx` |
| `<DetailRow>`, `DetailCard`, `DetailPills` | Label and value rows | `DetailRow.tsx` |
| `<SectionEyebrow>` (`toggle`) | Section heading, optional collapse | `SectionEyebrow.tsx` |
| `<Item>` (`compact`, `list`, `card`) | Show an item | `Item.tsx` |
| `<ItemSearch>` | Search items or accounts | `ItemSearch.tsx` |
| `<Combobox>` | Typeahead field | `Combobox.tsx` |
| `<OptionSearch>` (`single` for one value) | Pick from a vocabulary | `OptionSearch.tsx` |
| `<SegmentedControl>`; `<ChoiceRow>` with a label | Pick a view or mode | `SegmentedControl.tsx`, `ChoiceRow.tsx` |
| `<SwatchPicker>` | Pick a colour | `SwatchPicker.tsx` |
| `<Input>`, `Select`, `Textarea` | Text, select, and textarea fields | `Input.tsx` |
| `<DateTimeInput>` | Enter a date, time, or instant | `DateTimeInput.tsx` |
| `<FieldLabel>` | Field label | `FieldLabel.tsx` |
| `<FieldHelp>` | Field help (`?`) | `FieldHelp.tsx` |
| `<CharCounter>` | Capped text counter | `CharCounter.tsx` |
| `<IncompleteFormAnnouncer>` | Announce a blocked submit | `IncompleteFormAnnouncer.tsx` |
| `<ToggleRow>` on `<Switch>` | Toggle a setting | `ToggleRow.tsx`, `Switch.tsx` |
| `<Button>` (`action` or `icon`), `buttonClasses`, `ACTION_ICONS` | Button, icon button, button-styled link | `Button.tsx` |
| `<IconLink>` | Icon-only link | `IconLink.tsx` |
| `<RemoveButton>`, `<Pill onRemove>` (`ACTION_ICONS.remove`) | Remove (minor, immediate) | `RemoveButton.tsx` |
| `<ConfirmButton>` (`ACTION_ICONS.delete`) | Delete or revoke (important) | `ConfirmButton.tsx` |
| `<ConfirmDialog>` | Confirm with input, from a menu, or on form warnings | `ConfirmDialog.tsx` |
| `<CopyButton>` | Copy a value | `CopyButton.tsx` |
| `<ActionMenu>` | Open an action menu | `ActionMenu.tsx` |
| `<Popover>`, `PopoverPanel` | Anchored panel | `Popover.tsx` |
| `<Tooltip>` | Tooltip | `Tooltip.tsx` |
| `<FloatingHint>` (behind `Tooltip` and `FieldHelp`) | Anchored hint bubble | `FloatingHint.tsx` |
| `<Overlay>` (`media`, `dialog`, `sheet`) | Modal backdrop, sheet, or lightbox frame | `Overlay.tsx` |
| `<Dialog>` | Open a modal dialog | `Dialog.tsx` |
| `<Pill>` (`tone`) | Status, tag, or chip | `Pill.tsx` |
| `<CountBadge>` | Missing-condition count beside a control | `CountBadge.tsx` |
| `<Dot>` | New-content dot | `Dot.tsx` |
| `<Callout>` (`WARNING_CALLOUT`) | Non-blocking caution banner | `Callout.tsx` |
| `<ErrorNotice>`, `<FieldError>` | Error or field error | `ErrorNotice.tsx` |
| `<EmptyState>` | Empty list or first run | `EmptyState.tsx` |
| `<LoadMoreRow>`, `<SeeAllLink>` | Show more, See all | `LoadMoreRow.tsx` |
| `<HorizontalScroller>` | Horizontal item row with paging | `HorizontalScroller.tsx` |
| `<NumberedSteps>` | Reference steps | `NumberedSteps.tsx` |
| `<ProgressSteps>` | Live workflow steps | `ProgressSteps.tsx` |
| `<WalkthroughCard>` | Interactive onboarding coachmark | `Walkthrough.tsx` |
| `<LinkRow>` | Icon, label, and value link row | `LinkRow.tsx` |
| `<IconTile>` | Tile with icon, note, and preview | `IconTile.tsx` |
| `<OutboundLink>`, `AppLink` | Leave the site | `OutboundLink.tsx` |
| `<SourceLabel>` | Source URL as its host | `SourceLabel.tsx` |
| `<LegalLinks>` | Legal notice, terms and privacy links | `LegalLinks.tsx` |
| `<Avatar>` | User picture | `Avatar.tsx` |
| `<AvatarStack>` | Overlapping pictures | `AvatarStack.tsx` |
| `<AuthorByline>` | Author line | `AuthorByline.tsx` |
| `<BrandMark>` | Vidit brand mark (`accent` or `monochrome`) | `BrandMark.tsx` |
| `XGlyph`, `GitHubGlyph`, `DiscordGlyph`, `AzimutGlyph` | Brand marks (X, GitHub, Discord, Azimut) | `BrandGlyphs.tsx` |
| `<FileManager>` | Upload one file | `FileManager.tsx` |
| `<MediaGallery>` | Media grid with lightbox | `MediaGallery.tsx` |
| `<MediaLightbox>` | Full media viewer | `MediaLightbox.tsx` |
| `<VideoPlayer>` | Play a video | `VideoPlayer.tsx`, `video/VideoPlayerCore.tsx` |
| `<MediaDownloadButton>` | Download a media file | `MediaDownloadButton.tsx` |
| `<GraphicContentGate>` | Hide graphic media until asked | `GraphicContentGate.tsx` |
| `<GifSplit>` | GIF split into frames | `GifSplit.tsx` |
| `<TileNotice>` | Missing-file notice in a tile | `TileNotice.tsx` |
| `FORM_*`, `LABEL_TEXT`, `LIST_TILE` | Form classes | `form-styles.ts` |
| `ACCENT_SURFACE`, `TEXT_LINK`, `WARNING_CALLOUT`, `PORTAL_Z`, and the other constants | Accent, link, floating, and z-index classes | `styles.ts` |
| `<TimelineScrubber>` | Pick a filter date range | `../filters/TimelineScrubber.tsx` |
| `<FilterPanel>` in `FilterCard` or `FilterSheetBar` | Filter a list | `../filters/FilterPanel.tsx` |
| `<ShareControl>` | Copy link and OSA export | `../share/ShareControl.tsx` |
| `<RecordShell>`, `<RecordSubtitle>`, `<RecordTypePill>`, `<DraftPill>`, `<LocationCard>`, `<SectionHeader>`, `<PublishActions>`, `<Version*>` | Shared record shell, header badges, and blocks | `../records/` |

#### Gates

`npm run lint` ([`eslint.config.mjs`](../frontend/eslint.config.mjs)) fails on:

- removal or trash icons imported from `lucide-react` outside `Button.tsx` (allowing close/state `X` in the explicit UI close/state files);
- native `<select>`, `<textarea>`, date/time `<input>` elements outside `Input.tsx`, and `confirm()`;
- text `<Button>` calls without `action` or `icon`, and `buttonClasses` links without `<ActionIcon>`;
- layer violations (`types` -> `lib` -> `hooks` / `contexts` -> `components/ui` -> `components/records` -> features -> `app`), domain imports in `components/ui/`, non-event record imports from `event/` or `event-form/` instead of `components/records/`, missing explicit `useEffect` dependency arrays, and calls to raw `fetch`, formatting, `localStorage`, or object URL helpers outside `lib/api.ts`, `lib/format.ts`, `lib/clientStorage.ts`, and `lib/files.ts`.

### Build on shared primitives

Compose new UI from existing `ui/`, `records/`, and style tokens (`cn` merges class overrides cleanly); adding a new shared primitive is a maintainer decision ([`AGENTS.md`](../AGENTS.md#conventions)).

- **Labels:** place `<FieldHelp>` outside `<label>` so accessible names contain only the label text. Event and source field metadata share canonical key order (`EVENT_FIELDS` in `lib/eventMeta.ts`, `SOURCE_FIELDS` in `lib/sources.ts`).
- **Usernames:** display Vidit usernames bare without `@`; reserve `@` for linked X or GitHub accounts and X post authors.
- **Tooltips & floating elements:** touch taps never leave `<Tooltip>` open, except where the tooltip carries the sole label (approval stamp, count badge). Popovers, menus, comboboxes, and `<FloatingHint>` bubbles use [`useAnchoredPosition`](../frontend/src/hooks/useAnchoredPosition.ts) in a portal with unified z-index tokens (`PORTAL_Z.overlay` / `PORTAL_Z.floating` in `styles.ts`) so overflow ancestors never clip them and map panes never overlap them.
- **Missing conditions:** place red `<CountBadge>` beside a button rather than inside it so clicking remains interactive.
- **Long lists & steps:** append lists in place with `<LoadMoreRow>` (**Show more**) or link previews via **See all**. Reference guides use `<NumberedSteps>`; live workflows use `<ProgressSteps>` (with real ratios or spinners, never fake animations).

#### Media

- `<VideoPlayer>` wraps media-chrome web components independently of Tailwind specificity.
- `<MediaDownloadButton>` downloads cross-origin media via blob/API helpers because plain `<a download>` navigates on foreign origins.
- Event and assist previews show the first visible source's image or a paused frame from its video. If that source has no file, they show the first available proof image or video frame. Later sources never supply the preview. [Event thumbnails](../backend/app/services/thumbnails.py) follow this rule for every card and case mosaic. Feed cards fit the entire proof image to keep annotations visible.
- `<GraphicContentGate>` gates flagged files per source on detail views and per event on card slots.

#### Items

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`surface or payload`"]:::spec
    l2["`adapter`"]:::shared
    l3["`shared item`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  payloads["`events, feed, search, sites, cases, sources, detections`"]:::spec
  adapters["`**components/items.tsx** (eventItem, siteItem, caseItem, sourceItem, searchHitItem, draftItem)`"]:::shared
  item["`**Item** (ItemMedia, title, detail, state badge)`"]:::core
  variants["`**compact** (pickers, dialogs), **list** (pages), **card** (feed)`"]:::spec

  payloads --> adapters --> item --> variants
```

`<Item>` is the single list presentation across records and analysts, built via adapters in [`components/items.tsx`](../frontend/src/components/items.tsx) with whole-card link or button targets.

#### Controls

- Active controls carry the accent; disabled controls and inert links turn neutral grey `<Button>`.
- Icon-only navigating links use `<IconLink>` rather than buttons nested inside anchors.
- `<Switch>` handles boolean toggles; `<SegmentedControl>` switches modes/views; `<OptionSearch>` picks vocabulary terms (hiding suggestions once a value is selected, placing `includeEnded` in the open dropdown footer and below while active, and showing `single` picks inline inside the input with optional trailing clear); `<Select>` picks form-owned list positions.
- `<Overlay>` provides the shared portal backdrop and corner controls for `media` lightboxes, `dialog` modals, and `sheet` drawers. `<Dialog>` composes `<Overlay variant="dialog">` as a neutral modal shell; `<ConfirmDialog>` sets initial focus on **Cancel** and handles confirmations that need input, open from a closing menu, or surface non-blocking form warnings on action click. In-place deletions use `<ConfirmButton>`.

#### Outbound links

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`surface`"]:::spec
    l2["`primitive`"]:::shared
    l3["`classifier`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  surfaces["`**ProofBody**, **ProfileHeader**, **SourceLabel**, **OriginBadge**, **LockedHint**, **ArchivedCopies**, **LinkedAccounts**, **LinkRow**`"]:::spec
  link["`**OutboundLink**`"]:::shared
  kind["`**linkKind** (lib/outbound.ts)`"]:::core
  internal["`next/link (same tab)`"]:::shared
  known["`target=_blank (new tab)`"]:::shared
  unknown["`**Dialog** confirmation with full URL`"]:::shared

  surfaces --> link --> kind
  kind -->|vidit.app| internal
  kind -->|KNOWN_HOSTS| known
  kind -->|other host| unknown
```

Render every absolute http(s) URL through [`<OutboundLink>`](../frontend/src/components/ui/OutboundLink.tsx); raw external `<a>` tags are blocked in review. Unknown hosts open a confirmation dialog showing the full URL; user-authored links carry `ugc`. Keep `KNOWN_HOSTS` in [`lib/outbound.ts`](../frontend/src/lib/outbound.ts) as narrow as possible and exclude open redirectors.

#### Source blocks

Reading views render `<SourceBlock>` and forms render `<SourceEditor>` inside `<SourcesRow>`. `<SourceBlock>` renders the title (or position fallback) in a neutral `<SourceHeader>`, shows an accent **Draft** `<Pill>` in its header actions when the live head is a `v0` draft (`is_draft`), omits `Posted` when no link carries a post time, drops empty optional rows, and links persisted non-site sources to `/sources/[id]` by default via a stretched cover link while keeping interactive controls at `z-20` (`linkToSource={false}` disables the link on `/sources/[id]` and site sources). Persisted blocks with links or media offer a compact OSA export menu in the card header (suppressed with `hideExport` where the page header owns export), and `<ArchivedCopies>` shows an archive icon per link (accent when archived, muted when absent; never service logos). `<ArchiveSnapshotField>` validates allowed snapshot hosts inline via `<FieldError>` and surfaces snapshots that visibly archive another link (`mismatchedArchiveSnapshots` and `<SnapshotMismatchList>`) in the form's action-click confirmation dialog rather than inline while editing. `<SourcesField>` pairs `<SourcePickerPopover>` (**Attach existing**, browsing `scope=mine` and searching `scope=public` inside `<PopoverPanel>` and `<ItemSearch>`) beside **Add a source**, replacing a lone blank draft on attach. Event forms (`EventEditForm` and `/submit?mode=single`) run `useEventSourcesProbe` in the background against `POST /sources/probe` for new sources, owner `v0` draft sources, and edited `v1+` sources (excluding read-only slots and sources already attached to the event) with no inline `<Callout>` banner while editing. When matches exist on publish, [`<EventSourceMatchesDialog>`](../frontend/src/components/sources/SourceProbeMatches.tsx) opens a `<ConfirmDialog>` rendering [`<SourceProbeMatches>`](../frontend/src/components/sources/SourceProbeMatches.tsx) (grouped under **Your sources** and **Other analysts**, with compact `<Item>` links opening in a new tab and one-click **Cite this source** buttons, labelled per source slot when multiple slots exist) beside **Cancel** and **Publish anyway**, combining any duplicate hits, mismatched archived snapshots, or draft source notices in the same dialog. Clicking **Cite this source** loads the matched head and replaces that slot in place while keeping its role and position, closing the dialog once no matched slots remain; when replacing an owner-owned `v0` draft source, the write sends `replaces_draft_source_id` so saving removes the unused `v0` row. `<SourceEditor>` edits the title in `<SourceHeader>` (or suppresses it with `hideTitleField` when `PageShell`'s `titleField` edits the title), pairs Role and Capture device on one row (`variant="source"` omits Role), and uses `LinkListInput` to hide secondary columns and **Add a link** while a link row is blank. On the event page, a source that cites a superseded version carries `sourceVersionPills` in its header: an accent **Draft** `<Pill>` for `v0` or a neutral **Version M** `<Pill>` for `v1+`, paired with a warning `<Pill>` **Version N is current** that links to the current version. In an event form, `<SourcesField>` shows such a source, and a source another analyst owns, read-only as a `<SourceBlock>` (`readOnlySource`) under one `<Callout>` that holds one line and the actions. The line reads **This event cites version M, which cannot be edited.** for an earlier version, **Only {username} edits this source.** for another analyst's source, and **This event cites version M of a source only {username} edits.** for both, and an earlier version adds **View the current version**, a link to the source page that opens in a new tab. **Use version N** (`action="continue"`) loads the current version and puts it in the same place with the same role; the form's **Publish version N** writes the swap. **Duplicate to my sources** (`action="duplicate"`) creates the analyst's duplicate (`POST /sources/{id}/duplicate`) of the version shown and puts it in the same place with the same role as an editable `<SourceEditor>`, whose header actions carry `<Pill tone="neutral">Duplicate of {username}'s source, media reused</Pill>`. A read-only source keeps its role editable through `SourceRoleSearch` in the `<SourceBlock>` `roleControl` slot, and its move and remove controls.

### Page chrome

Main-app routes compose [`<PageShell>`](../frontend/src/components/ui/PageShell.tsx) (all except `/`, `/map`, `(auth)/*`, and `app/error.tsx`), giving one container x-position, narrower mobile gutters with top clearance for the menu chip, drill-in `back` navigation (`skipBackRecord` on redirect routes), and top-right `stickyActions` with popovers that never shift layout. Record detail pages (`/events/[id]`, `/sources/[id]`, `/sites/[id]`, `/cases/[id]`, and event or site version pages) share [`<RecordSubtitle>`](../frontend/src/components/records/RecordBadges.tsx) under the page title: the author byline, a neutral `<RecordTypePill>` fed by `ITEM_KINDS`, and any non-normal status or subtype pill (`Draft` via shared `<DraftPill>`, `Closed`, or `SiteKindPill`). Guide pages (`/guide`, `/guide/*` behind auth via `proxy.ts` and `guide/layout.tsx`, plus public `/methodology`, `/import`, and `/bot`) render server-side with `PageShell` and `Card`.

#### Guides

[`/guide`](../frontend/src/app/guide/page.tsx) is the signed-in Guides hub (gated by [`proxy.ts`](../frontend/src/proxy.ts) and [`guide/layout.tsx`](../frontend/src/app/guide/layout.tsx)), the landing page after registration confirmation and linked from the `Guides` rail entry (`auth: true`, active across `/guide`, `/guide/*`, `/methodology`, `/import`, and `/bot`). Each guide appears once on `/guide` across **Start here** (3 steps) and **Workflows** (up to 4 cards, hiding Assist when disabled), followed by an **Interactive tutorials** launcher. Public reference guides (`/methodology`, `/import`, and `/bot`) use [`<PublicGuideShell>`](../frontend/src/components/auth/PublicGuideShell.tsx) (Back falls back to `/guide` signed in and `/` signed out) and wrap cross-links to gated `/guide/*` pages in [`<SignedInOnly>`](../frontend/src/components/auth/SignedInOnly.tsx) so signed-out readers never hit a login bounce. [`/guide/tour`](../frontend/src/app/guide/tour/page.tsx) covers orientation, what is public, reading an event, and peer approvals via three annotated screenshots (`<Shot>`) backed by [`shots.json`](../frontend/src/app/_shots/shots.json); [`/guide/submit`](../frontend/src/app/guide/submit/page.tsx), [`/guide/assist`](../frontend/src/app/guide/assist/page.tsx), and [`/guide/records`](../frontend/src/app/guide/records/page.tsx) cover publishing and drafts, Assist runs and outcomes, and Sources, Sites, and Cases. Workflow pages link to their matching guide via `PageShell`'s optional `guideHref` book icon beside the title (hidden signed out on public pages like `/search` and `/assist/[id]`). Opt-in interactive walkthroughs (`<WalkthroughCard>` + [`useWalkthrough`](../frontend/src/hooks/useWalkthrough.ts), persisted per account in [`lib/tutorialPreference.ts`](../frontend/src/lib/tutorialPreference.ts)) launch via `?tour=1` on `/assist` and `/submit?mode=single`, plus one contextual `assist-shots` walkthrough on first multi-shot video import (respecting `useHelpHidden`). Keep existing heading ids stable (`/guide/tour#layout`, `/guide/tour#visibility`, `/guide/tour#reading-an-event`, `/guide/tour#working-with-others`, `/guide/submit#prepare`, `/guide/submit#statuses`, `/guide/submit#after-publish`, `/guide/assist#overview`, `/guide/assist#workspace`, `/guide/assist#outcomes`, `/guide/assist#bot`, `/import#detection`, `/import#archive`, `/import#paste`, `/import#bot`, `/import#osa`, `/guide/records#overview`, `/guide/records#sources`, `/guide/records#sites`, `/guide/records#cases`), match visible labels in `shots.json`, and remember `/methodology` embeds baked step numbers 1 to 4 in its diagram asset.

#### Right rail

```mermaid
flowchart TB
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef page fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef state fill:#fdf3e7,stroke:#b8661a,color:#7a430f

  subgraph legend [Legend]
    direction LR
    l1["`layout shell`"]:::core
    l2["`shared filter UI`"]:::shared
    l3["`route`"]:::page
    l4["`viewport behavior`"]:::state
    l1 ~~~ l2 ~~~ l3 ~~~ l4
  end

  pages["`**Feed, Search**`"]:::page
  shell["`**PageShell rail=…** (PageFrame column=wide, PageWithRail)`"]:::core
  wide["`**lg+:** sticky right rail`"]:::state
  narrow["`**below lg:** hidden rail`"]:::state
  bar["`**FilterSheetBar**`"]:::shared
  sheet["`**Overlay sheet**`"]:::shared
  list["`filtered list`"]:::state

  pages --> shell
  shell --> wide
  shell --> narrow --> bar -->|Filters| sheet --> list
```

#### Filter panel

```mermaid
flowchart TB
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef page fill:#eef1fb,stroke:#4a5fa5,color:#33417a

  subgraph legend [Legend]
    direction LR
    l1["`single filter model`"]:::core
    l2["`shared UI`"]:::shared
    l3["`surface host`"]:::page
    l1 ~~~ l2 ~~~ l3
  end

  model["`**lib/filters.ts** (DIMENSIONS, KIND_DIMENSIONS, FILTER_GROUPS)`"]:::core
  labels["`**labels.ts**`"]:::shared
  panel["`**FilterPanel** (What, When, Source, Who)`"]:::shared
  controls["`**TimelineScrubber**, **PropertyRow**, **ToggleRow**`"]:::shared
  card["`**FilterCard** (collapsed shows active pills)`"]:::shared
  hosts["`**MapFilters** (lg+), **right rail** (lg+), **FilterSheetBar** (below lg)`"]:::page

  model --> labels --> panel
  model --> panel
  panel --> controls
  panel --> card --> hosts
```

[`lib/filters.ts`](../frontend/src/lib/filters.ts) defines dimensions in one order across all surfaces, hiding only what a surface's endpoint cannot serve. Collapsed groups and cards always render active filter pills without counts or helper text. Search and Feed store filters in URL params; Map holds them in memory. When Show has no selections, everything visible renders; selecting options narrows to those kinds.

#### Phone chrome

| Width | Nav | Back control |
|---|---|---|
| Below `sm` | Off-canvas drawer from top-left menu chip | In the chip |
| `sm` to `lg` | Fixed 56px rail | Above title |
| `lg` up | Fixed rail | Left gutter |

Full-bleed pages paint edge to edge with `dvh`: floating controls apply safe-area insets as margins; edge-hugging drawers, bottom sheets, and overlays apply them as padding; below `sm`, date inputs yield to the native OS picker.

#### One event, four surfaces, two writes

Events share [`RecordShell`](../frontend/src/components/records/RecordShell.tsx), [`SectionHeader`](../frontend/src/components/records/SectionHeader.tsx), [`LocationCard`](../frontend/src/components/records/LocationCard.tsx), [`PublishActions`](../frontend/src/components/records/PublishActions.tsx), and `Version*` components with Cases and Sites via [`EventShell`](../frontend/src/components/event/EventShell.tsx):

```mermaid
flowchart TB
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff
  classDef store fill:#0b5c5b,stroke:#083f3e,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`surface`"]:::spec
    l2["`shared component`"]:::shared
    l3["`write endpoint`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  canonical["`**/events/{id}** (live)`"]:::spec
  history["`**/events/{id}/history** (VersionHistory)`"]:::spec
  vn["`**/events/{id}/vN** (noindex)`"]:::spec
  panel["`map side panel`"]:::spec

  body["`**EventShell** (**RecordShell**) + **eventPageSlots**`"]:::shared
  snap["`**snapshotToEventView** (EventSnapshotRead)`"]:::shared
  actions["`**useEventActions** (VersionSelector, ShareControl, approvals)`"]:::shared
  form["`**EventEditForm** (/events/{id}/edit)`"]:::shared

  ver["`**POST /events/{id}/versions**`"]:::core
  rows[("`events + event_versions`")]:::store

  canonical --> body
  vn --> snap --> body
  canonical --> actions
  history --> vn
  canonical -->|History| history
  actions --> form
  panel --> canonical
  form --> ver --> rows
```

#### Event layout

[`EventShell`](../frontend/src/components/event/EventShell.tsx) composes [`<RecordShell>`](../frontend/src/components/records/RecordShell.tsx) and [`EventLayout`](../frontend/src/components/event/EventLayout.tsx) (which mounts `<SectionHeader>` slots for proof, location, and details). Main column carries evidence (`Sources`, `Proof`); side column carries context (`LocationCard`, `Details`, `Linked sites`). On forms, `LinkedSitesField` collapses behind `<SectionEyebrow toggle>` when empty and defers fetching nearby sites until opened. Only the pinned top-right action bar stays sticky on scroll, preceding the title in tab order. On forms, **Title** (`TitleField`) replaces the heading at the same visual size, and the Details card omits an Author row because the header byline credits every geolocator.

#### Event actions and approvals

Every record read page follows one left-to-right header action order with no overflow menu: `[Version]` -> `[Record CTA]` -> `[Edit]` -> `[Share]` -> `[Report / Admin moderate / Sign out]`. [`useEventActions`](../frontend/src/components/event/useEventActions.tsx) applies this order on events, and the source page applies it with `VersionSelector`, **Duplicate to my sources** as its record call to action, `Edit`, `ShareControl`, admin `Withhold`/`Restore`, and `Report`. [`useTakedown`](../frontend/src/components/admin/useTakedown.tsx) gives the site and source pages their admin `Withhold`/`Restore` icon: `Withhold` is an icon `<ConfirmButton>` that confirms in place, and `Restore` is an icon `<Button>` that acts at once. The event order is `VersionSelector`, `Add to case` (`<Popover>`), workflow CTAs (`Accept`/`Decline`), `Edit`, `ShareControl`, and `Report`.

- **Share and OSA export:** [`<ShareControl>`](../frontend/src/components/share/ShareControl.tsx) copies the link in one click (labelled **Copy link**) without `onExport` (sites, profiles, non-exportable events). When `onExport` is provided (exportable events, cases, sources), the same `Share` icon opens a `<Popover>` pairing **Copy link** (with caveat confirmation when set) with **Export OSA JSON** and **Export OSA package**. Exportable events require published visibility (or owner/admin), coordinates, and at least one source link or media file.
- **Version selector:** renders on every published event (even single-version or retracted ones) so history is always reachable. It lists every version from the first to the latest and ends with **History**, unless the record supplies `stored` (the source page: the versions its detail lists) or no `historyHref`.
- **Edit and destructive actions:** destructive owner actions live only on edit surfaces alongside the write button, never on read pages. An edit form leaves going back to the page's back arrow and carries no **Cancel**. Closing an event uses one terminal *Close* flow with a required public reason on `/events/{id}/edit`, where site linking also lives. [`CloseEventDialog`](../frontend/src/components/event/CloseEventDialog.tsx) loads `GET /events/{id}/close-preview`, lists unused owner sources with a per-source `<Switch>` (on by default for `draft` events and off for `geolocated` events), and lists sources that stay with their foreign owner or citing events and cases.
- **Co-geolocator credit:** active co-geolocators open a compact `Geolocators` `<Popover>` inline beside `EventByline` to review credited analysts or **Leave**.
- **Approvals:** sit under the pinned row without a card border and scroll normally; the `Approvals` section holds the stamps, then **Approve** and **Decline** (**Approve** always asks for confirmation) and **Request approval** (`<Popover>`) in one row.

#### The owner edit form

[`EventEditForm`](../frontend/src/components/event-form/edit/EventEditForm.tsx) adapts `/events/{id}/edit` to row status (`draft` publishes to v1; `geolocated` publishes **Publish version N** via [`PublishActions`](../frontend/src/components/records/PublishActions.tsx) with version note popover). Writes post the loaded `version_no` to reject stale concurrent edits. On published events, byline changes act immediately without creating a version; on unpublished rows, picked invitees join the publish transaction. On a `draft` event carrying owner-owned `v0` sources, clicking **Publish geolocation** opens a `<ConfirmDialog>` listing the draft sources that move to version 1 alongside the event (with citation counts when available), or includes that list inside [`<EventSourceMatchesDialog>`](../frontend/src/components/sources/SourceProbeMatches.tsx) when source probe matches exist or inside [`<PublishCitingEventsDialog>`](../frontend/src/components/sources/PublishCitingEventsDialog.tsx) when an edited shared owned source also has other published `citing_events`. When the owner edits the content of a shared owned source on `/events/{id}/edit` or `/submit` and `GET /sources/{id}` returns other published `citing_events`, `<PublishCitingEventsDialog>` opens before the write.

#### Version history and single versions

`/events/{id}/history` composes `<VersionHistory>` and `<VersionRow>` (each row is a single link with plain-text byline); `/events/{id}/vN` renders the canonical page fed by `EventSnapshotRead` without action controls, headed by `<VersionBanner>` (composing `<Callout>`).

### Geolocation assist

A shot is a part of the video that detection finds between two cuts. A clip is a part of the video that the analyst keeps for the run: one or more adjacent shots, or a start and end time set by hand.

The source editor keeps the original video beside the detected shots. Select several shots by dragging across them, or set start and end times in **Edit clips**. Multiple shots require an explicit selection. If detection fails or finds no cuts, the full video stays selected and the analyst can still trim it.

The source editor takes links to X, public Telegram, TikTok, and Facebook posts. **Add source** imports the files of another post, and the editor groups the files by post. A run includes all attached photos and one active video. Switching videos preserves each selection. The confirmation shows which media and clips will be submitted. The run page lists the clips in the **Source** card.

Analysts can launch an opt-in four-step spotlight walkthrough across **Source**, **Context**, **Location**, and **Start geolocation** via `/assist?tour=1` from [`/guide/assist`](../frontend/src/app/guide/assist/page.tsx) (`<WalkthroughCard>` + [`useWalkthrough`](../frontend/src/hooks/useWalkthrough.ts), persisted per account in [`lib/tutorialPreference.ts`](../frontend/src/lib/tutorialPreference.ts)). On first multi-shot video import (unless `?` help is hidden), a contextual `assist-shots` walkthrough explains shot selection and clip editing. Workflow pages link directly to their guide through `PageShell`'s optional `guideHref` book icon beside the page title.

On unresolved runs, the main column presents **Assist output · Not human-verified** (concise conclusion, visual clues, optional blocker, imagery layers, camera bearing, and an embedded pinless **Suggested search area** map when a search lead exists), a separate **Next step** card, and a separate **Places checked** card grouped into **Lead**, **Inconclusive**, and **Ruled out** (folding beyond three ruled-out entries). Cards avoid internal horizontal divider lines: separate concepts live in separate cards. The sticky side column holds **Submitted input** (source media, link, clips or analyzed clip), optional **Submitted context**, and the submitted search area or target location.

A succeeded `area` or `none` run offers one secondary action, **New run from this media** (**Adjust target** on `prove`). Any signed-in user with Assist access can follow up on a public run. Reusing a previous run reloads its video with automatic shot detection and keeps **Add source** available. **Start geolocation** stays disabled with a count badge explaining the missing change until the analyst modifies the clip, source, context, or location. Retry preserves the suggested circle, including radii outside the range for a new search. [Assist results](data-model.md#geolocation-assist-results) defines the outcomes.

### Feed

```mermaid
flowchart TB
  classDef page fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`feed route`"]:::page
    l2["`shared primitive`"]:::shared
    l3["`cursor API`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  filters["`Following toggle + filter panel (URL synced)`"]:::shared
  walk["`**useCursorList** + **LoadMoreRow infinite**`"]:::shared
  api["`**GET /feed**`"]:::core
  cards["`**Item variant=card** (or EmptyState / ErrorNotice Retry)`"]:::page

  filters --> walk --> api --> cards
```

The feed shows activity from all analysts by default and interleaves geolocations, drafts and public assist runs. A run enters at creation and links to its result. **Following** matches the run author. **Show** can select **Assist runs** alone or alongside event statuses. Runs also match **Author**, **Added** and **Media**. Event-specific filters leave runs out. The OSA export covers events only.

### Public profile

[`/profile/{username}`](../frontend/src/app/profile/[username]/page.tsx) presents the analyst portfolio without a right rail (`Avatar` + handle H1, `LinkedAccounts` icons below the metadata line, optional owner drafts queue, coverage map, insights, cases, sources, recent submissions, assist runs). The profile shows the first five public assist runs the viewer can read. **See all** opens the same search by author, newest first. Header actions follow the unified record order: `Follow` (visitors), `Edit` (owner), `<ShareControl>`, and `Sign out` (owner). Follower and following counts open one shared dialog with `<SegmentedControl>`. Insights (`SourceHostBar`, `ActivityHeatmap`, `StatTile` in `components/profile/`) count only live `geolocated` and `draft` work by month. Edit mode edits only bio, header, and linked accounts with **Save** pinned top right.

### Cases

A case groups one analyst's `geolocated` and `draft` events ordered by date alongside collected sources. [`<CaseShell>`](../frontend/src/components/cases/CaseShell.tsx) composes `<RecordShell>` and `<PageColumns stickySide>`, and [`app/cases/[id]/page.tsx`](../frontend/src/app/cases/[id]/page.tsx) pins `Edit` (owner), [`<ShareControl>`](../frontend/src/components/share/ShareControl.tsx) with OSA export, and `Report` (non-owners). `CaseCoverage` frames all mappable events on one map, highlights the hovered or focused row from `CaseItems`, and opens the event on pin click; `CaseItems` links each row directly to its event page, and `CaseSources` renders collected sources read-only as list `<Item>` rows (hidden when empty). On `/cases/new` and `/cases/[id]/edit`, `EventPicker` manages held events with an **Add event** popover, `CaseSourcesField` manages existing sources with `<SourcePickerPopover>` (**Add source**, committed atomically via `source_ids`), `/cases/[id]/edit` holds `<ConfirmButton>` **Delete this case** beside **Publish changes** in `PublishActions`, and `AddToCasePanel` and `BulkAddToCasePanel` reuse `CasePicker`.

### Sites

[`SiteBody`](../frontend/src/components/sites/SiteBody.tsx), [`SiteLocation`](../frontend/src/components/sites/SiteLocation.tsx), [`SiteEditForm`](../frontend/src/components/sites/SiteEditForm.tsx), and [`SiteSourceEditor`](../frontend/src/components/sites/SiteSourceEditor.tsx) compose `<RecordShell>`, `<SectionHeader>`, `<LocationCard>`, `<PublishActions>`, `<ShareControl>`, `<SourceBlock>`, `<SourceEditor>`, and `components/records/Version*` (`VersionSelector`, `VersionBanner`, `VersionHistory`, `VersionRow`). Top-right actions hold `VersionSelector`, `Edit` (owner), `ShareControl`, admin `Withhold`/`Restore`, and `Report` (non-owners). Only the owner edits a site or redraws contours; any signed-in analyst on a live site gets **Add source** in the `Sources` section header and **Link event** in the `Linked events` section header. `ShowOnMap` stays an icon-only ghost button (`ACCENT_SURFACE`, `aria-pressed="true"`, title `On the map` when active) so card header width stays fixed. `/sites/new` checks contour overlaps (`POST /sites/overlaps`) in the background and confirms any overlapping sites (as compact `<Item>` links opening in a new tab with kind and share details) and mismatched archived snapshots together in a single `<ConfirmDialog>` on **Publish site** (**Cancel** and **Publish anyway**). `/sites/[id]/edit` confirms any drawn contours that predate the current contour together with any mismatched archived snapshots and the optional `<VersionNotePanel>` in a single `<ConfirmDialog>` on **Publish version N** (**Cancel** and **Publish anyway**). `/sites/[id]/sources/new` confirms mismatched archived snapshots in a `<ConfirmDialog>` on **File the source** (**Cancel** and **File anyway**). None of these site forms render inline warning callouts while editing.

### Sources

[`/sources/[id]`](../frontend/src/app/sources/[id]/page.tsx) reads publicly (while [`proxy.ts`](../frontend/src/proxy.ts) keeps `/sources/new` and `/sources/[id]/edit` behind auth) in a 65:35 `PageColumns` layout: the subtitle pairs the owner byline, a neutral **Source** `<Pill>`, and an accent **Draft** `<Pill>` when `is_draft` is true (no status pill on `v1+` sources); the main column renders `<SourceBlock wide hideHeader hideExport linkToSource={false}>` with `SHA-256` and `Added` rows, and the sticky side column lists `Cited by` (visible events and cases, expandable past 5) as `<Item variant="list">` rows with media thumbnails, where an event row citing another version ends its detail line with **Cites draft** (for `v0`) or **Cites version N**. Across list surfaces (`/search`, profile sources, source picker, cases), `sourceItem` renders the same accent **Draft** `<Pill>` on `v0` sources alongside any citation count pill. Top-right `stickyActions` hold `VersionSelector` (hidden on a single-version `v0` draft), **Duplicate to my sources** (`<Button icon action="duplicate" variant="ghost">`, for a signed-in reader who does not own the source, on a source that is not withheld; it duplicates the source and opens the duplicate's page), `Edit` (owner), `ShareControl` with OSA export, admin `Withhold`/`Restore`, and `Report` (readers other than the owner, whom the page knows by the owner's username). An admin opens the page of a withheld source, which shows a `<WithheldBanner>`. `VersionSelector` lists every version that `versions` returns, newest first (labelling `v0` as **Draft**), each linking to its own page, plus **History** linking to [`/sources/[id]/history`](../frontend/src/app/sources/[id]/history/page.tsx). A superseded version (`head_id` set) opens with `<VersionBanner>`, using the draft banner copy on `v0` and version numbers on `v1+`; as on an earlier version of an event, its only action is `VersionSelector`. [`SourceForm`](../frontend/src/components/sources/SourceForm.tsx) composes `<PageShell column="reading">`, `<TitleField>`, and `<SourceEditor variant="source" hideTitleField>`; both modes put a `<PublishActions>` button in `stickyActions` that carries a `<CountBadge>` naming **A link or file** while the source has neither (the `sourceFloor` check the submit runs) and announces it through `<IncompleteFormAnnouncer>`; in edit mode the form also mounts Delete beside the publish button: `<ConfirmButton>` when `can_delete` is true and the source has no citations, or `<RemoveButton confirms>` opening a danger `<ConfirmDialog>` listing the owner's cases the delete removes it from and other analysts' events and cases that keep their own copy, or a `<Dialog>` explaining why deletion is blocked and linking to the blocking owner events when `can_delete` is false. When editing a `v0` draft source, the button reads **Publish source** and skips the `<VersionNotePanel>` popover; when citing events or cases exist, or when background `POST /sources/probe` finds matching public sources, clicking **Publish source** opens a `<ConfirmDialog>` summarizing the draft impact (citing draft events stay in draft; citing cases follow version 1) and any grouped `<SourceProbeMatches>` matches (**Your sources** and **Other analysts**, compact `<Item>` links opening in a new tab), or includes both inside `<PublishCitingEventsDialog>` when edited content also affects published owner `citing_events`; otherwise it submits directly to validate `v0` to `v1` even with no field edits. When editing a `v1+` source, the button reads **Publish version N** when `next_version_no` differs from `version_no` and **Publish changes** for a graphic-flag-only edit; a first click on **Publish version N** that changes the content opens the optional `<VersionNotePanel>` note popover, as on an event, unless the dialog below opens instead. A publish that changes the content while the owner has published events citing the source (`citing_events`) opens [`<PublishCitingEventsDialog>`](../frontend/src/components/sources/PublishCitingEventsDialog.tsx) (shared across `/sources/[id]/edit`, `/events/[id]/edit`, and `/submit`), rendering a `<Dialog>` titled **Publish to your events too?** on source edits (or **Publish to your other events too?** on event forms): one `<Item variant="list">` per event built by `eventItem` (all included, with the card's selected outline) whose detail line ends with **Cites version N** and, when the event has approvals, **Approved by K**, a `<Switch>` in the card's `actions` slot named **Include** followed by the event title, the `<VersionNotePanel>` note, which is required when an event is included, and **Cancel**, **Publish source only** (or **Publish this event only** on event forms) and, while at least one event is included, **Publish source and K events** (or **Publish with K other events** on event forms), which carries a `<CountBadge>` naming **Version note** while the note is empty; below `sm` the buttons stack; on create and `v0` draft edits, `useSourceProbe` probes public sources via `POST /sources/probe` in the background and opens a click-time `<ConfirmDialog>` with `<SourceProbeMatches>` (**Cancel** and **Publish anyway**) when matches exist at submit time, combining any mismatched archived snapshots (`mismatchedArchiveSnapshots`) in the same dialog (or inside `<PublishCitingEventsDialog>`, or alongside `<VersionNotePanel>` on `v1+` edits). A **New source version** notification reads **{username} published version N of a source you cite**, with N the version that write published, and opens the source page; the analyst moves each of their events to the new version with **Use version N** in that event's edit form. [`SourcesSection`](../frontend/src/components/sources/SourcesSection.tsx) previews an analyst's sources on their profile.

### Search

[`/search`](../frontend/src/app/search/page.tsx) replaces the page title with the query input, syncs `q`, `type`, `status`, `source_status`, and other filters in URL params, fetches `GET /search/sections` (top 5 per kind in fixed order without section counts) when multiple kinds or none are active, `GET /search` for single-kind cursor paging, and `GET /search/dates` for timeline histograms. Search matches public assist runs by title, source URL or author handle. **Show** lets readers browse **Assist runs** without a query and filter them by **Author**, **Media** and **Added**. Exact handle matches rank first, deselected event filters clear automatically, and the **Source status** filter (`draft` or `published`, included by default with both when unset) appears in the `Source` group whenever sources are in scope.

### Share cards

[`app/_og/`](../frontend/src/app/_og) generates 1200x630 PNG preview cards server-side via `_og/card.tsx` (15-minute cache; missing rows get the not-found card, and failed or rate-limited reads fall back to an uncached site-default card). Media fetches accept only `NEXT_PUBLIC_MEDIA_HOST` (over HTTPS) or the API origin, falling back to monograms or blank mosaic tiles on refusal.

### Email

Every email uses [`email_layout.py`](../backend/app/services/email_layout.py) with inline styles ([`engineering.md`](engineering.md#email)): light default layout, plain text Vidit header beside the mark, and solid `orange-700` CTA buttons.

### Buttons

[`<Button>`](../frontend/src/components/ui/Button.tsx) uses tinted accent paint for clickable controls (`primary` filled tint, `secondary` outline, `ghost` text), grey when disabled, and filled red only on the armed step of `<ConfirmButton>`.

#### Destructive actions

The action's impact picks the control rather than the surface:

- Minor immediate removals take `ACTION_ICONS.remove` (`<RemoveButton>`, `<Pill onRemove>`).
- Important deletions or revocations take `ACTION_ICONS.delete` behind [`<ConfirmButton>`](../frontend/src/components/ui/ConfirmButton.tsx), using `<ConfirmDialog>` only when input is needed or inside an `<ActionMenu>`.

[`eslint.config.mjs`](../frontend/eslint.config.mjs) rejects any other removal icon from `lucide-react`.

#### Action icons

ESLint enforces `action` or `icon` on every text `<Button>` and `<ActionIcon>` on `buttonClasses` links. Non-obvious label mappings in `ACTION_ICONS`: `accept` (Done, Close contour), `add` (Create token), `delete` (Revoke, Purge detected, Remove, Close event), `hide` (Withhold), `import` (Choose different file, Create the draft), `less`/`more` (Manage), `publish` (every button labelled Publish), `remove` (Clear, Start over, Decline, Withdraw), `review` (Drafts queue), `show` (Restore, Graphic cover, Open event), `unsubscribe` (Turn off).

### Forms

`/submit` opens a chooser grouped under **Import** (`OSA file`, `Bulk import`, `From an X post`) and **New** (`Geolocation`, `Source`, `Site`, `Case`), backed by a draft across reloads. The **Needs** pills of a **New** card name the fields its form requires, in the words of the form's count badge; the `Geolocation` card reads them from `missingEventFields` on a blank form. Events reuse [`useEventWrite`](../frontend/src/components/event-form/useEventWrite.ts) and [`PublishActions`](../frontend/src/components/records/PublishActions.tsx):

```mermaid
flowchart TB
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`validation step`"]:::spec
    l2["`form state`"]:::shared
    l3["`write controller`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  state["`**useEventForm**`"]:::shared
  write["`**useEventWrite**`"]:::core
  gate["`reset -> conflict check -> field floor (red outlines) -> upload/snapshot guard -> extraCheck`"]:::spec
  arm["`in-place arm / version note / onSuccess route`"]:::shared

  state --> write --> gate --> arm
```

Forms never use required asterisks or disabled submit buttons; clicking reveals missing-field outlines via `<CountBadge>` and `<IncompleteFormAnnouncer>`, and publishing arms in place when no confirmation dialog applies. `/submit?mode=single` runs `useDuplicateProbe` silently in the background and surfaces possibly related geolocations (`DuplicateMatchesList`), source probe matches, and mismatched archived snapshots together in a single action-click `<ConfirmDialog>` when clicking **Publish geolocation** (**Cancel** and **Publish anyway**), with no inline preventive warning banners while editing. `DetailsFields` renders imported provenance as a read-only `<DetailRow>` with a non-clickable `OriginBadge` pill (showing `[𝕏] Bot` / `[𝕏] Archive` visually with an `sr-only` `X ` prefix). On `SourceEditor`, a stored graphic flag shows `<LockedHint>admin only to unset</LockedHint>`. Draft review at `/profile/{username}/drafts` (protected by `proxy.ts`, with `/detections` and `/detections/review` redirecting there) mounts a borderless `ReviewQueueBar` toolbar opening a `PopoverPanel` on `sm+` and `<Overlay variant="sheet">` below `sm` keyed by `?id=`, and conflict/tag pickers surface suggested top choices first.

`/submit?mode=osa` ([`OsaImportCard`](../frontend/src/components/osa/OsaImportCard.tsx)) renders a single `<FileManager>` dropzone at rest with no pinned actions or conflict picker. Picking a single-event file stages bundled media and hands off to `/submit?mode=single` with a dismissible status banner and `<Callout>` warnings above the form. Picking a case or multi-event file switches the shell to a wide 65:35 `<PageColumns stickySide>` preview showing case headers with a `Case` pill and a separate **Description** card (when non-empty), event rows with a single [media preview](#media), unattached sources (excluding sources already referenced by an event) under **Sources (N)** as `<Item variant="list" kind="source">`, a conditional **Default conflict** `<OptionSearch>` card above **Import summary** (opening with a **File** row), and top-right **Choose another file** and **Import** actions. Picking a sources-only file stays in the reading column with **Choose another file**, **Submit an event**, and **Import as sources**.

### Rich text

```mermaid
flowchart LR
  classDef spec fill:#eef1fb,stroke:#4a5fa5,color:#33417a
  classDef shared fill:#e3f2f1,stroke:#0f7b7a,color:#0b5c5b
  classDef core fill:#0f7b7a,stroke:#083f3e,stroke-width:3px,color:#ffffff

  subgraph legend [Legend]
    direction LR
    l1["`value in transit`"]:::spec
    l2["`client helper`"]:::shared
    l3["`server sanitizer`"]:::core
    l1 ~~~ l2 ~~~ l3
  end

  editor["`**RichTextEditor** (BlockNote) + POST /uploads (purpose=proof)`"]:::shared
  text["`**htmlText** (lib/proofHtml.ts)`"]:::shared
  sanitize["`**sanitize.py** (nh3 allowlist, safe_link_href, _safe_image_src)`"]:::core
  render["`**renderProof** (components/records/ProofBody.tsx) + **ProofImage**`"]:::shared

  editor --> sanitize --> render
  editor --> text
```

`<RichTextEditor>` restricts BlockNote to server-allowed blocks, stages proof images immediately via `POST /uploads` (`purpose=proof`), and renders sanitized HTML through [`components/records/ProofBody.tsx`](../frontend/src/components/records/ProofBody.tsx) (`renderProof`) and [`lib/proofHtml.ts`](../frontend/src/lib/proofHtml.ts) (`htmlText`, `isSafeLinkHref`, `isSafeImageSrc`).

### Errors

`lib/errors.ts` (`readResponse`, `readError`) preserves human-readable backend messages and translates transport or validation errors for `useApiResource`, `useCursorList`, and `useMutation`, rendered via `<ErrorNotice>` (without Retry on 4xx refusals) or `<FieldError>`.

### Field help (`?`)

[`FieldHelp`](../frontend/src/components/ui/FieldHelp.tsx) uses registry keys for concept-once `?` explanations inside `<FloatingHint>`, hidden via Display settings; native `title` attributes belong only on icon-only controls.

### Sanctioned one-offs

- **`<Card dense>` on proof blocks:** [`ProofBlock`](../frontend/src/components/event/EventDetailBody.tsx) and the proof editor in [`EventFormFields.tsx`](../frontend/src/components/event-form/EventFormFields.tsx) wrap `<RichTextEditor bare>` / rendered proof in `<Card dense>` (`p-4` instead of default `p-5`) with focus and error outlines.
- **Admin tooling:** [`admin/ActionReceipt.tsx`](../frontend/src/components/admin/ActionReceipt.tsx) and [`admin/AdminCharts.tsx`](../frontend/src/components/admin/AdminCharts.tsx) use lighter admin-local framing and charts on `ACCENT_RAMP` without creating shared `ui/` primitives. `/admin` uses a full-width `PageShell` with four `<SegmentedControl>` tabs (`Overview`, `Assist`, `Analysts`, `Moderation`). In [`EventActionsPanel`](../frontend/src/components/admin/EventActionsPanel.tsx), choosing **Hard delete (GDPR)** shows a second `<SegmentedControl>` with **Delete unused sources** (the default) and **Keep them in the owner's sources**, and the delete receipt lists the deleted sources and the kept sources with their reason.
- **Share cards (`app/_og/`):** server-rendered Satori PNGs compose `_og/card.tsx` directly because Satori lacks Tailwind class and browser CSS support.

## What we avoid

- Heavy glow, neon, pulse effects
- Gradients
- Glass / blur
- Decorative icons
- Long or showy animations
- Too many distinct colours; one accent hue only
- Information overload on the default view
