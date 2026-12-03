"use client";

import { ChevronDown, History } from "lucide-react";

import { ActionMenu, type ActionMenuItem } from "@/components/ui/ActionMenu";
import type { VersionedRecord } from "@/lib/versions";

export function VersionSelector({
  record,
  selected,
}: {
  record: VersionedRecord;
  selected: number;
}) {
  const numbers =
    record.stored ?? Array.from({ length: record.latest - record.first + 1 }, (_, i) => record.latest - i);
  const versions: ActionMenuItem[] = numbers.map((n) => ({
    key: `v${n}`,
    label: record.label(n),
    href: record.href(n),
    current: n === selected,
  }));
  const { historyHref } = record;
  const name = record.label(selected);
  const compact = record.first === 1;
  return (
    <ActionMenu
      label={`${name}: choose a version`}
      text={name}
      icon={<ChevronDown size={14} />}
      menuLabel="Versions"
      matchTriggerWidth={compact}
      items={
        historyHref === undefined
          ? versions
          : [
              ...versions,
              {
                key: "history",
                label: "History",
                icon: <History size={14} />,
                href: historyHref,
                iconOnly: compact,
              },
            ]
      }
    />
  );
}
