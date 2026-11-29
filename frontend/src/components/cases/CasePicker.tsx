"use client";

import { Fragment, type ReactNode } from "react";
import Link from "next/link";

import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { EmptyState } from "@/components/ui/EmptyState";
import { ItemSearch } from "@/components/ui/ItemSearch";
import { caseItem, type ItemCase } from "@/components/items";

/** Past this many cases the picker offers a search over them by title. */
const FIND_FROM = 6;

/**
 * The owner's cases in an Add to case popover, shared by the event page (one event,
 * a switch per case) and the search page (a selection, an Add per case).
 *
 * Past `FIND_FROM` cases an `<ItemSearch>` finds one by title, and a pick runs `onPick`, the
 * row's own action. The list scrolls inside the popover, which is fixed to the viewport.
 * `renderRow` draws one case; `status` holds the
 * lines under the list (the write's progress, error and result). The footer's *New case*
 * is a link to `newCase`, or a button running it when opening the create page needs a step
 * first (the bulk add parks its selection).
 */
export function CasePicker<T extends ItemCase & { id: string }>({
  items,
  renderRow,
  onPick,
  done,
  emptyHint,
  status,
  newCase,
}: {
  items: T[];
  renderRow: (item: T) => ReactNode;
  onPick: (item: T) => void;
  /** Cases the search leaves out, since the pick already applies to them. */
  done: (item: T) => boolean;
  /** What *New case* does with what is being added, under *No cases yet.* */
  emptyHint: string;
  status?: ReactNode;
  newCase: string | (() => void);
}) {
  return (
    <div className="space-y-3">
      {items.length >= FIND_FROM && (
        <ItemSearch
          options={items}
          minChars={1}
          toItem={(item) => ({ ...caseItem(item), href: undefined })}
          rowKey={(item) => item.id}
          hide={done}
          onPick={onPick}
          placeholder="Find a case"
          aria-label="Find a case"
          emptyText="No case matches."
          hiddenText="Already added."
        />
      )}

      {items.length === 0 ? (
        <EmptyState variant="plain" lead="No cases yet.">
          {emptyHint}
        </EmptyState>
      ) : (
        <div className="max-h-72 space-y-1.5 overflow-y-auto">
          {items.map((item) => (
            <Fragment key={item.id}>{renderRow(item)}</Fragment>
          ))}
        </div>
      )}

      {status}

      {typeof newCase === "string" ? (
        <Link href={newCase} className={buttonClasses("ghost")}>
          <ActionIcon action="newCase" />
          New case
        </Link>
      ) : (
        <Button action="newCase" variant="ghost" onClick={newCase}>
          New case
        </Button>
      )}
    </div>
  );
}
