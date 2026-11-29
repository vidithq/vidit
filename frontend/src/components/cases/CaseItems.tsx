"use client";

import { useState } from "react";
import Link from "next/link";

import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { Item } from "@/components/ui/Item";
import { LoadMoreRow } from "@/components/ui/LoadMoreRow";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { eventItem } from "@/components/items";
import type { ReadableError } from "@/lib/errors";
import { profileSearchHref } from "@/lib/search";
import type { EventListItem } from "@/types";
import { ErrorNotice } from "@/components/ui/ErrorNotice";

/** Rows the list shows per **Show more**. */
const PAGE_SIZE = 20;

/**
 * A case's items, in the order the events happened, as list `<Item>` rows, a
 * page of `PAGE_SIZE` at a time behind the shared **Show more** row. The sequence is already
 * loaded whole, so a page is a slice of it. The rows name no analyst, since the
 * page header names the owner once.
 *
 * **The list is the step control.** A click on a row moves the Coverage section to that item,
 * and the current row wears the accent border. A step past the rows shown (a shared link, the
 * map, the arrow keys) opens the pages down to it. A row carries one gesture for owner and
 * visitor alike: the title is plain text, and the event's page is reached from the Coverage
 * section's Event row.
 *
 * The header's one link is the owner's own catalogue in search, since an event joins a
 * case from its own page. The sentence under the eyebrow names that and the edit page's
 * picker (also where an item leaves); this page only reads the set.
 */
export function CaseItems({
  ownerUsername,
  items,
  isOwner,
  loading,
  error,
  step,
  onStep,
}: {
  ownerUsername: string;
  items: EventListItem[];
  isOwner: boolean;
  loading: boolean;
  error: ReadableError | string | null;
  /** The item the reader stands on, 1-based. */
  step: number;
  onStep: (step: number) => void;
}) {
  const [shown, setShown] = useState(PAGE_SIZE);
  const visible = Math.max(shown, Math.ceil(step / PAGE_SIZE) * PAGE_SIZE);

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="basis-56 grow min-w-0 space-y-1">
          <SectionEyebrow title="Events" margin="none" />
          <p className="text-xs text-neutral-500">
            Ordered by event date and time, earliest first. Pick a row to show it on the map.
            {isOwner &&
              " An event joins a case from its own page, or from the picker on the edit page."}
          </p>
        </div>
        {isOwner && (
          // No status filter, unlike the profile's "Show more": an unconfirmed
          // detection can still go on a case.
          <Link
            href={profileSearchHref(ownerUsername)}
            className={buttonClasses("secondary", {
              className: "shrink-0 whitespace-nowrap",
            })}
          >
            <ActionIcon action="search" />
            Your geolocations
          </Link>
        )}
      </div>

      {error && <ErrorNotice error={error} />}

      {items.length > 0 ? (
        <div className="space-y-2">
          {items.slice(0, visible).map((item, index) => (
            <Item
              key={item.id}
              variant="list"
              {...eventItem(item)}
              analyst={null}
              selected={index + 1 === step}
              onSelect={() => onStep(index + 1)}
              selectLabel={`Read this case from ${item.title}`}
            />
          ))}
          <LoadMoreRow
            walk={{
              hasMore: visible < items.length,
              loadingMore: false,
              loadMore: () => setShown(visible + PAGE_SIZE),
              error: null,
            }}
          />
        </div>
      ) : (
        !loading &&
        !error && (
          <EmptyState>
            Nothing on this case yet.{" "}
            {isOwner
              ? "Open one of your geolocations and add it from there."
              : "The analyst has not put anything on it."}
          </EmptyState>
        )
      )}
    </section>
  );
}
