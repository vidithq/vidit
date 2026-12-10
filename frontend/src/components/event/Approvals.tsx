"use client";

import { useState, type ReactNode } from "react";
import Link from "next/link";

import { useAdmin, useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { ApiError } from "@/lib/api";
import {
  approvalsPath,
  approveEvent,
  canApproveLive,
  changesSince,
  deleteApproval,
  type Approval,
  type ApprovalList,
} from "@/lib/approvals";
import { eventVersionHref, eventVersionPath } from "@/lib/events";
import { formatDate } from "@/lib/format";
import type { EventDetail, EventVersion } from "@/types";
import { AvatarStack, type AvatarStackItem } from "@/components/ui/AvatarStack";
import { Button } from "@/components/ui/Button";
import { FieldHelp } from "@/components/ui/FieldHelp";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { TEXT_LINK } from "@/components/ui/styles";
import { profileHref } from "@/lib/routes";
import { ErrorNotice } from "@/components/ui/ErrorNotice";

/** Who an approval speaks for, for the delete control's name. */
function approvalSigner(approval: Approval): string {
  return approval.reviewer?.username ?? "a deleted account";
}

function deleteErrorMessage(err: unknown): string | undefined {
  if (!(err instanceof ApiError)) return undefined;
  // Mirrors backend approvals.ApprovalNotFoundError; change both.
  if (err.code === "approval_not_found") {
    return "This approval no longer exists. Reload the page to see the current list.";
  }
  if (err.status === 403) return "Only a site admin can delete an approval.";
  return undefined;
}

/**
 * The reader's own approval of an earlier version, now outdated: *You approved v2. Changed since:
 * Title, Proof.*, the fields named as the version history names them, with the version linking to
 * its page.
 */
export function YourOutdatedApproval({
  event,
  approvedVersion,
}: {
  event: EventDetail;
  approvedVersion: number;
}) {
  const filed = useApiResource<EventVersion>(eventVersionPath(event.id, approvedVersion));
  if (!filed.data) return null;
  const changed = changesSince(event, filed.data);
  return (
    <p className="text-xs text-neutral-400 [overflow-wrap:anywhere]">
      You approved{" "}
      <Link href={eventVersionHref(event.id, approvedVersion)} className={TEXT_LINK}>
        v{approvedVersion}
      </Link>
      .{" "}
      {changed === null
        ? "That version was redacted, so its changes cannot be listed."
        : changed.length === 0
          ? "No versioned field changed since."
          : `Changed since: ${changed.join(", ")}.`}
    </p>
  );
}

/** The stamp of an approval: the reviewer, or null if the account was erased. Its label, the
 *  link's name and tooltip, reads *maya approved v2 on 15 Oct 2026*. */
function approvalStamp(approval: Approval): AvatarStackItem | null {
  if (!approval.reviewer) return null;
  const approved = `approved v${approval.version_no} on ${formatDate(approval.created_at)}`;
  return {
    key: approval.id,
    name: approval.reviewer.username,
    avatarUrl: approval.reviewer.avatar_url,
    label: `${approval.reviewer.username} ${approved}`,
    href: profileHref(approval.reviewer.username),
  };
}

/** The given approvals, oldest first, as stamps that link to each signer's page, each with an
 *  accent check badge. Every stamp shows: no count of approvals shows anywhere. With `onDeleted`,
 *  a site admin gets a delete control on each stamp, which confirms in place, and its refusal
 *  shows under the stamps. Renders nothing for an empty list. */
export function ApprovalStamps({
  approvals,
  onDeleted,
  trailing,
  className,
}: {
  approvals: Approval[];
  /** Runs after a site admin deleted an approval. */
  onDeleted?: () => void;
  /** After the last stamp, on its line (the `?`). */
  trailing?: ReactNode;
  className?: string;
}) {
  const { isAdmin } = useAdmin();
  const remove = useMutation((approval: Approval) => deleteApproval(approval.id), {
    fallback: "Failed to delete the approval",
    onError: deleteErrorMessage,
    onSuccess: () => onDeleted?.(),
  });
  const deletable = isAdmin && onDeleted !== undefined;
  const items = approvals.flatMap((a) => {
    const stamp = approvalStamp(a);
    if (!stamp) return [];
    if (!deletable) return [stamp];
    return [
      {
        ...stamp,
        remove: {
          label: `Delete approval by ${approvalSigner(a)}`,
          onClick: () => void remove.run(a),
          confirms: true,
        },
      },
    ];
  });
  return (
    <>
      <AvatarStack
        items={items}
        label="Approved by"
        spacing="gap"
        checked
        trailing={trailing}
        className={className}
      />
      {remove.error && <ErrorNotice error={remove.error} className="basis-full lg:text-left" />}
    </>
  );
}

/**
 * The approve control of the live version, for the actions row. An analyst outside the event's
 * geolocators who has not approved it gets an **Approve** button. An approval is final, so a click
 * opens a confirmation step naming the version before anything is sent. A stale version offers
 * **Reload**.
 */
export function ApproveButtons({
  event,
  approvals,
  onApproved,
}: {
  event: EventDetail;
  approvals: ApprovalList;
  onApproved: () => void;
}) {
  const { user } = useAuth();
  const [stale, setStale] = useState(false);
  const [confirming, setConfirming] = useState(false);
  // The list an approval landed on: the button holds until the refetch replaces it, or a quick
  // second click would answer 409.
  const [approvedOn, setApprovedOn] = useState<ApprovalList | null>(null);
  const busy = approvedOn === approvals;
  const approve = useMutation(() => approveEvent(event.id, event.version_no), {
    fallback: "Failed to approve",
    onError: (err) => {
      setStale(err instanceof ApiError && err.code === "version_mismatch");
      setConfirming(false);
      return undefined;
    },
    onSuccess: () => {
      setApprovedOn(approvals);
      setConfirming(false);
      onApproved();
    },
  });

  const eligible = canApproveLive(event, approvals, user?.id);
  if (!eligible && !approve.error) return null;

  const open = () => {
    approve.reset();
    setConfirming(true);
  };

  const disabled = approve.loading || busy;

  return (
    <>
      {eligible && (
        <Button action="approve" onClick={open} disabled={disabled}>
          Approve
        </Button>
      )}
      {approve.error && (
        <ErrorNotice error={approve.error} className="basis-full" />
      )}
      {approve.error && stale && (
        <Button action="retry" variant="secondary" onClick={() => window.location.reload()}>
          Reload
        </Button>
      )}
      {confirming && (
        <ConfirmDialog
          title="Approve this version?"
          confirmLabel="Approve"
          confirmAction="approve"
          busyLabel="Approving…"
          busy={approve.loading}
          onConfirm={() => void approve.run()}
          onCancel={() => setConfirming(false)}
        >
          <p>{`You approve version ${event.version_no} of this geolocation.`}</p>
          <p>An approval is final. A new version asks for a new approval.</p>
        </ConfirmDialog>
      )}
    </>
  );
}

/** The approvals a filed version (`/events/{id}/vN`) held, as stamps under the version selector,
 *  with a site admin's delete on each. Absent when the version held none. */
export function VersionApprovals({ event, versionNo }: { event: EventDetail; versionNo: number }) {
  const approvals = useApiResource<ApprovalList>(approvalsPath(event.id, versionNo));
  const rows = approvals.data?.items ?? [];
  if (rows.length === 0 && !approvals.error) return null;
  return (
    <section aria-label="Approvals" className="space-y-2">
      {rows.length > 0 && (
        <ApprovalStamps
          approvals={rows}
          onDeleted={approvals.refetch}
          trailing={<FieldHelp concept="approval" />}
          className="lg:justify-end"
        />
      )}
      {approvals.error && (
        <ErrorNotice error={approvals.error} />
      )}
    </section>
  );
}
