"use client";

import { useState, type ReactNode } from "react";
import { Plus } from "lucide-react";

import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { Item, type ItemData } from "@/components/ui/Item";
import { ItemSearch } from "@/components/ui/ItemSearch";
import { LoadMoreRow } from "@/components/ui/LoadMoreRow";
import { Pill } from "@/components/ui/Pill";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { OptionSearch } from "@/components/ui/OptionSearch";
import { useMutation } from "@/hooks/useMutation";
import { siteItem } from "@/components/items";
import {
  LINK_EFFECTS,
  LINK_EFFECT_LABELS,
  SITE_KIND_LABELS,
  formatDistance,
  type LinkEffect,
  type SiteSuggestion,
} from "@/lib/sites";
import { PageLoading } from "@/components/ui/PageShell";

/** How many suggestions show before **Show more**. */
const SUGGESTIONS_SHOWN = 4;

const EFFECT_OPTIONS = LINK_EFFECTS.map((value) => ({ value, label: LINK_EFFECT_LABELS[value] }));

/** One pickable row of a link picker: a site to link the event to, or an event to link to the
 *  site. */
export interface LinkCandidate {
  id: string;
  /** The compact item the search rows and the pick show, linking nowhere. */
  item: ItemData;
  /** What a suggestion chip adds to the name: the kind and the distance. */
  meta: string;
}

/** The suggestions a picker offers before any search. */
export interface LinkSuggestions {
  label: string;
  /** Null while they load. */
  rows: LinkCandidate[] | null;
}

/** A site as the pickers list it: its name, then its kind and how far it lies from the event. */
export function siteCandidate(s: SiteSuggestion): LinkCandidate {
  const where =
    s.distance_m === null
      ? null
      : s.distance_m === 0
        ? "event inside the zone"
        : `${formatDistance(s.distance_m)} from the event`;
  return {
    id: s.id,
    item: { ...siteItem(s), place: where, href: undefined },
    meta: [SITE_KIND_LABELS[s.kind], where].filter(Boolean).join(" · "),
  };
}

/** The suggestions of a link picker as neutral chips, the first few, then one **Show more**.
 *  Nothing renders when there is none: the search follows. */
export function LinkSuggestionPills({
  suggestions,
  onPick,
}: {
  suggestions: LinkSuggestions;
  onPick: (picked: LinkCandidate) => void;
}) {
  const [all, setAll] = useState(false);
  const { label, rows } = suggestions;
  if (rows?.length === 0) return null;
  return (
    <div className="space-y-2">
      <p className="text-xs text-neutral-500">{label}</p>
      {rows === null ? (
        <PageLoading variant="compact" />
      ) : (
        <>
          <ul className="flex flex-wrap gap-1.5" aria-label={label}>
            {(all ? rows : rows.slice(0, SUGGESTIONS_SHOWN)).map((s) => (
              <li key={s.id} className="max-w-full">
                <Pill tone="neutral" title={s.meta} onClick={() => onPick(s)}>
                  <Plus size={12} aria-hidden />
                  {s.item.title}
                  <span className="font-normal opacity-70">{s.meta}</span>
                </Pill>
              </li>
            ))}
          </ul>
          <LoadMoreRow
            walk={{
              hasMore: !all && rows.length > SUGGESTIONS_SHOWN,
              loadingMore: false,
              loadMore: () => setAll(true),
              error: null,
            }}
          />
        </>
      )}
    </div>
  );
}

/** The name search of a link picker. Its rows sit under their own heading, since a site found
 *  by name may lie past the suggestions' distance. */
export function LinkSearch({
  label,
  placeholder,
  search,
  onPick,
}: {
  label: string;
  placeholder: string;
  search: (q: string, signal: AbortSignal) => Promise<LinkCandidate[]>;
  onPick: (picked: LinkCandidate) => void;
}) {
  return (
    <ItemSearch
      aria-label={label}
      placeholder={placeholder}
      search={search}
      toItem={(row) => row.item}
      rowKey={(row) => row.id}
      onPick={onPick}
      heading="Search results"
      emptyText="No match."
    />
  );
}

