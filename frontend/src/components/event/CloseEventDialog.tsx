"use client";

import { Fragment, useEffect, useState, type ReactNode } from "react";
import Link from "next/link";

import { cn } from "@/lib/cn";
import { CLOSE_REASON_MAX_LEN } from "@/lib/api-constants";
import { caseHref } from "@/lib/cases";
import { closeEvent, getEventClosePreview, type EventClosePreview } from "@/lib/events";
import { countLabel, safeHostname } from "@/lib/format";
import { eventHref, sourceHref } from "@/lib/routes";
import { useMutation } from "@/hooks/useMutation";
import type { EventDetail, EventStatus } from "@/types";
import { FIELD_HELP, type Concept } from "@/lib/fieldHelp";
import { DraftPill } from "@/components/records/RecordBadges";
import { CharCounter } from "@/components/ui/CharCounter";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { FieldHelp } from "@/components/ui/FieldHelp";
import { Textarea } from "@/components/ui/Input";
import { FieldError } from "@/components/ui/ErrorNotice";
<<<<<<< HEAD
import { Pill } from "@/components/ui/Pill";
import { Switch } from "@/components/ui/Switch";
=======
>>>>>>> d2524f68 (refactor(ui): unify record detail header pills, DraftPill, and filter rail row sizing)
import { FORM_LABEL } from "@/components/ui/form-styles";
import { TEXT_LINK } from "@/components/ui/styles";

/**
 * What each row is called, for the one verb that closes all of them. The verb is always *Close*:
 * one write ends a detection and a published geolocation, and per-shape verbs would let the menu
 * item and the confirm button drift. The noun names the row. A `closed` row offers no close, so
 * the generic noun covers it rather than a third entry.
 */
const CLOSE_NOUN: Partial<Record<EventStatus, string>> = {
  draft: "draft",
  geolocated: "geolocation",
};

/** What closing does, per row, as the dialog's opening sentence. */
const CLOSE_HELP: Partial<Record<EventStatus, Concept>> = {
  draft: "close_detection",
  geolocated: "close_geolocated",
};

/** What this row is called in the close copy (see `CLOSE_NOUN`). */
function closeNoun(status: EventStatus): string {
  return CLOSE_NOUN[status] ?? "event";
}

/** The row's own close label, as the menu item and the dialog's confirm button print it. */
export function closeActionLabel(status: EventStatus): string {
  return `Close this ${closeNoun(status)}`;
}

function previewSourceTitle(source: { title: string; first_url: string | null }): string {
  const trimmed = source.title.trim();
  if (trimmed) return trimmed;
  if (source.first_url) {
    const host = safeHostname(source.first_url);
    if (host) return host;
  }
  return "Source";
}

function keptReasons(
  source: EventClosePreview["kept_sources"][number],
): ReactNode[] {
  const parts: ReactNode[] = [];
  if (source.is_foreign) {
    parts.push(
      source.owner ? `owned by ${source.owner.username}` : "owned by another analyst",
    );
  }
  const refs: ReactNode[] = [
    ...source.citing_events.map((ev) => (
      <Link key={`e-${ev.id}`} href={eventHref(ev.id)} target="_blank" className={TEXT_LINK}>
        {ev.title}
      </Link>
    )),
    ...source.citing_cases.map((c) => (
      <Link key={`c-${c.id}`} href={caseHref(c.id)} target="_blank" className={TEXT_LINK}>
        {c.title}
      </Link>
    )),
  ];
  if (source.hidden_event_count > 0) {
    refs.push(countLabel(source.hidden_event_count, "other event"));
  }
  if (source.hidden_case_count > 0) {
    refs.push(countLabel(source.hidden_case_count, "other case"));
  }
  if (refs.length > 0) {
    parts.push(
      <>
        cited by{" "}
        {refs.map((ref, index) => (
          <Fragment key={index}>
            {index > 0 && ", "}
            {ref}
          </Fragment>
        ))}
      </>,
    );
  }
  return parts;
}

interface CloseEventDialogProps {
  eventId: string;
  /** The row's current status, which names the row in the copy. */
  status: EventStatus;
  /** Called with the closed event on success (the parent refetches / routes). */
  onClosed: (closed: EventDetail) => void;
  /** Dismiss without closing. */
  onCancel: () => void;
  /** Hold the confirm while a sibling action is mid-flight. */
  disabled?: boolean;
}

/**
 * The close of an owner's edit page, opened from its red close button: a `ConfirmDialog` that
 * says what closing does, previews the source impact (optional deletion of unused owner sources
 * and why shared or foreign sources stay), then a required free-text reason, **Cancel** and
 * **Close this …**.
 */
