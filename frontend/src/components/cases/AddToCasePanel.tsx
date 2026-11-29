"use client";

import { useState } from "react";

import { CasePicker } from "@/components/cases/CasePicker";
import { Item } from "@/components/ui/Item";
import { Switch } from "@/components/ui/Switch";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import {
  addEventToCase,
  eventCasesPath,
  newCaseHref,
  removeEventFromCase,
  type CaseMembership,
} from "@/lib/cases";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { caseItem } from "@/components/items";
import { PageLoading } from "@/components/ui/PageShell";

/**
 * The owner's shelving panel for one event: every case they hold, each
 * with an on/off state, in the `<CasePicker>` the search page's bulk add
 * shares.
 *
 * Reads `GET /events/{id}/cases` (owner-only, empty cases included).
 * `New case` opens the create page carrying this event. Each row is a
 * compact `<Item>` with a `<Switch>` as its action.
 *
 * **The toggle is optimistic and rolls back.** Membership is one bit and both
 * writes are idempotent, so the row flips on the click; a refusal restores the
 * bit and shows the error banner. The count moves with the bit.
 */
export function AddToCasePanel({ eventId }: { eventId: string }) {
  const { data, error } = useApiResource<CaseMembership[]>(
    eventCasesPath(eventId),
  );
  // Local copy so a toggle paints before its write lands, reseeded during render when a read lands.
  const [rows, setRows] = useState<CaseMembership[] | null>(null);
  const [seeded, setSeeded] = useState<CaseMembership[] | null>(null);
  if (data && data !== seeded) {
    setSeeded(data);
    setRows(data);
  }

  // The bit and the count move together. Setting the bit it already holds is a
  // no-op, so a rollback never counts twice.
  const setMembership = (id: string, on: boolean) =>
    setRows((current) =>
      current === null
        ? current
        : current.map((row) =>
            row.id === id && row.in_case !== on
              ? {
                  ...row,
                  in_case: on,
                  event_count: Math.max(0, row.event_count + (on ? 1 : -1)),
                }
              : row,
          ),
    );

  // `undefined` when the write threw: the caller rolls back.
  const write = useMutation(
    async (caseId: string, on: boolean) => {
      if (on) await addEventToCase(caseId, eventId);
      else await removeEventFromCase(caseId, eventId);
      return true as const;
    },
    { fallback: "Failed to update the case" },
  );

  const toggle = async (row: CaseMembership) => {
    const on = !row.in_case;
    setMembership(row.id, on);
    const ok = await write.run(row.id, on);
    if (!ok) setMembership(row.id, row.in_case);
  };

  if (error) {
    return <ErrorNotice error={error} />;
  }
  if (rows === null) {
    return <PageLoading variant="line" />;
  }

  return (
    <CasePicker
      items={rows}
      renderRow={(row) => (
        <Item
          variant="compact"
          {...caseItem(row)}
          href={undefined}
          actions={
            <Switch
              on={row.in_case}
              onToggle={() => void toggle(row)}
              aria-label={row.title}
            />
          }
        />
      )}
      onPick={(row) => void toggle(row)}
      done={(row) => row.in_case}
      emptyHint="Open one and this geolocation is its first item."
      status={write.error && <ErrorNotice error={write.error} />}
      newCase={newCaseHref(eventId)}
    />
  );
}
