"use client";

import { useState } from "react";
import { AtSign, Ellipsis, RotateCcw } from "lucide-react";

import {
  deleteUser,
  purgeDraftEvents,
  resetUserAssistQuota,
  restoreUser,
  updateUser,
  type AdminUser,
} from "@/lib/admin";
import { formatInstant } from "@/lib/format";
import { useMutation } from "@/hooks/useMutation";
import type { UserOutcome } from "@/components/admin/ActionReceipt";
import { FORM_LABEL, LIST_TILE } from "@/components/ui/form-styles";
import { ActionMenu } from "@/components/ui/ActionMenu";
import { ActionIcon, Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Input } from "@/components/ui/Input";
import { Pill } from "@/components/ui/Pill";
import { ToggleRow } from "@/components/ui/ToggleRow";
import { ErrorNotice } from "@/components/ui/ErrorNotice";

/** The fields the action card needs; `AdminUser` minus the list-only
 *  `created_at`, so the invite-list redeemer converts without inventing one. `deleted_at` is set
 *  on a soft-deleted account, which only the invite list reaches. */
type ActionableUser = Omit<AdminUser, "created_at"> & { deleted_at?: string | null };

type DangerMode = "soft" | "hard" | "purge" | "restore" | "reset_assist_quota";

const DANGER_LABELS: Record<DangerMode, string> = {
  soft: "Soft delete",
  hard: "Hard delete",
  purge: "Purge drafts",
  restore: "Restore",
  reset_assist_quota: "Reset limits",
};

/** One user's admin actions: X-handle link, invite minting switch, soft/hard delete, drafts
 * purge. The link and the destructive actions sit in the card's action menu, and each destructive
 * one opens a `ConfirmDialog`. A soft-deleted account says so and offers only Restore and Hard
 * delete. Shared by Manage-analysts search and the onboarding table. */
