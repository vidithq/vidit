"use client";

import { useState, type ReactNode } from "react";

import { eventItem } from "@/components/items";
import { VersionNotePanel } from "@/components/records/VersionNotePanel";
import { Button } from "@/components/ui/Button";
import { CountBadge } from "@/components/ui/CountBadge";
import { Dialog } from "@/components/ui/Dialog";
import { FieldError } from "@/components/ui/ErrorNotice";
import { Item } from "@/components/ui/Item";
import { Switch } from "@/components/ui/Switch";
import { cn } from "@/lib/cn";
import { missingSummary } from "@/lib/eventMeta";
import { countLabel } from "@/lib/format";
import type { CitingEvent } from "@/lib/sources";

const DEFAULT_DESCRIPTION =
  "These published events cite this source. Each event you include gets a new version with the edited source, which asks for a new approval.";

export function PublishCitingEventsDialog({
  events,
  note,
  setNote,
  title = "Publish to your events too?",
  description = DEFAULT_DESCRIPTION,
  onlyLabel = "Publish source only",
  includeLabel = (count) => `Publish source and ${countLabel(count, "event")}`,
  onCancel,
  onPublishOnly,
  onPublishWithEvents,
  children,
}: {
  events: CitingEvent[];
  note: string;
  setNote: (note: string) => void;
  title?: string;
  description?: string;
  onlyLabel?: string;
  includeLabel?: (count: number) => string;
  onCancel: () => void;
  onPublishOnly: () => void;
  onPublishWithEvents: (pickedEventIds: string[]) => void;
  children?: ReactNode;
}) {
  const [picked, setPicked] = useState<string[]>(() => events.map((event) => event.id));
  const [noteMissing, setNoteMissing] = useState(false);

  const missingNote = note.trim() === "" ? [{ label: "Version note" }] : [];

  const publishWithEvents = () => {
    if (picked.length === 0) return;
    if (missingNote.length > 0) {
      setNoteMissing(true);
      return;
    }
    onPublishWithEvents(picked);
  };

  return (
    <Dialog
      title={title}
      onClose={onCancel}
      showClose={false}
      className="w-[min(34rem,calc(100vw-3rem))] space-y-4"
    >
      <p className="text-neutral-300">{description}</p>
      <div className="space-y-2">
        {events.map((event) => {
          const isPicked = picked.includes(event.id);
          const toggle = () =>
            setPicked((prev) =>
              prev.includes(event.id) ? prev.filter((id) => id !== event.id) : [...prev, event.id],
            );
          return (
            <Item
              key={event.id}
              variant="list"
              {...eventItem(event)}
              badge={undefined}
              extra={[
                `Cites version ${event.cited_version_no}`,
                ...(event.approval_count > 0 ? [`Approved by ${event.approval_count}`] : []),
              ]}
              actions={
                <Switch on={isPicked} onToggle={toggle} aria-label={`Include ${event.title}`} />
              }
              onSelect={toggle}
              selectLabel={`Include ${event.title}`}
              selected={isPicked}
            />
          );
        })}
      </div>
      {children}
      <VersionNotePanel
        note={note}
        setNote={(next) => {
          setNote(next);
          setNoteMissing(false);
        }}
        onPublish={publishWithEvents}
        concept="source_version_note"
      />
      {noteMissing && <FieldError alert>Add a version note.</FieldError>}
      <div className="flex flex-wrap justify-end gap-2 max-sm:flex-col max-sm:items-end">
        <Button action="cancel" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
        <Button action="publish" variant="secondary" onClick={onPublishOnly}>
          {onlyLabel}
        </Button>
        {picked.length > 0 && (
          <CountBadge count={missingNote.length} label={missingSummary(missingNote)}>
            {(describedBy) => (
              <Button
                action="publish"
                variant="primary"
                aria-describedby={describedBy}
                className={cn(missingNote.length > 0 && "opacity-60")}
                onClick={publishWithEvents}
              >
                {includeLabel(picked.length)}
              </Button>
            )}
          </CountBadge>
        )}
      </div>
    </Dialog>
  );
}
