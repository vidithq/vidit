"use client";

import { useState, type ReactNode } from "react";

import { useAuth } from "@/contexts/AuthContext";
import type { ApiResource } from "@/hooks/useApiResource";
import { approvalBefore, approveOptions, type ApprovalList } from "@/lib/approvals";
import type { EventDetail } from "@/types";
import { FieldHelp } from "@/components/ui/FieldHelp";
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
import { ErrorNotice } from "@/components/ui/ErrorNotice";

/**
 * A published event's approvals, about the live version only, as three outputs that share one read
 * of the approval requests:
 *
 * - `summary`, under the actions row: the stamps that link to each signer's page; the reader's
 *   own outdated approval with what changed since; who asked the reader for approval. Null when
 *   none of these applies, so an event without approvals shows nothing there.
 * - `answer`, for the actions row: **Approve** (a menu of identities when the reader may approve
 *   as several) for a reader who may approve, and **Decline** for a reader someone asked. Null
 *   for every other reader.
 * - `requestPanel`, a renderer for the in-place **Request approval** panel inside the overflow
 *   menu for a reader who may send a request (a geolocator). Null for every other reader.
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
  requestPanel: ((onDone: () => void) => ReactNode) | null;
} {
  const { user } = useAuth();
  const [approvedCount, setApprovedCount] = useState(0);
  const viewerCanRequest = approvals.data?.viewer_can_request_approval;
  const incoming = useApprovalRequests(event, viewerCanRequest, approvedCount);
  if (!event) return { summary: null, answer: null, requestPanel: null };

  const rows = approvals.data?.items ?? [];
  // The live version's approvals: current, or, on a closed event, those it held when it closed.
  const standing = rows.filter((a) => a.version_no === event.version_no);
  const outdatedOwn = approvalBefore(
    rows.filter((a) => !a.organization && a.reviewer?.id === user?.id),
    event.version_no,
  );
  const options = approvals.data && approveOptions(event, approvals.data, user?.id);
  const mayApprove = !!options && (options.eligible || options.organizations.length > 0);
  const shows =
    standing.length > 0 ||
    outdatedOwn !== null ||
    incoming.mine.length > 0 ||
    approvals.error !== null;

  const summary = shows && (
    <section aria-label="Approvals" className="space-y-3 lg:text-right">
      {approvals.data && (
        <>
          {standing.length > 0 && (
            <ApprovalStamps
              approvals={standing}
              onDeleted={approvals.refetch}
              trailing={<FieldHelp concept="approval" />}
              className="lg:justify-end"
            />
          )}
          {outdatedOwn !== null && (
            <YourOutdatedApproval event={event} approvedVersion={outdatedOwn} />
          )}
          {incoming.mine.length > 0 && <IncomingRequests requests={incoming.mine} />}
        </>
      )}
      {approvals.error && (
        <ErrorNotice error={approvals.error} />
      )}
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
        // `max-sm:pr-2`: the `?` grows its tap area 8px past its glyph on a phone, which stays
        // inside the row's right edge.
        <span className="inline-flex max-sm:pr-2">
          <FieldHelp concept="approval" />
        </span>
      )}
    </>
  );
  const requestPanel = viewerCanRequest
    ? (onDone: () => void) => (
        <RequestApprovalPanel eventId={event.id} requests={incoming} onDone={onDone} />
      )
    : null;
  return { summary, answer, requestPanel };
}
