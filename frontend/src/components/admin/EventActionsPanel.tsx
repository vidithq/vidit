"use client";

import { useState } from "react";
import { MapPin } from "lucide-react";

import {
  deleteEvent,
  idIn,
  redactEventVersion,
  setEventModeration,
  type AdminEventDeleteResponse,
  type AdminEventModeration,
  type AdminRedactedVersion,
} from "@/lib/admin";
import { countLabel, formatDate, formatInstant } from "@/lib/format";
import { hitsOf, search } from "@/lib/search";
import { useMutation } from "@/hooks/useMutation";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { FORM_LABEL } from "@/components/ui/form-styles";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { Input } from "@/components/ui/Input";
import type { ItemData } from "@/components/ui/Item";
import { ItemSearch } from "@/components/ui/ItemSearch";
import { eventItem } from "@/components/items";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { ActionReceipt } from "@/components/admin/ActionReceipt";
import { ErrorNotice } from "@/components/ui/ErrorNotice";

/**
 * Every admin action on one event, with no report behind it: the two moderation axes
 * (`PATCH /admin/events/{id}/moderation`, the one verb that undoes a takedown), the redaction of
 * one filed version (`POST /admin/events/{id}/versions/{version_no}/redact`) and the soft or
 * hard delete (`DELETE /admin/events/{id}`). The event comes from a title search over `GET /search`
 * or a pasted ID or event link. Withhold, redact and delete confirm in place.
 */

type ModerationBody = { is_graphic?: boolean; hidden?: boolean };

// `done` names the action on its receipt.
const MODERATION_ACTIONS = [
  {
    key: "mark",
    label: "Mark graphic",
    done: "Marked graphic",
    action: "graphic",
    body: { is_graphic: true },
  },
  {
    key: "unmark",
    label: "Unmark graphic",
    done: "Unmarked graphic",
    action: "graphic",
    body: { is_graphic: false },
  },
  {
    key: "unhide",
    label: "Restore",
    done: "Restored",
    action: "show",
    body: { hidden: false },
  },
] as const;
const WITHHOLD_DONE = "Withheld";

const KEPT_BECAUSE = {
  kept_in_owner_sources: "in the owner's sources",
  cited_by_event: "cited by another event",
  cited_by_case: "cited by a case",
} as const;

type Receipt =
  | { kind: "moderation"; action: string; title: string | null; data: AdminEventModeration }
  | { kind: "redact"; id: string; title: string | null; data: AdminRedactedVersion }
  | { kind: "delete"; data: AdminEventDeleteResponse };

/** An event the panel acts on. A pasted ID carries no title, and its item shows the ID. */
type Target = { id: string; title: string | null; item: ItemData };

const SEARCH_LIMIT = 10;

async function searchEvents(q: string): Promise<Target[]> {
  const found = await search({ q, types: ["event"], limit: SEARCH_LIMIT });
  return hitsOf(found.hits, "event").map((e) => {
    const date =
      e.status === "requested"
        ? `Requested ${formatDate(e.created_at)}`
        : e.occurred_date
          ? formatDate(e.occurred_date)
          : "Undated";
    return { id: e.id, title: e.title, item: { ...eventItem({ ...e, media: e.media[0] }), date } };
  });
}

function sourceTitle(source: { title: string }): string {
  return source.title || "Untitled source";
}

function pastedEvent(text: string): Target | null {
  const id = idIn(text);
  return id ? { id, title: null, item: { kind: "event", title: id } } : null;
}

