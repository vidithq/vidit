"use client";

import { useState, type ReactNode } from "react";
import { Plus, Upload } from "lucide-react";

import { ICON_TAP_STEP } from "@/components/ui/Button";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { GraphicContentGate } from "@/components/ui/GraphicContentGate";
import { Overlay } from "@/components/ui/Overlay";

export interface FileManagerItem {
  key: string;
  /** In `grid` it fills a uniform thumbnail tile; in `stack` it is the tile (a caller-defined file card). */
  content: ReactNode;
  /** Omit for a non-removable item. */
  onRemove?: () => void;
  removeLabel?: string;
  /** Enlarged rendering shown in a lightbox when the tile is clicked. Omit for an inert item. */
  viewContent?: ReactNode;
  viewLabel?: string;
  /** Extra lightbox controls (a download), beside its close button. */
  viewActions?: ReactNode;
  /** Cover the tile with `GraphicContentGate` so the lightbox is unreachable until confirmed. */
  gated?: boolean;
}

interface FileManagerProps {
  item: FileManagerItem | null;
  /** Omit for read-only (no drop zone, no remove). */
  onAddFile?: (file: File) => void;
  accept: string;
  addLabel: string;
  addHint?: string;
  /** `grid`: one full-width thumbnail tile. `stack`: file card in a column. */
  layout?: "grid" | "stack";
}

/**
 * Single-file staging UI: drop zone (click + drag-drop), hidden file input, remove button, and
 * optional lightbox preview.
 */
export function FileManager({
  item,
  onAddFile,
  accept,
  addLabel,
  addHint,
  layout = "grid",
}: FileManagerProps) {
  const grid = layout === "grid";

  // Held here so the remove button and the view trigger stay siblings (no `stopPropagation`).
  const [viewing, setViewing] = useState(false);

  const onInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    // Reset so re-picking the same file still fires onChange.
    e.target.value = "";
    if (file) onAddFile?.(file);
  };

  // The 24px circle sits in a tile corner, where a near miss opens the lightbox, hence the phone floor.
  const removeButton = (onClick: () => void, label: string) => (
    <RemoveButton
      label={label}
      onClick={onClick}
      iconSize={13}
      className={`absolute top-1 right-1 ${ICON_TAP_STEP} sm:size-6 rounded-full bg-neutral-950/80 hover:bg-neutral-950`}
    />
  );

  const tileBody = (it: FileManagerItem) => {
    const body = it.viewContent ? (
      <button
        type="button"
        onClick={() => setViewing(true)}
        aria-label={it.viewLabel ?? "View"}
        className="absolute inset-0 h-full w-full cursor-zoom-in"
      >
        {it.content}
      </button>
    ) : (
      it.content
    );
    // Outside the trigger: the reveal control is a button, and nesting buttons is invalid.
    return it.gated ? (
      <GraphicContentGate variant="compact">{body}</GraphicContentGate>
    ) : (
      body
    );
  };

  const lightbox =
    viewing && item?.viewContent ? (
      <Overlay
        label={item.viewLabel ?? "View"}
        actions={item.viewActions}
        onClose={() => setViewing(false)}
      >
        {item.viewContent}
      </Overlay>
    ) : null;

  const dropzone =
    onAddFile && !item ? (
      <label
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          const dropped = e.dataTransfer.files?.[0];
          if (dropped) onAddFile(dropped);
        }}
        className={
          grid
            ? "flex aspect-video cursor-pointer flex-col items-center justify-center gap-1 rounded-md border border-dashed border-orange-500/40 bg-neutral-950 text-orange-400 transition-colors hover:border-orange-500/60 hover:text-orange-300"
            : "flex cursor-pointer flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-orange-500/40 bg-neutral-950 px-4 py-10 text-center text-orange-400 transition-colors hover:border-orange-500/60 hover:text-orange-300"
        }
      >
        {grid ? <Plus size={18} /> : <Upload size={24} strokeWidth={1.8} />}
        <span className={grid ? "text-xs" : "text-sm font-medium"}>{addLabel}</span>
        {addHint && !grid && <span className="text-xs text-neutral-500">{addHint}</span>}
        <input
          type="file"
          accept={accept}
          className="hidden"
          onChange={onInput}
        />
      </label>
    ) : null;

  if (grid) {
    return (
      <div className="grid grid-cols-1">
        {item && (
          <div className="relative aspect-video overflow-hidden rounded-md border border-neutral-700 bg-neutral-950">
            {tileBody(item)}
            {item.onRemove && removeButton(item.onRemove, item.removeLabel ?? "Remove")}
          </div>
        )}
        {dropzone}
        {lightbox}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {item && (
        <div className="relative w-fit">
          {tileBody(item)}
          {item.onRemove && removeButton(item.onRemove, item.removeLabel ?? "Remove")}
        </div>
      )}
      {dropzone}
      {lightbox}
    </div>
  );
}
