"use client";

import type { ReactNode } from "react";

import type { Concept } from "@/lib/fieldHelp";
import { Pill } from "@/components/ui/Pill";
import { PropertyName } from "@/components/ui/ToggleRow";

type PropertyValue = { key: string; label: string; onRemove: () => void };

/**
 * One property on one line: its name at the left and `field`, a search field whose matches open
 * in a list under it, at the right. The values sit under the line as removable accent pills.
 */
export function PropertyRow({
  name,
  concept,
  values,
  field,
}: {
  name: string;
  concept?: Concept;
  values: PropertyValue[];
  field: ReactNode;
}) {
  return (
    <div className="space-y-1.5 py-2">
      <div className="flex items-center justify-between gap-2">
        <PropertyName name={name} concept={concept} className="min-w-0 shrink" />
        <div className="w-[52%] max-w-56 min-w-0 shrink-0">{field}</div>
      </div>
      {values.length > 0 && (
        <div className="flex flex-wrap justify-end gap-1">
          {values.map((v) => (
            <Pill key={v.key} tone="accent" title={`Remove ${v.label}`} onRemove={v.onRemove}>
              {v.label}
            </Pill>
          ))}
        </div>
      )}
    </div>
  );
}