export function UserActionsCard({
  user,
  draftCount,
  onUpdated,
  onOutcome,
}: {
  user: ActionableUser;
  /** Live drafts, shown on the purge item when known. */
  draftCount?: number;
  onUpdated: (u: AdminUser) => void;
  onOutcome: (outcome: UserOutcome) => void;
}) {
  const [xHandle, setXHandle] = useState(user.x_handle ?? "");
  const [showXHandleForm, setShowXHandleForm] = useState(false);
  const [blueskyHandle, setBlueskyHandle] = useState(user.bluesky_handle ?? "");
  const [showBlueskyForm, setShowBlueskyForm] = useState(false);
  const [dangerMode, setDangerMode] = useState<DangerMode | null>(null);
  const [mintingEnabled, setMintingEnabled] = useState(user.is_invite_minting_enabled);
  const [assistQuota, setAssistQuota] = useState(user.assist_quota ?? null);

  const xHandleMutation = useMutation(
    (value: string | null) => updateUser(user.id, { x_handle: value }),
    {
      fallback: "Failed to update the X handle",
      onSuccess: (updated) => {
        onUpdated(updated);
        setXHandle(updated.x_handle ?? "");
        setShowXHandleForm(false);
      },
    },
  );

  const blueskyMutation = useMutation(
    (value: string | null) => updateUser(user.id, { bluesky_handle: value }),
    {
      fallback: "Failed to update the Bluesky handle",
      onSuccess: (updated) => {
        onUpdated(updated);
        setBlueskyHandle(updated.bluesky_handle ?? "");
        setShowBlueskyForm(false);
      },
    },
  );

  const mintingMutation = useMutation(
    (enabled: boolean) => updateUser(user.id, { invite_minting: enabled }),
    {
      fallback: "Failed to change invite minting",
      onSuccess: (updated) => {
        setMintingEnabled(updated.is_invite_minting_enabled);
        onUpdated(updated);
      },
    },
  );

  const finish = (outcome: UserOutcome) => {
    setDangerMode(null);
    onOutcome(outcome);
  };

  const deleteMutation = useMutation(
    (hard: boolean) => deleteUser(user.id, { hard }),
    {
      fallback: "Failed to delete user",
      onSuccess: (data) => finish({ kind: "delete", data }),
    },
  );

  const purgeMutation = useMutation(() => purgeDraftEvents(user.id), {
    fallback: "Failed to purge drafts",
    onSuccess: (data) => finish({ kind: "purge", data }),
  });

  const restoreMutation = useMutation(() => restoreUser(user.id), {
    fallback: "Failed to restore the account",
    onSuccess: (data) => finish({ kind: "restore", data }),
  });

  const resetAssistQuotaMutation = useMutation(() => resetUserAssistQuota(user.id), {
    fallback: "Failed to reset Assist limits",
    onSuccess: (data) => {
      setAssistQuota((prev) =>
        prev ? { ...prev, geolocate_used: 0, prove_used: 0 } : prev,
      );
      finish({ kind: "reset_assist_quota", data });
    },
  });

  const deleted = Boolean(user.deleted_at);
  const linking = xHandleMutation.loading || blueskyMutation.loading;
  const acting =
    deleteMutation.loading ||
    purgeMutation.loading ||
    restoreMutation.loading ||
    resetAssistQuotaMutation.loading;
  // The card's error slot serves the inline actions; a destructive action's refusal shows in its
  // dialog.
  const error = xHandleMutation.error ?? blueskyMutation.error ?? mintingMutation.error;
  const dangerError =
    deleteMutation.error ??
    purgeMutation.error ??
    restoreMutation.error ??
    resetAssistQuotaMutation.error;

  const resetAll = () => {
    xHandleMutation.reset();
    blueskyMutation.reset();
    mintingMutation.reset();
    deleteMutation.reset();
    purgeMutation.reset();
    restoreMutation.reset();
    resetAssistQuotaMutation.reset();
  };

  const submitXHandle = () => {
    resetAll();
    if (!xHandle.trim()) {
      xHandleMutation.setError(
        "An X handle is required (use Clear to unlink).",
      );
      return;
    }
    void xHandleMutation.run(xHandle.trim());
  };

  const submitXHandleClear = () => {
    resetAll();
    void xHandleMutation.run(null);
  };

  const submitBlueskyHandle = () => {
    resetAll();
    if (!blueskyHandle.trim()) {
      blueskyMutation.setError(
        "A Bluesky handle is required (use Clear to unlink).",
      );
      return;
    }
    void blueskyMutation.run(blueskyHandle.trim());
  };

  const submitBlueskyClear = () => {
    resetAll();
    void blueskyMutation.run(null);
  };

  const submitDanger = () => {
    if (dangerMode === "purge") {
      void purgeMutation.run();
    } else if (dangerMode === "restore") {
      void restoreMutation.run();
    } else if (dangerMode === "reset_assist_quota") {
      void resetAssistQuotaMutation.run();
    } else if (dangerMode !== null) {
      void deleteMutation.run(dangerMode === "hard");
    }
  };

  const openDanger = (mode: DangerMode) => {
    resetAll();
    setDangerMode(mode);
  };

  const cancelDanger = () => {
    setDangerMode(null);
    deleteMutation.reset();
    purgeMutation.reset();
    restoreMutation.reset();
    resetAssistQuotaMutation.reset();
  };

  const assistLimitReached =
    assistQuota !== null &&
    ((assistQuota.geolocate_limit > 0 &&
      assistQuota.geolocate_used >= assistQuota.geolocate_limit) ||
      (assistQuota.prove_limit > 0 && assistQuota.prove_used >= assistQuota.prove_limit));

  return (
    <div className={`${LIST_TILE} space-y-2`}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-sm text-neutral-100 inline-flex items-center gap-1.5">
            {user.username}
            {user.is_admin && (
              <Pill className="uppercase tracking-wider">admin</Pill>
            )}
            {user.deleted_at && (
              <Pill tone="danger">Soft-deleted {formatInstant(user.deleted_at)}</Pill>
            )}
          </div>
          {user.email && (
            <div className="text-xs text-neutral-500 truncate">
              {user.email}
            </div>
          )}
          {(user.x_handle || user.bluesky_handle) && (
            <div className="mt-1 flex flex-wrap gap-1.5">
              {user.x_handle && <Pill>X: @{user.x_handle}</Pill>}
              {user.bluesky_handle && <Pill>Bluesky: @{user.bluesky_handle}</Pill>}
            </div>
          )}
          {user.sponsor && (
            <div className="text-xs text-neutral-500 mt-1">
              Invited by {user.sponsor.username}
            </div>
          )}
        </div>
        <ActionMenu
          label={`Actions for ${user.username}`}
          icon={<Ellipsis size={14} />}
          items={[
            ...(deleted
              ? [
                  {
                    key: "restore",
                    label: DANGER_LABELS.restore,
                    icon: <RotateCcw size={14} aria-hidden />,
                    onSelect: () => openDanger("restore"),
                  },
                ]
              : [
                  {
                    key: "x-handle",
                    label: user.x_handle ? "Edit X handle" : "Link X handle",
                    icon: <AtSign size={14} aria-hidden />,
                    onSelect: () => {
                      resetAll();
                      setShowXHandleForm(true);
                    },
                  },
                  {
                    key: "bluesky-handle",
                    label: user.bluesky_handle
                      ? "Edit Bluesky handle"
                      : "Link Bluesky handle",
                    icon: <AtSign size={14} aria-hidden />,
                    onSelect: () => {
                      resetAll();
                      setShowBlueskyForm(true);
                    },
                  },
                  {
                    key: "purge",
                    label: `${DANGER_LABELS.purge}${draftCount !== undefined ? ` (${draftCount})` : ""}`,
                    icon: <ActionIcon action="delete" />,
                    onSelect: () => openDanger("purge"),
                  },
                  {
                    key: "soft",
                    label: DANGER_LABELS.soft,
                    icon: <ActionIcon action="delete" />,
                    onSelect: () => openDanger("soft"),
                  },
                ]),
            {
              key: "hard",
              label: DANGER_LABELS.hard,
              icon: <ActionIcon action="delete" />,
              onSelect: () => openDanger("hard"),
            },
          ]}
        />
      </div>

      {!deleted && (
        <ToggleRow
          label="Can mint invite codes"
          description="Lets this analyst invite others from Settings, up to the daily quota. Codes already minted stay valid."
          on={mintingEnabled}
          onToggle={() => {
            if (mintingMutation.loading) return;
            resetAll();
            void mintingMutation.run(!mintingEnabled);
          }}
        />
      )}

      {!deleted && !user.is_admin && (
        <div className="flex items-center justify-between gap-4 pt-1">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5 text-sm text-neutral-200">
              <span>Assist daily limits</span>
              {assistLimitReached && <Pill tone="danger">Limit reached</Pill>}
            </div>
            <div className="text-xs text-neutral-500 tabular-nums">
              {assistQuota
                ? `Geolocate ${assistQuota.geolocate_used}/${assistQuota.geolocate_limit} · Prove ${assistQuota.prove_used}/${assistQuota.prove_limit} today (UTC)`
                : "Resets today's geolocate and prove usage (UTC day)."}
            </div>
          </div>
          <Button
            action="revert"
            variant="secondary"
            className="shrink-0"
            onClick={() => openDanger("reset_assist_quota")}
          >
            Reset
          </Button>
        </div>
      )}

      {showXHandleForm && (
        <div className="space-y-2">
          <label className={FORM_LABEL} htmlFor={`x-handle-${user.id}`}>
            X handle (the bot attributes mentions from this handle to this
            account)
          </label>
          <Input
            variant="compact"
            id={`x-handle-${user.id}`}
            type="text"
            value={xHandle}
            onChange={(e) => setXHandle(e.target.value)}
            placeholder="e.g. @osint_hawk"
          />
          <div className="flex gap-2">
            <Button
              action="link"
              variant="primary"
              onClick={submitXHandle}
              disabled={linking}
            >
              {linking ? "Saving…" : "Confirm link"}
            </Button>
            {user.x_handle && (
              <Button
                action="remove"
                variant="danger"
                onClick={submitXHandleClear}
                disabled={linking}
              >
                Clear link
              </Button>
            )}
            <Button
              action="cancel"
              variant="ghost"
              onClick={() => {
                setShowXHandleForm(false);
                setXHandle(user.x_handle ?? "");
                xHandleMutation.reset();
              }}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}

      {showBlueskyForm && (
        <div className="space-y-2">
          <label className={FORM_LABEL} htmlFor={`bluesky-handle-${user.id}`}>
            Bluesky handle (the bot attributes mentions from this account and resolves its DID)
          </label>
          <Input
            variant="compact"
            id={`bluesky-handle-${user.id}`}
            type="text"
            value={blueskyHandle}
            onChange={(e) => setBlueskyHandle(e.target.value)}
            placeholder="e.g. analyst.bsky.social"
          />
          <div className="flex gap-2">
            <Button
              action="link"
              variant="primary"
              onClick={submitBlueskyHandle}
              disabled={linking}
            >
              {linking ? "Saving…" : "Confirm link"}
            </Button>
            {user.bluesky_handle && (
              <Button
                action="remove"
                variant="danger"
                onClick={submitBlueskyClear}
                disabled={linking}
              >
                Clear link
              </Button>
            )}
            <Button
              action="cancel"
              variant="ghost"
              onClick={() => {
                setShowBlueskyForm(false);
                setBlueskyHandle(user.bluesky_handle ?? "");
                blueskyMutation.reset();
              }}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}

      {error && <ErrorNotice error={error} />}

      {dangerMode !== null && (
        <ConfirmDialog
          title={
            dangerMode === "purge"
              ? `Purge the drafts of ${user.username}?`
              : dangerMode === "reset_assist_quota"
                ? `Reset Assist limits for ${user.username}?`
                : `${DANGER_LABELS[dangerMode]} ${user.username}?`
          }
          confirmLabel={DANGER_LABELS[dangerMode]}
          confirmAction={
            dangerMode === "restore" || dangerMode === "reset_assist_quota" ? "revert" : "delete"
          }
          busyLabel="Working…"
          busy={acting}
          error={dangerError}
          tone={
            dangerMode === "restore" || dangerMode === "reset_assist_quota" ? "accent" : "danger"
          }
          onConfirm={submitDanger}
          onCancel={cancelDanger}
        >
          {dangerMode === "hard" ? (
            <p>
              <strong>Hard delete is irreversible.</strong> Drops{" "}
              {user.username}, every geolocation they authored, their media, and
              S3 objects. A geolocation another analyst shares the credit of passes
              to that analyst instead, with its media.
            </p>
          ) : dangerMode === "soft" ? (
            <p>
              Soft-deleting hides {user.username} from public reads and
              cascade-hides every geolocation they authored.
            </p>
          ) : dangerMode === "restore" ? (
            <p>
              Restoring lets {user.username} sign in again and brings back the
              events the soft delete hid. The X handle it released stays
              unlinked.
            </p>
          ) : dangerMode === "reset_assist_quota" ? (
            <p>
              Clears today&apos;s daily geolocate and prove counts for{" "}
              {user.username} so they can start new Assist runs immediately. Past
              runs, telemetry, and instance budget caps stay intact.
            </p>
          ) : (
            <p>
              Purging drops every <strong>draft</strong>{" "}
              {user.username} owns (rows + media, closed drafts included, so
              the sweep can exceed the counter), and keeps the account and its
              geolocations. The broken-archive repair.
            </p>
          )}
        </ConfirmDialog>
      )}
    </div>
  );
}
