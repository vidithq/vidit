"use client";

import { useId, useMemo, useRef, useState, type ComponentProps } from "react";

import { Button } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Item } from "@/components/ui/Item";
import { ItemSearch, type Found } from "@/components/ui/ItemSearch";
import { LoadMoreRow } from "@/components/ui/LoadMoreRow";
import { PageLoading } from "@/components/ui/PageShell";
import { PopoverPanel } from "@/components/ui/Popover";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { eventItem } from "@/components/items";
import { apiFetchPage } from "@/lib/api";
import {
  dedupeHeldEvents,
  pickerBrowsePath,
  searchPickableEvents,
  type PickableEvent,
} from "@/lib/cases";
import type { EventListItem } from "@/types";

/** The rows in the order the case's page reads them: event date, earliest
 *  first, undated last, then id. Mirrors `services/case_reads.py::chronological_key`,
 *  except its middle keys (`event_time`, `created_at`), which are not on the
 *  card shapes the picker reads, so same-date rows can swap places on save. */
function chronological(events: PickableEvent[]): PickableEvent[] {
  return [...events].sort(
    (a, b) =>
      (a.occurred_date ?? "9999").localeCompare(b.occurred_date ?? "9999") ||
      a.id.localeCompare(b.id),
  );
}

/**
 * The events a case is being written to hold, and the popover search that adds to
 * them. Both the create and the edit page use it, mirroring `CaseItems` on `/cases/[id]`.
 *
 * Clicking **Add event** opens a `PopoverPanel` holding `<ItemSearch>`. With nothing
 * typed, it browses the analyst's collectable events through `GET /events`; a typed query
 * searches through `GET /search` (`type=event`, `author=`). Picking adds to the held list
 * and keeps the popover open for further picks; Escape or an outside click closes it.
 * Neither the popover nor remove writes anything; the page's submit does.
 */
export function EventPicker({
  username,
  events,
  onAdd,
  onRemove,
  matched,
}: {
  /** Whose events the popover lists: the signed-in analyst (a case
   *  holds its owner's own work only). */
  username: string;
  events: PickableEvent[];
  onAdd: (event: PickableEvent) => void;
  onRemove: (eventId: string) => void;
  /** A search match the save adds besides `events`, loaded a page at a time into the held list:
   *  the rows so far, how many the match holds (less the removed), the walk behind **Show more**,
   *  and the removal of one matched row. */
  matched?: {
    rows: PickableEvent[];
    total: number;
    walk: ComponentProps<typeof LoadMoreRow>["walk"] & { loading: boolean };
    onRemove: (eventId: string) => void;
  };
}) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState(false);
  const anchorRef = useRef<HTMLButtonElement>(null);
  const panelId = useId();

  const close = (restoreFocus: boolean) => {
    setOpen(false);
    setTyped(false);
    if (restoreFocus) anchorRef.current?.focus();
  };

  const browse = async (signal: AbortSignal): Promise<Found<PickableEvent>> => {
    const page = await apiFetchPage<EventListItem[]>(pickerBrowsePath(username, null), { signal });
    return {
      rows: page.items,
      note: page.nextCursor ? "Showing your most recent. Search to reach the rest of your catalogue." : null,
    };
  };
  const searchOwn = async (q: string): Promise<Found<PickableEvent>> => {
    const { items, total } = await searchPickableEvents(username, q);
    const capped =
      total > items.length
        ? `Showing ${items.length} of ${total} matches. Refine the search to reach the rest. `
        : "";
    return {
      rows: items,
      note:
        items.length > 0
          ? `${capped}Search reaches your events that carry coordinates; clear the field to see the rest.`
          : null,
    };
  };

  const heldIds = new Set(events.map((e) => e.id));
  const { events: dedupedHeld, count: heldCount } = useMemo(
    () => dedupeHeldEvents(events, matched),
    [events, matched],
  );
  const held = useMemo(() => chronological(dedupedHeld), [dedupedHeld]);
  const matchedLoading = !!matched?.walk.loading && held.length === 0;

  // The row a pick added, scrolled into view once it renders, so the pick shows wherever the
  // list puts it.
  const added = useRef<string | null>(null);
  const revealAdded = (id: string) => (el: HTMLLIElement | null) => {
    if (!el || added.current !== id) return;
    added.current = null;
    el.scrollIntoView?.({ block: "nearest", behavior: "smooth" });
  };

  const add = (event: PickableEvent) => {
    added.current = event.id;
    onAdd(event);
  };
  const remove = ({ id }: PickableEvent) => {
    if (heldIds.has(id)) onRemove(id);
    else matched?.onRemove(id);
  };

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <SectionEyebrow
          title={heldCount > 0 ? `Events (${heldCount})` : "Events"}
          margin="none"
        />
        <div className="inline-flex">
          <Button
            ref={anchorRef}
            action="add"
            variant="ghost"
            aria-haspopup="dialog"
            aria-expanded={open}
            aria-controls={open ? panelId : undefined}
            onClick={() => {
              setTyped(false);
              setOpen((prev) => !prev);
            }}
          >
            Add event
          </Button>
          {open && (
            <PopoverPanel
              id={panelId}
              label="Add events"
              anchorRef={anchorRef}
              onClose={close}
              align="end"
              className="w-[min(24rem,calc(100vw-2rem))]"
            >
              <ItemSearch
                aria-label="Add events"
                placeholder="Search your events"
                autoFocus
                search={searchOwn}
                browse={browse}
                toItem={eventItem}
                rowKey={(row) => row.id}
                hide={(row) => heldIds.has(row.id)}
                onPick={add}
                onQueryChange={(q) => setTyped(q.trim() !== "")}
                keepOpen
                loadingText="Loading your events…"
                emptyText={
                  typed
                    ? "Nothing of yours matches those words. Try fewer words, or clear the field to see your most recent."
                    : "No events to put on a case yet. A case holds your own geolocated and draft events."
                }
                hiddenText="Every event on show is already in this case."
              />
            </PopoverPanel>
          )}
        </div>
      </div>

      {matchedLoading ? (
        <PageLoading variant="compact" />
      ) : held.length > 0 ? (
        <ul className="space-y-2" aria-label="Events in this case">
          {held.map((row) => (
            <li key={row.id} ref={revealAdded(row.id)}>
              <Item
                variant="list"
                {...eventItem(row)}
                analyst={null}
                newTab
                actions={
                  <RemoveButton
                    label={`Remove ${row.title}`}
                    onClick={() => remove(row)}
                  />
                }
              />
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState>No events in this case yet.</EmptyState>
      )}
      {matched && <LoadMoreRow walk={matched.walk} />}
    </section>
  );
}
