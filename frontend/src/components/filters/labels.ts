import type { Conflict, EventStatus, Media, Tag } from "@/types";
import type { ActiveFilter } from "./ActiveFilterPills";
import { accountName } from "@/lib/accounts";
import { SOURCE_STATUSES } from "@/lib/api-constants";
import { EVENT_STATUS_META } from "@/lib/eventMeta";
import { formatDate } from "@/lib/format";
import type { Option } from "@/components/ui/OptionSearch";
import { conflictLabel, sortConflicts } from "@/lib/conflicts";
import { searchTypeLabel } from "@/components/items";
import {
  CAPTURE_DEVICE_OPTIONS,
  ROLE_LABELS,
  SOURCE_ROLES,
} from "@/lib/sources";
import {
  DATE_DIMENSIONS,
  DATE_KEYS,
  DIMENSIONS,
  FILTER_GROUPS,
  SHOW_BY_SURFACE,
  SHOW_KINDS,
  datesOffered,
  isStatus,
  offeredDimensions,
  type DateKey,
  type DimensionKey,
  type FilterGroup,
  type FilterPatch,
  type FilterState,
  type Surface,
} from "@/lib/filters";

// The words of the filter model: each value's label, and the removable pill of each active filter.

const MEDIA_LABELS: Record<Media["kind"], string> = {
  image: "Image",
  video: "Video",
};

const SOURCE_STATUS_LABELS: Record<(typeof SOURCE_STATUSES)[number], string> = {
  draft: "Draft",
  published: "Published",
};

function showLabel(value: string): string {
  if (isStatus(value)) return EVENT_STATUS_META[value as EventStatus].label;
  const kind = SHOW_KINDS.find((k) => k === value);
  return kind ? searchTypeLabel(kind) : value;
}

export interface Vocabulary {
  tags: Tag[];
  conflicts: Conflict[];
}

/** The options of a list dimension on a surface, in display order. */
export function dimensionOptions(
  key: DimensionKey,
  surface: Surface,
  vocabulary: Vocabulary,
): Option[] {
  switch (key) {
    case "show":
      return SHOW_BY_SURFACE[surface].map((value) => ({ value, label: showLabel(value) }));
    case "conflict":
      return sortConflicts(vocabulary.conflicts).map((c) => ({ value: c.name, label: conflictLabel(c) }));
    case "tags":
      return [...vocabulary.tags]
        .sort((a, b) => a.name.localeCompare(b.name))
        .map((t) => ({ value: t.name, label: t.name }));
    case "sourceStatus":
      return SOURCE_STATUSES.map((value) => ({ value, label: SOURCE_STATUS_LABELS[value] }));
    case "captureDevice":
      return [...CAPTURE_DEVICE_OPTIONS];
    case "role":
      return SOURCE_ROLES.map((value) => ({ value, label: ROLE_LABELS[value] }));
    case "media":
      return Object.entries(MEDIA_LABELS).map(([value, label]) => ({ value, label }));
    default:
      return [];
  }
}

/** A date window in words: "From 1 Jan 2024", "Until 1 Jan 2025" or "1 Jan 2024 to 1 Jan 2025". */
export function rangeSummary(from: string, to: string): string {
  if (from && to) return `${formatDate(from)} to ${formatDate(to)}`;
  if (from) return `From ${formatDate(from)}`;
  return `Until ${formatDate(to)}`;
}

/** The value a dimension holds, as removable pills: one per picked option in the options' order,
 *  one for a switch that is on (its name alone) and one for an account. */
export function dimensionPills(
  key: DimensionKey,
  surface: Surface,
  state: FilterState,
  vocabulary: Vocabulary,
  onPatch: FilterPatch,
): ActiveFilter[] {
  const { name, control } = DIMENSIONS[key];
  if (control.kind === "options") {
    const options = dimensionOptions(key, surface, vocabulary);
    const values = state[control.field];
    const rank = (value: string) => {
      const at = options.findIndex((o) => o.value === value);
      return at === -1 ? options.length : at;
    };
    return [...values].sort((a, b) => rank(a) - rank(b)).map((value) => ({
      key: `${key}:${value}`,
      filter: name,
      label: options.find((o) => o.value === value)?.label ?? value,
      onRemove: () => onPatch({ [control.field]: values.filter((v) => v !== value) }),
    }));
  }
  if (control.kind === "switch") {
    return state[control.field]
      ? [{ key, label: name, onRemove: () => onPatch({ [control.field]: false }) }]
      : [];
  }
  if (control.field === "author") {
    const author = state.author.trim();
    return author
      ? [{ key, filter: name, label: author, onRemove: () => onPatch({ author: "" }) }]
      : [];
  }
  return state.approvedBy
    ? [{ key, filter: name, label: accountName(state.approvedBy), onRemove: () => onPatch({ approvedBy: null }) }]
    : [];
}

/** A date window as a removable pill, or none while the window is open at both edges. */
export function datePill(key: DateKey, state: FilterState, onPatch: FilterPatch): ActiveFilter[] {
  const { name, from, to } = DATE_DIMENSIONS[key];
  if (!state[from] && !state[to]) return [];
  return [
    {
      key,
      filter: name,
      label: rangeSummary(state[from], state[to]),
      onRemove: () => onPatch({ [from]: "", [to]: "" }),
    },
  ];
}

/** A group's active filters a surface offers, as removable pills in panel order. */
export function groupPills(
  group: FilterGroup,
  surface: Surface,
  state: FilterState,
  vocabulary: Vocabulary,
  onPatch: FilterPatch,
): ActiveFilter[] {
  const offered = offeredDimensions(surface, state.show);
  return [
    ...(group.dates && datesOffered(surface, state.show)
      ? DATE_KEYS.flatMap((k) => datePill(k, state, onPatch))
      : []),
    ...group.dimensions
      .filter((k) => offered.includes(k))
      .flatMap((k) => dimensionPills(k, surface, state, vocabulary, onPatch)),
  ];
}

/** Every active filter a surface offers as a removable pill, in panel order. */
export function activePills(
  surface: Surface,
  state: FilterState,
  vocabulary: Vocabulary,
  onPatch: FilterPatch,
): ActiveFilter[] {
  return FILTER_GROUPS.flatMap((g) => groupPills(g, surface, state, vocabulary, onPatch));
}
