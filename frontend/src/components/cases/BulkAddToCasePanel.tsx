"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Check } from "lucide-react";

import { CasePicker } from "@/components/cases/CasePicker";
import { Button } from "@/components/ui/Button";
import { Item } from "@/components/ui/Item";
import { Pill } from "@/components/ui/Pill";
import { TEXT_LINK } from "@/components/ui/styles";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import {
  addEventsToCase,
  caseHref,
  newCaseFromSelectionHref,
  userCasesPath,
  type BulkAddResult,
  type BulkTarget,
  type Case,
  type PickableEvent,
} from "@/lib/cases";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { caseItem } from "@/components/items";
import { PageLoading } from "@/components/ui/PageShell";

/** One page of the owner's list at the endpoint's page cap (`services/pagination.MAX_PAGE_SIZE`);
 *  older cases past it are absent, as in the event page's panel. */
const PANEL_CASES = 100;

function summary({ added, skipped }: BulkAddResult): string {
  const parts = [`${added} added`];
  if (skipped.already_in_case > 0) {
    parts.push(`${skipped.already_in_case} already in this case`);
  }
  if (skipped.not_collectable > 0) {
    parts.push(`${skipped.not_collectable} not collectable`);
  }
  return parts.join(", ");
}

/**
 * Puts a selection of the owner's events on one of their cases in one write
 * (`POST /cases/{id}/events`).
 *
 * In the `<CasePicker>` the event page's panel shares, each case is a compact
 * `<Item>` with **Add** as its action. No heading, since the search page's head row already
 * counts the selection, and the popover's `PopoverPanel` names the dialog. Once the write lands
 * the row reads *Added N* in place of **Add** and its count moves, and the line under
 * the list says what the write did and links to the case. *New case* opens
 * `/cases/new` carrying the selection (`newCaseFromSelectionHref`).
 */
export function BulkAddToCasePanel({
  username,
  target,
  rows,
  count,
}: {
  username: string;
  target: BulkTarget;
  /** The checked rows, handed to the create page; none for a search match. */
  rows: PickableEvent[];
  /** How many geolocations the selection holds. */
  count: number;
}) {
  const router = useRouter();
  const { data, error } = useApiResource<Case[]>(
    userCasesPath(username, PANEL_CASES),
  );
  const [done, setDone] = useState<Record<string, BulkAddResult>>({});
  const [last, setLast] = useState<{ id: string; result: BulkAddResult } | null>(null);

  const write = useMutation(
    (caseId: string) => addEventsToCase(caseId, target),
    {
      fallback: "Failed to add to the case",
      onSuccess: (result, caseId) => {
        setDone((d) => ({ ...d, [caseId]: result }));
        setLast({ id: caseId, result });
      },
    },
  );

  if (error) return <ErrorNotice error={error} />;
  if (data === null) return <PageLoading variant="line" />;

  return (
    <CasePicker
      items={data}
      renderRow={(row) => {
        const result = done[row.id];
        return (
          <Item
            variant="compact"
            {...caseItem({ ...row, event_count: row.event_count + (result?.added ?? 0) })}
            href={undefined}
            actions={
              result ? (
                <Pill tone="accent" icon={<Check size={11} />}>
                  Added {result.added}
                </Pill>
              ) : (
                <Button
                  action="add"
                  variant="ghost"
                  aria-label={`Add to ${row.title}`}
                  disabled={write.loading}
                  onClick={() => void write.run(row.id)}
                >
                  Add
                </Button>
              )
            }
          />
        );
      }}
      onPick={(row) => void write.run(row.id)}
      done={(row) => row.id in done}
      emptyHint="Open one with these geolocations below."
      status={
        <>
          {write.loading && <p className="text-xs text-neutral-500">Adding…</p>}
          {write.error && <ErrorNotice error={write.error} />}
          {last && !write.loading && !write.error && (
            <p role="status" className="text-xs text-neutral-300">
              {summary(last.result)}.{" "}
              <Link href={caseHref(last.id)} className={TEXT_LINK}>
                Open the case
              </Link>
            </p>
          )}
        </>
      }
      newCase={() =>
        router.push(
          newCaseFromSelectionHref({
            target,
            rows,
            count,
            from: `${window.location.pathname}${window.location.search}`,
          }),
        )
      }
    />
  );
}