export function EventActionsPanel() {
  const [target, setTarget] = useState<Target | null>(null);
  const [mode, setMode] = useState<"soft" | "hard">("soft");
  const [unused, setUnused] = useState<"delete" | "keep">("delete");
  const [receipt, setReceipt] = useState<Receipt | null>(null);
  const [versionNo, setVersionNo] = useState("");
  const id = target?.id ?? "";

  const parsedVersion = /^\d+$/.test(versionNo.trim())
    ? Number.parseInt(versionNo.trim(), 10)
    : null;
  const versionInvalid = versionNo.trim() !== "" && parsedVersion === null;

  const moderateMutation = useMutation(
    (move: { body: ModerationBody; done: string }) => setEventModeration(id, move.body),
    {
      fallback: "Moderation failed",
      onSuccess: (data, move) => {
        setReceipt({ kind: "moderation", action: move.done, title: target?.title ?? null, data });
      },
    }
  );
  const redactMutation = useMutation(
    (version: number) => redactEventVersion(id, version),
    {
      fallback: "Redaction failed",
      onSuccess: (data) => {
        setReceipt({ kind: "redact", id, title: target?.title ?? null, data });
        setVersionNo("");
      },
    }
  );
  const deleteMutation = useMutation(
    () => deleteEvent(id, { hard: mode === "hard", keepSources: unused === "keep" }),
    {
      fallback: "Delete failed",
      onSuccess: (data) => {
        setReceipt({ kind: "delete", data });
        setTarget(null);
        setMode("soft");
        setUnused("delete");
      },
    }
  );

  const clearErrors = () => {
    moderateMutation.reset();
    redactMutation.reset();
    deleteMutation.reset();
  };

  const retarget = (next: Target | null) => {
    setTarget(next);
    clearErrors();
  };

  const moderate = (body: ModerationBody, done: string) => {
    clearErrors();
    void moderateMutation.run({ body, done });
  };

  const busy = moderateMutation.loading || redactMutation.loading || deleteMutation.loading;
  const disabled = busy || !target;
  const error = moderateMutation.error ?? redactMutation.error ?? deleteMutation.error;
  const deleteLabel = mode === "hard" ? "Hard delete" : "Soft delete";
  const outcomes = receipt?.kind === "delete" ? receipt.data.sources : [];
  const deleted = outcomes.filter((s) => s.outcome === "deleted").map(sourceTitle);
  const kept = outcomes.flatMap((s) =>
    s.outcome === "deleted" ? [] : [`${sourceTitle(s)} (${KEPT_BECAUSE[s.outcome]})`],
  );

  return (
    <Card as="section">
      <header>
        <SectionEyebrow title="Manage an event" margin="none" />
        <p className="text-xs text-neutral-500 mt-0.5">
          Act on one event, with no report behind it. Graphic blurs the media
          behind an age confirmation. Withhold takes the event out of every
          public read, and Restore puts it back. Redact blanks one filed
          version of the event&apos;s history and keeps its number. Soft delete removes the event
          from public view and keeps its proof and S3 evidence. Hard delete
          erases the row, its media rows and its S3 objects (the GDPR path), and
          deletes or keeps the sources nothing else cites.
          Every action is audited.
        </p>
      </header>

      <div className="space-y-1">
        <label className={FORM_LABEL} htmlFor="event-actions-id">
          Event (title, ID or link)
        </label>
        <ItemSearch
          id="event-actions-id"
          placeholder="Title, event ID or link"
          search={searchEvents}
          pasteId={pastedEvent}
          toItem={(t) => t.item}
          rowKey={(t) => t.id}
          selected={target}
          onPick={retarget}
          onClear={() => retarget(null)}
          emptyText="No public event matches. Paste the ID or link of a hidden one."
        />
      </div>

      {error && <ErrorNotice error={error} />}

      <div className="space-y-2">
        <span className={FORM_LABEL}>Moderation</span>
        <div className="flex flex-wrap gap-2">
          {MODERATION_ACTIONS.map((action) => (
            <Button
              action={action.action}
              key={action.key}
              variant="secondary"
              disabled={disabled}
              onClick={() => moderate(action.body, action.done)}
            >
              {action.label}
            </Button>
          ))}
          <ConfirmButton
            action="hide"
            label="Withhold"
            disabled={disabled}
            onConfirm={() => moderate({ hidden: true }, WITHHOLD_DONE)}
          />
        </div>
      </div>

      <div className="space-y-2">
        <label className={FORM_LABEL} htmlFor="event-actions-version">
          Redact a version
        </label>
        <div className="flex flex-wrap gap-2">
          <Input
            variant="compact"
            id="event-actions-version"
            type="number"
            min={0}
            invalid={versionInvalid}
            placeholder="Version number"
            value={versionNo}
            onChange={(e) => setVersionNo(e.target.value)}
            className="w-40"
          />
          <ConfirmButton
            label="Redact"
            disabled={disabled || parsedVersion === null}
            onConfirm={() => {
              if (parsedVersion === null) return;
              clearErrors();
              return redactMutation.run(parsedVersion);
            }}
          />
        </div>
      </div>

      <div className="space-y-2">
        <span className={FORM_LABEL}>Delete</span>
        <SegmentedControl
          aria-label="Delete mode"
          fullWidth
          options={[
            { value: "soft", label: "Soft delete (default)" },
            { value: "hard", label: "Hard delete (GDPR)", tone: "danger" },
          ]}
          value={mode}
          onChange={setMode}
        />
        {mode === "hard" && (
          <SegmentedControl
            aria-label="Unused sources"
            fullWidth
            options={[
              { value: "delete", label: "Delete unused sources" },
              { value: "keep", label: "Keep them in the owner's sources" },
            ]}
            value={unused}
            onChange={setUnused}
          />
        )}
        <div className="flex gap-2">
          <ConfirmButton
            key={mode}
            label={deleteLabel}
            disabled={disabled}
            onConfirm={() => {
              clearErrors();
              return deleteMutation.run();
            }}
          />
        </div>
      </div>

      {receipt?.kind === "moderation" && (
        <ActionReceipt
          action={receipt.action}
          danger={receipt.action === WITHHOLD_DONE}
          header={
            <>
              <MapPin size={12} className="text-orange-400" />
              <span className="font-medium">{receipt.title ?? receipt.data.id}</span>
            </>
          }
        >
          {receipt.title && (
            <div className="text-neutral-500 font-mono text-[11px]">{receipt.data.id}</div>
          )}
          <div className="text-neutral-500">
            {receipt.data.is_graphic ? "Graphic. " : "Not graphic. "}
            {receipt.data.hidden_at
              ? `Hidden since ${formatInstant(receipt.data.hidden_at)}.`
              : "Visible on every public read."}
          </div>
        </ActionReceipt>
      )}

      {receipt?.kind === "redact" && (
        <ActionReceipt
          action="Redacted"
          danger
          header={
            <>
              <MapPin size={12} className="text-orange-400" />
              <span className="font-medium">{receipt.title ?? receipt.id}</span>
            </>
          }
        >
          <div className="text-neutral-500">
            Version {receipt.data.version_no} is blank; its number stays in the history.
          </div>
        </ActionReceipt>
      )}

      {receipt?.kind === "delete" && (
        <ActionReceipt
          action={receipt.data.mode === "hard" ? "Hard delete" : "Soft delete"}
          danger={receipt.data.mode === "hard"}
          header={
            <>
              <MapPin size={12} className="text-orange-400" />
              <span className="font-medium">{receipt.data.title}</span>
            </>
          }
        >
          <div className="text-neutral-500 font-mono text-[11px]">
            {receipt.data.event_id}
          </div>
          {receipt.data.mode === "hard" && (
            <div className="text-neutral-500">
              Swept {countLabel(receipt.data.media_count, "storage object")}.
            </div>
          )}
          {deleted.length > 0 && (
            <div className="text-neutral-500">
              Deleted sources: {deleted.join(", ")}.
            </div>
          )}
          {kept.length > 0 && (
            <div className="text-neutral-500">
              Kept sources: {kept.join(", ")}.
            </div>
          )}
        </ActionReceipt>
      )}
    </Card>
  );
}