/** The effect of one link, unpicked until the analyst says what the event shows. */
export function EffectControl({
  value,
  onChange,
  "aria-label": ariaLabel,
}: {
  value: LinkEffect | "";
  onChange: (effect: LinkEffect) => void;
  "aria-label": string;
}) {
  return (
    <OptionSearch
      single
      aria-label={ariaLabel}
      placeholder="Search effects"
      options={EFFECT_OPTIONS}
      selected={value ? [value] : []}
      onChange={(next) => {
        if (next[0]) onChange(next[0] as LinkEffect);
      }}
    />
  );
}

/** The shared fields of site linking, used by both `LinkDialog` and the event actions popover. */
export function LinkFormFields({
  intro,
  pickLabel,
  suggestions,
  searchLabel,
  searchPlaceholder,
  search,
  picked,
  onPick,
  effect,
  onEffectChange,
  extra,
}: {
  intro: ReactNode;
  /** The pick's name: Site, Event. */
  pickLabel: string;
  suggestions?: LinkSuggestions;
  searchLabel: string;
  searchPlaceholder: string;
  search: (q: string, signal: AbortSignal) => Promise<LinkCandidate[]>;
  picked: LinkCandidate | null;
  onPick: (picked: LinkCandidate | null) => void;
  effect: LinkEffect | "";
  onEffectChange: (effect: LinkEffect) => void;
  extra?: (picked: LinkCandidate) => ReactNode;
}) {
  return (
    <>
      <p className="text-xs text-neutral-400">{intro}</p>

      <div className="space-y-2 pt-1">
        <FieldLabel label={pickLabel} />
        {picked ? (
          <Item
            variant="compact"
            {...picked.item}
            actions={
              <RemoveButton label={`Remove ${picked.item.title}`} onClick={() => onPick(null)} />
            }
          />
        ) : (
          <>
            {suggestions && <LinkSuggestionPills suggestions={suggestions} onPick={onPick} />}
            <LinkSearch
              label={searchLabel}
              placeholder={searchPlaceholder}
              search={search}
              onPick={onPick}
            />
          </>
        )}
      </div>

      <div className="space-y-2 pt-1">
        <FieldLabel label="What the event shows at the site" concept="link_effect" />
        <EffectControl
          aria-label="Effect on the site"
          value={effect}
          onChange={onEffectChange}
        />
      </div>

      {picked && extra?.(picked)}
    </>
  );
}

/**
 * The dialog of the pages' link actions, on `ConfirmDialog`: an event's owner picks a site from
 * the event page, or one of their events from a site page. The suggestions, when the caller has
 * some (the sites near the event), show as chips, any other pick comes from the search, and the
 * pick shows as a compact `<Item>` with a remove control. The effect has no default: the analyst says what
 * the event shows. `extra` renders under the effect once a pick is made (the offer to file the
 * event's satellite sources).
 */
export function LinkDialog({
  title,
  intro,
  pickLabel,
  suggestions,
  searchLabel,
  searchPlaceholder,
  search,
  extra,
  onLink,
  onClose,
}: {
  title: string;
  intro: ReactNode;
  /** The pick's name: Site, Event. */
  pickLabel: string;
  suggestions?: LinkSuggestions;
  searchLabel: string;
  searchPlaceholder: string;
  search: (q: string, signal: AbortSignal) => Promise<LinkCandidate[]>;
  extra?: (picked: LinkCandidate) => ReactNode;
  onLink: (picked: LinkCandidate, effect: LinkEffect) => Promise<unknown>;
  onClose: () => void;
}) {
  const [picked, setPicked] = useState<LinkCandidate | null>(null);
  const [effect, setEffect] = useState<LinkEffect | "">("");
  const link = useMutation(() => onLink(picked!, effect as LinkEffect), {
    fallback: "The link failed. Try again.",
    onSuccess: onClose,
  });

  return (
    <ConfirmDialog
      title={title}
      confirmLabel="Link"
      confirmAction="link"
      busyLabel="Saving…"
      busy={link.loading}
      confirmDisabled={!picked || !effect}
      error={link.error}
      onConfirm={() => void link.run()}
      onCancel={onClose}
    >
      <LinkFormFields
        intro={intro}
        pickLabel={pickLabel}
        suggestions={suggestions}
        searchLabel={searchLabel}
        searchPlaceholder={searchPlaceholder}
        search={search}
        picked={picked}
        onPick={setPicked}
        effect={effect}
        onEffectChange={setEffect}
        extra={extra}
      />
    </ConfirmDialog>
  );
}