export function CloseEventDialog({
  eventId,
  status,
  onClosed,
  onCancel,
  disabled = false,
}: CloseEventDialogProps) {
  const [reason, setReason] = useState("");
  const [emptyReason, setEmptyReason] = useState(false);
  const [previewState, setPreviewState] = useState<{
    eventId: string;
    data: EventClosePreview | null;
    deleteIds: string[];
  } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    getEventClosePreview(eventId, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setPreviewState({
            eventId,
            data,
            deleteIds:
              status === "draft" ? data.unused_sources.map((src) => src.source_id) : [],
          });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setPreviewState({ eventId, data: null, deleteIds: [] });
        }
      });
    return () => controller.abort();
  }, [eventId, status]);

  const previewLoading = previewState?.eventId !== eventId;
  const preview = previewState?.eventId === eventId ? previewState.data : null;
  const unusedSources = preview?.unused_sources ?? [];
  const keptSources = preview?.kept_sources ?? [];
  const deleteSourceIds = previewState?.eventId === eventId ? previewState.deleteIds : [];

  const toggleSource = (sourceId: string) => {
    setPreviewState((prev) => {
      if (!prev || prev.eventId !== eventId) return prev;
      const next = prev.deleteIds.includes(sourceId)
        ? prev.deleteIds.filter((id) => id !== sourceId)
        : [...prev.deleteIds, sourceId];
      return { ...prev, deleteIds: next };
    });
  };

  const noun = closeNoun(status);
  const help = CLOSE_HELP[status];

  const closeMutation = useMutation(
    () =>
      closeEvent(eventId, reason.trim(), {
        deleteSourceIds,
      }),
    {
      fallback: "Close failed",
      onSuccess: (closed) => onClosed(closed),
    },
  );

  const submit = () => {
    closeMutation.reset();
    if (!reason.trim()) {
      setEmptyReason(true);
      return;
    }
    void closeMutation.run();
  };

  return (
    <ConfirmDialog
      title={closeActionLabel(status)}
      confirmLabel={closeActionLabel(status)}
      confirmAction="delete"
      busyLabel="Closing…"
      busy={closeMutation.loading}
      confirmDisabled={disabled || previewLoading}
      error={closeMutation.error}
      tone="danger"
      onConfirm={submit}
      onCancel={onCancel}
    >
      {help && <p>{FIELD_HELP[help].text}</p>}

      {unusedSources.length > 0 && (
        <div className="space-y-2 border-t border-neutral-800 pt-2.5">
          <div className="space-y-0.5">
            <p className="text-xs font-medium text-neutral-300">
              Sources used only by this {noun}:
            </p>
            <p className="text-xs text-neutral-400">
              Switch on a source to delete it with this {noun}.
            </p>
          </div>
          <ul className="space-y-1 text-xs">
            {unusedSources.map((src) => {
              const title = previewSourceTitle(src);
              const isPicked = deleteSourceIds.includes(src.source_id);
              return (
                <li
                  key={src.source_id}
                  className={cn(
                    "-mx-1.5 flex items-center justify-between gap-2 rounded-md px-1.5 py-1 transition-colors",
                    isPicked && "bg-orange-500/10",
                  )}
                >
                  <span className="flex min-w-0 flex-wrap items-center gap-1.5">
                    <Link
                      href={sourceHref(src.source_id)}
                      target="_blank"
                      className={TEXT_LINK}
                    >
                      {title}
                    </Link>
                    {src.is_draft && <DraftPill />}
                  </span>
                  <Switch
                    on={isPicked}
                    onToggle={() => toggleSource(src.source_id)}
                    aria-label={`Delete ${title}`}
                  />
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {keptSources.length > 0 && (
        <div className="space-y-1.5 border-t border-neutral-800 pt-2.5">
          <p className="text-xs font-medium text-neutral-300">Sources that stay:</p>
          <ul className="space-y-1 text-xs text-neutral-400">
            {keptSources.map((src) => {
              const reasons = keptReasons(src);
              return (
                <li key={src.source_id} className="leading-relaxed">
                  <Link
                    href={sourceHref(src.source_id)}
                    target="_blank"
                    className={TEXT_LINK}
                  >
                    {previewSourceTitle(src)}
                  </Link>
                  {src.is_draft && (
                    <span className="ml-1.5 inline-flex align-middle">
                      <DraftPill />
                    </span>
                  )}
                  {reasons.length > 0 && (
                    <span>
                      :{" "}
                      {reasons.map((part, index) => (
                        <Fragment key={index}>
                          {index > 0 && "; "}
                          {part}
                        </Fragment>
                      ))}
                    </span>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}

      <div className="space-y-1.5">
        <span className="flex items-center justify-between gap-2">
          <span className="inline-flex items-center gap-1">
            <label htmlFor="close_reason" className={FORM_LABEL}>
              Close reason
            </label>
            <FieldHelp concept="close_reason" />
          </span>
          <CharCounter length={reason.length} max={CLOSE_REASON_MAX_LEN} />
        </span>
        <Textarea
          id="close_reason"
          rows={3}
          maxLength={CLOSE_REASON_MAX_LEN}
          value={reason}
          onChange={(e) => {
            setReason(e.target.value);
            if (emptyReason) setEmptyReason(false);
          }}
          invalid={emptyReason}
          aria-describedby={emptyReason ? "close_reason_error" : undefined}
          placeholder={`Why are you closing this ${noun}? (stays visible on the closed row)`}
        />
        {emptyReason && (
          <FieldError id="close_reason_error">A reason is required to close this {noun}.</FieldError>
        )}
      </div>
    </ConfirmDialog>
  );
}
