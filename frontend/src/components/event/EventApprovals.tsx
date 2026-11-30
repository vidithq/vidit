"use client";

import { useState, type ReactNode } from "react";

import { useAuth } from "@/contexts/AuthContext";
import type { ApiResource } from "@/hooks/useApiResource";
import { approvalBefore, approveOptions, type ApprovalList } from "@/lib/approvals";
import { cn } from "@/lib/cn";
import type { EventDetail } from "@/types";
import { Button } from "@/components/ui/Button";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { FieldHelp } from "@/components/ui/FieldHelp";
import { Popover } from "@/components/ui/Popover";
import { ACCENT_SURFACE } from "@/components/ui/styles";
import {
  ApprovalStamps,
  ApproveButtons,
  YourOutdatedApproval,
} from "@/components/event/Approvals";
import {
  DeclineRequests,
  IncomingRequests,
  RequestApprovalPanel,
  useApprovalRequests,
} from "@/components/event/ApprovalRequests";

/**
 * A published event's approvals, about the live version only, as two outputs that share one read
 * of the approval requests:
 *
 * - `summary`, under the actions row: the stamps that link to each signer's page, the geolocator's
 *   **Request approval** popover trigger, the reader's own outdated approval with what changed
 *   since, and who asked the reader for approval. Null when none of these applies.
 * - `answer`, for the actions row: **Approve** (a menu of identities when the reader may approve
 *   as several) for a reader who may approve, and **Decline** for a reader someone asked. Null
 *   for every other reader.
 *
 * Outdated approvals are read on each version's page. `event` is null while the row loads and on
 * a surface without approvals: all fields are null then.
 */
export function useEventApprovals(
  event: EventDetail | null,
  /** Every version's approvals, fetched once by `useEventActions`. */
  approvals: ApiResource<ApprovalList>,
): {
  summary: ReactNode;
  answer: ReactNode;
} {
  const { user } = useAuth();
  const [approvedCount, setApprovedCount] = useState(0);
  const viewerCanRequest = approvals.data?.viewer_can_request_approval;
  const incoming = useApprovalRequests(event, viewerCanRequest, approvedCount);
  if (!event) return { summary: null, answer: null };

  const rows = approvals.data?.items ?? [];
  // The live version's approvals: current, or, on a closed event, those it held when it closed.
  const standing = rows.filter((a) => a.version_no === event.version_no);
  const outdatedOwn = approvalBefore(
    rows.filter((a) => !a.organization && a.reviewer?.id === user?.id),
    event.version_no,
  );
  const options = approvals.data && approveOptions(event, approvals.data, user?.id);
  const mayApprove = !!options && (options.eligible || options.organizations.length > 0);
  const canRequest = Boolean(viewerCanRequest);
  const shows =
    standing.length > 0 ||
    canRequest ||
    outdatedOwn !== null ||
    incoming.mine.length > 0 ||
    approvals.error !== null;

  const requestAction = canRequest && (
    <Popover
      key={`request-${event.id}`}
      align="end"
      label="Request approval"
      panelClassName="w-96 max-h-[min(36rem,calc(100dvh-2rem))] overflow-y-auto space-y-3 p-3"
      renderTrigger={({ open, triggerProps }) => (
        <Button
          action="askApproval"
          variant="ghost"
          {...triggerProps}
          className={cn(open && ACCENT_SURFACE)}
        >
          Request approval
        </Button>
      )}
    >
      {(close) => <RequestApprovalPanel eventId={event.id} requests={incoming} onDone={close} />}
    </Popover>
  );

  const summary = shows && (
    <section aria-label="Approvals" className="space-y-3 lg:text-right">
      {approvals.data && (
        <>
          {(standing.length > 0 || requestAction) && (
            <div className="flex flex-wrap items-center gap-2 lg:justify-end">
              {standing.length > 0 && (
                <ApprovalStamps
                  approvals={standing}
                  onDeleted={approvals.refetch}
                  trailing={<FieldHelp concept="approval" />}
                  className="lg:justify-end"
                />
              )}
              {requestAction}
            </div>
          )}
          {outdatedOwn !== null && (
            <YourOutdatedApproval event={event} approvedVersion={outdatedOwn} />
          )}
          {incoming.mine.length > 0 && <IncomingRequests requests={incoming.mine} />}
        </>
      )}
      {approvals.error && <ErrorNotice error={approvals.error} />}
    </section>
  );
  const answer = approvals.data && (mayApprove || incoming.mine.length > 0) && (
    <>
      <ApproveButtons
        event={event}
        approvals={approvals.data}
        onApproved={() => {
          approvals.refetch();
          setApprovedCount((n) => n + 1);
        }}
      />
      {incoming.mine.length > 0 && (
        <DeclineRequests
          eventId={event.id}
          requests={incoming.mine}
          onAnswered={incoming.requests.refetch}
        />
      )}
      {/* With no stamp to sit beside, the help sits beside Approve. */}
      {standing.length === 0 && mayApprove && (
        <span className="inline-flex">
          <FieldHelp concept="approval" />
        </span>
      )}
    </>
  );
  return { summary, answer };
}
