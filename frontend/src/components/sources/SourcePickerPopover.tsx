"use client";

import { useId, useMemo, useRef, useState } from "react";

import { sourceItem } from "@/components/items";
import { Button, type ButtonAction } from "@/components/ui/Button";
import { ItemSearch, type Found } from "@/components/ui/ItemSearch";
import { PopoverPanel } from "@/components/ui/Popover";
import { listSources, type StandaloneSourceListItem } from "@/lib/sources";

const FETCH_LIMIT = 12;

export function SourcePickerPopover({
  onSelect,
  attachedIds = [],
  disabled = false,
  align = "start",
  label = "Attach existing",
  action = "link",
  keepOpen = false,
}: {
  onSelect: (source: StandaloneSourceListItem) => void;
  attachedIds?: string[];
  disabled?: boolean;
  align?: "start" | "end";
  label?: string;
  action?: ButtonAction;
  keepOpen?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState(false);

  const anchorRef = useRef<HTMLButtonElement>(null);
  const panelId = useId();

  const attachedSet = useMemo(() => new Set(attachedIds), [attachedIds]);

  const close = (restoreFocus: boolean) => {
    setOpen(false);
    setTyped(false);
    if (restoreFocus) anchorRef.current?.focus();
  };

  const browse = async (signal: AbortSignal): Promise<Found<StandaloneSourceListItem>> => {
    const res = await listSources({ scope: "mine", limit: FETCH_LIMIT }, signal);
    const rows = res.items ?? [];
    return {
      rows,
      note:
        (res.total ?? rows.length) > rows.length
          ? "Showing your recent sources. Type to search all public sources."
          : null,
    };
  };

  const search = async (
    q: string,
    signal: AbortSignal,
  ): Promise<Found<StandaloneSourceListItem>> => {
    const res = await listSources({ q, scope: "public", limit: FETCH_LIMIT }, signal);
    const rows = res.items ?? [];
    return {
      rows,
      note:
        (res.total ?? rows.length) > rows.length
          ? `Showing ${rows.length} of ${res.total} matches. Refine the search to reach the rest.`
          : null,
    };
  };

  return (
    <div className="inline-flex">
      <Button
        ref={anchorRef}
        action={action}
        variant="ghost"
        disabled={disabled}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-controls={open ? panelId : undefined}
        onClick={() => {
          setTyped(false);
          setOpen((prev) => !prev);
        }}
      >
        {label}
      </Button>

      {open && (
        <PopoverPanel
          id={panelId}
          label="Attach existing source"
          anchorRef={anchorRef}
          onClose={close}
          align={align}
          className="w-[min(22rem,calc(100vw-2rem))]"
        >
          <ItemSearch
            placeholder="Find a source"
            aria-label="Find a source"
            minChars={1}
            autoFocus
            browse={browse}
            search={search}
            rowKey={(source) => source.id}
            hide={(source) => attachedSet.has(source.id)}
            toItem={(source) => ({ ...sourceItem(source), href: undefined })}
            onQueryChange={(q) => setTyped(q.trim() !== "")}
            onPick={(source) => {
              onSelect(source);
              if (!keepOpen) close(true);
            }}
            keepOpen={keepOpen}
            loadingText="Searching sources…"
            emptyText={
              typed
                ? "No matching sources."
                : "No recent sources. Type to search all public sources."
            }
            hiddenText="Already attached."
          />
        </PopoverPanel>
      )}
    </div>
  );
}
