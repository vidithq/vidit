"use client";

import { useState } from "react";

import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { Item } from "@/components/ui/Item";
import { LoadMoreRow } from "@/components/ui/LoadMoreRow";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { eventItem } from "@/components/items";
import type { ReadableError } from "@/lib/errors";
import type { EventListItem } from "@/types";

/** Rows the list shows per **Show more**. */
const PAGE_SIZE = 20;

/**
 * A case's events, in the order they happened, as list `<Item>` rows linking directly to each
 * event page, a page of `PAGE_SIZE` at a time behind the shared **Show more** row. The sequence
 * is already loaded whole, so a page is a slice of it. The rows name no analyst, since the page
 * header names the owner once. Hovering or focusing a row notifies `onHover` so Coverage can
 * highlight its point on the map.
 */
export function CaseItems({
  items,
  loading,
  error,
  onHover,
}: {
  items: EventListItem[];
  loading: boolean;
  error: ReadableError | string | null;
  onHover?: (eventId: string | null) => void;
}) {
  const [shown, setShown] = useState(PAGE_SIZE);

  return (
    <section className="space-y-3">
      <SectionEyebrow
        title={items.length > 0 ? `Events (${items.length})` : "Events"}
        margin="none"
      />

      {error && <ErrorNotice error={error} />}

      {items.length > 0 ? (
        <div className="space-y-2">
          {items.slice(0, shown).map((item) => (
            <div
              key={item.id}
              onMouseEnter={() => onHover?.(item.id)}
              onMouseLeave={() => onHover?.(null)}
              onFocus={() => onHover?.(item.id)}
              onBlur={(event) => {
                if (
                  !(
                    event.relatedTarget instanceof Node &&
                    event.currentTarget.contains(event.relatedTarget)
                  )
                ) {
                  onHover?.(null);
                }
              }}
            >
              <Item variant="list" {...eventItem(item)} analyst={null} />
            </div>
          ))}
          <LoadMoreRow
            walk={{
              hasMore: shown < items.length,
              loadingMore: false,
              loadMore: () => setShown((n) => n + PAGE_SIZE),
              error: null,
            }}
          />
        </div>
      ) : (
        !loading &&
        !error && <EmptyState>No events in this case yet.</EmptyState>
      )}
    </section>
  );
}
