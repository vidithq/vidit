"use client";

import { useEffect, useState } from "react";

import { CLOSE_REASON_MAX_LEN } from "@/lib/api-constants";
import { closeEvent, getEventClosePreview, type EventClosePreview } from "@/lib/events";
import { countLabel } from "@/lib/format";
import { useMutation } from "@/hooks/useMutation";
import type { EventDetail, EventStatus } from "@/types";
import { FIELD_HELP, type Concept } from "@/lib/fieldHelp";
import { caseItem, eventItem, sourceItem } from "@/components/items";
import { CharCounter } from "@/components/ui/CharCounter";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { FieldHelp } from "@/components/ui/FieldHelp";
import { Textarea } from "@/components/ui/Input";
import { FieldError } from "@/components/ui/ErrorNotice";
import { Item } from "@/components/ui/Item";
import { Switch } from "@/components/ui/Switch";
import { FORM_LABEL } from "@/components/ui/form-styles";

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

function closeNoun(status: EventStatus): string {
  return CLOSE_NOUN[status] ?? "event";
}

/** The button, menu item, and confirm label: *Close this draft*, *Close this geolocation*. */
export function closeActionLabel(status: EventStatus): string {
  return `Close this ${closeNoun(status)}`;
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
 * and why shared or foreign sources stay) using compact `Item` cards, then a required free-text
 * reason, **Cancel** and **Close this …**.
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
              status === "draft" ? data.unused_sources.map((src) => src.id) : [],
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
  const hasSources = unusedSources.length > 0 || keptSources.length > 0;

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
      className={hasSources ? "w-[min(34rem,calc(100vw-3rem))]" : undefined}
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
          <ul className="space-y-1">
            {unusedSources.map((src) => {
              const item = sourceItem(src);
              const isPicked = deleteSourceIds.includes(src.id);
              return (
                <li key={src.id}>
                  <Item
                    variant="compact"
                    {...item}
                    newTab
                    selected={isPicked}
                    actions={
                      <span className={item.badge ? "ml-1.5 inline-flex" : "inline-flex"}>
                        <Switch
                          on={isPicked}
                          onToggle={() => toggleSource(src.id)}
                          aria-label={`Delete ${item.title}`}
                        />
                      </span>
                    }
                  />
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {keptSources.length > 0 && (
        <div className="space-y-2 border-t border-neutral-800 pt-2.5">
          <p className="text-xs font-medium text-neutral-300">Sources that stay:</p>
          <ul className="space-y-3">
            {keptSources.map((kept) => {
              const hiddenParts: string[] = [];
              if (kept.hidden_event_count > 0) {
                hiddenParts.push(countLabel(kept.hidden_event_count, "other event"));
              }
              if (kept.hidden_case_count > 0) {
                hiddenParts.push(countLabel(kept.hidden_case_count, "other case"));
              }
              const hasVisibleCitations =
                kept.citing_events.length > 0 || kept.citing_cases.length > 0;
              const hasCitations = hasVisibleCitations || hiddenParts.length > 0;
              return (
                <li key={kept.source.id} className="space-y-1.5">
                  <Item variant="compact" {...sourceItem(kept.source)} newTab />
                  {(kept.is_foreign || hasCitations) && (
                    <div className="ml-3 space-y-1.5 border-l border-neutral-800 pl-3">
                      {kept.is_foreign && (
                        <p className="text-xs text-neutral-400">
                          {kept.source.owner
                            ? `Owned by ${kept.source.owner.username}`
                            : "Owned by another analyst"}
                        </p>
                      )}
                      {hasCitations && (
                        <div className="space-y-1">
                          <p className="text-xs text-neutral-400">Cited by:</p>
                          {hasVisibleCitations && (
                            <ul className="space-y-1">
                              {kept.citing_events.map((ev) => (
                                <li key={`e-${ev.id}`}>
                                  <Item variant="compact" {...eventItem(ev)} newTab />
                                </li>
                              ))}
                              {kept.citing_cases.map((c) => (
                                <li key={`c-${c.id}`}>
                                  <Item variant="compact" {...caseItem(c)} newTab />
                                </li>
                              ))}
                            </ul>
                          )}
                          {hiddenParts.length > 0 && (
                            <p className="text-xs text-neutral-500">
                              {hasVisibleCitations
                                ? `Plus ${hiddenParts.join(" and ")}`
                                : hiddenParts.join(" and ")}
                            </p>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </div>
      )}

      <div className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1">
            <label htmlFor="close-reason" className={FORM_LABEL}>
              Close reason
            </label>
            <FieldHelp concept="close_reason" />
          </span>
          <CharCounter length={reason.length} max={CLOSE_REASON_MAX_LEN} />
        </div>
        <Textarea
          id="close-reason"
          value={reason}
          onChange={(e) => {
            setReason(e.target.value);
            if (emptyReason && e.target.value.trim()) setEmptyReason(false);
          }}
          rows={3}
          maxLength={CLOSE_REASON_MAX_LEN}
          placeholder={`Why are you closing this ${noun}? (stays visible on the closed row)`}
          invalid={emptyReason}
          autoFocus
        />
        {emptyReason && <FieldError alert>A reason is required to close this {noun}.</FieldError>}
      </div>
    </ConfirmDialog>
  );
}
