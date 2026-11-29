"use client";

import { sourceItem, type ItemSource } from "@/components/items";
import { SourcePickerPopover } from "@/components/sources/SourcePickerPopover";
import { EmptyState } from "@/components/ui/EmptyState";
import { Item } from "@/components/ui/Item";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { sourceDisplayTitle, type StandaloneSourceListItem } from "@/lib/sources";

/**
 * The collected sources a case is being written to hold, and the popover search that adds
 * existing sources to them. Mirrors `CaseSources` on `/cases/[id]` and `EventPicker` on the
 * form pages. Writes nothing itself; the enclosing case form commits changes on save.
 */
export function CaseSourcesField({
  sources,
  onAdd,
  onRemove,
}: {
  sources: ItemSource[];
  onAdd: (source: StandaloneSourceListItem) => void;
  onRemove: (sourceId: string) => void;
}) {
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <SectionEyebrow
          title={sources.length > 0 ? `Sources (${sources.length})` : "Sources"}
          margin="none"
        />
        <SourcePickerPopover
          align="end"
          label="Add source"
          action="add"
          keepOpen
          attachedIds={sources.map((s) => s.id)}
          onSelect={onAdd}
        />
      </div>

      {sources.length > 0 ? (
        <ul className="space-y-2" aria-label="Sources in this case">
          {sources.map((source) => (
            <li key={source.id}>
              <Item
                variant="list"
                {...sourceItem(source)}
                analyst={null}
                newTab
                actions={
                  <RemoveButton
                    label={`Remove ${sourceDisplayTitle(source)}`}
                    onClick={() => onRemove(source.id)}
                  />
                }
              />
            </li>
          ))}
        </ul>
      ) : (
        <EmptyState>No sources in this case yet.</EmptyState>
      )}
    </section>
  );
}
