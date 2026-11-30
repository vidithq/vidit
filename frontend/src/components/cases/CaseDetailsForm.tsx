"use client";

import { useEffect, useId, useMemo, useState, type ComponentProps } from "react";

import { CaseCoverage } from "@/components/cases/CaseCoverage";
import { CaseDetails, CaseShell } from "@/components/cases/CaseShell";
import { CaseSourcesField } from "@/components/cases/CaseSourcesField";
import { EventPicker } from "@/components/cases/EventPicker";
import { LazyRichTextEditor } from "@/components/editor/LazyRichTextEditor";
import type { ItemSource } from "@/components/items";
import {
  PublishActions,
  SAVING_LABEL,
  usePublishAction,
} from "@/components/records/PublishActions";
import { TitleField } from "@/components/records/TitleField";
import { Button, type ButtonAction } from "@/components/ui/Button";
import { CharCounter } from "@/components/ui/CharCounter";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { IncompleteFormAnnouncer } from "@/components/ui/IncompleteFormAnnouncer";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import {
  CASE_DESCRIPTION_MAX_LEN,
  CASE_TITLE_MAX_LEN,
  dedupeHeldEvents,
  type CaseDescription,
  type PickableEvent,
} from "@/lib/cases";
import { htmlText } from "@/lib/proofHtml";

const EMPTY_DESCRIPTION: CaseDescription = "";

type CaseField = "title" | "description";

/** What the submit still refuses, one entry per field: blank, or past its cap. */
function missingCaseFields(
  title: string,
  descriptionText: string,
): { key: CaseField; label: string }[] {
  const missing: { key: CaseField; label: string }[] = [];
  if (!title.trim()) missing.push({ key: "title", label: "Title" });
  else if (title.length > CASE_TITLE_MAX_LEN) {
    missing.push({
      key: "title",
      label: `Title (${CASE_TITLE_MAX_LEN} characters at most)`,
    });
  }
  if (!descriptionText) missing.push({ key: "description", label: "Description" });
  else if (descriptionText.length > CASE_DESCRIPTION_MAX_LEN) {
    missing.push({
      key: "description",
      label: `Description (${CASE_DESCRIPTION_MAX_LEN} characters at most)`,
    });
  }
  return missing;
}

/**
 * The one page behind every case write (`/cases/new` and `/cases/{id}/edit`):
 * title, description, and which of the analyst's events it holds. A caller passes the page name,
 * the owner and the starting values, and is handed all three on submit.
 *
 * It fills `CaseShell`, the case page's columns: the Title field in the title's place,
 * **Cancel** and the submit pinned top right, the Description and `<EventPicker>` in the main
 * column, and in the side column the held events on the map and the Details they add up to.
 * The submit and the Title field sit outside the `<form>` and join it through its `id`, so
 * Enter in the title still submits.
 *
 * Title and description are required. The submit stays clickable and carries a `<CountBadge>` of
 * what it still refuses (a blank or over-long value). A click on an incomplete form submits
 * nothing: it turns those fields red until they are filled, and `IncompleteFormAnnouncer` reads
 * the gaps to a screen reader.
 *
 * **The description is written in `<RichTextEditor>`** with `allowImages={false}` (no upload path,
 * and the server drops the node). The form holds the HTML body, and its counter measures the
 * plain-text projection (`htmlText`), the reading the server caps, so markup costs nothing.
 *
 * The pending event set is rows, not ids, because the held card and the map render what the
 * case will hold. It is seeded from `initialEvents` and handed back as ids on submit.
 *
 * `matched` is a search match the caller adds after the save, shown a page at a time in the held
 * card (`EventPicker`). Its rows are not the form's: removing one goes to the caller, and the ids
 * handed back on submit are the picks alone. Details counts the whole match, and states the span
 * once every matched row has loaded.
 */
export function CaseDetailsForm({
  title: pageTitle,
  owner,
  backFallback,
  initialTitle = "",
  initialDescription = EMPTY_DESCRIPTION,
  initialEvents = [],
  initialSources = [],
  username,
  hint,
  submitLabel,
  submitAction,
  onSubmit,
  onCancel,
  onDelete,
  deleteBusy = false,
  deleteLabel = "Drop this case",
  busy = false,
  error,
  matched,
  onEventsChange,
}: {
  /** The page's name: a visually hidden `h1` and the browser tab's title. */
  title: string;
  /** Whose case it is: the byline under the title. */
  owner: ComponentProps<typeof CaseShell>["owner"];
  /** Where Back lands when the session has nothing to return to. */
  backFallback: string;
  /** Seed for an edit; empty for a create. */
  initialTitle?: string;
  /** The editor reads it once, at construction. */
  initialDescription?: CaseDescription;
  /** The current items on an edit, the `?event=` event on a create. */
  initialEvents?: PickableEvent[];
  /** The current collected sources on an edit; empty on a create. */
  initialSources?: ItemSource[];
  /** Whose events the picker lists: the signed-in analyst. */
  username: string;
  /** A line under the description (the create page). */
  hint?: string;
  /** The verb: *Create case*, *Save case*, *Create and add*. */
  submitLabel: string;
  /** The action the verb names: *newCase* for a create, *save* for an edit. */
  submitAction: ButtonAction;
  onSubmit: (
    title: string,
    description: CaseDescription,
    eventIds: string[],
    sourceIds: string[],
  ) => void;
  onCancel: () => void;
  /** When set, renders a red in-place confirming trash button beside Cancel and Save. */
  onDelete?: () => void;
  deleteBusy?: boolean;
  deleteLabel?: string;
  /** The caller's write is in flight. */
  busy?: boolean;
  error?: string | null;
  /** A search match the caller adds after the save (`EventPicker`'s `matched`). */
  matched?: ComponentProps<typeof EventPicker>["matched"];
  /** The held count, each time it changes, for a caller whose submit label follows it. */
  onEventsChange?: (count: number) => void;
}) {
  const [title, setTitle] = useState(initialTitle);
  const [description, setDescription] = useState(initialDescription);
  const [events, setEvents] = useState<PickableEvent[]>(initialEvents);
  const [sources, setSources] = useState<ItemSource[]>(initialSources);
  useEffect(() => {
    onEventsChange?.(events.length);
  }, [events.length, onEventsChange]);
  // Counts blocked submits: 0 shows no flags, and each new attempt replays the notice.
  const [attempt, setAttempt] = useState(0);
  const formId = useId();

  // Pending state only; the guard keeps a held row from printing twice.
  const addEvent = (event: PickableEvent) =>
    setEvents((current) =>
      current.some((held) => held.id === event.id)
        ? current
        : [...current, event],
    );
  const removeEvent = (eventId: string) =>
    setEvents((current) => current.filter((held) => held.id !== eventId));

  const addSource = (source: ItemSource) =>
    setSources((current) =>
      current.some((held) => held.id === source.id)
        ? current
        : [...current, source],
    );
  const removeSource = (sourceId: string) =>
    setSources((current) => current.filter((held) => held.id !== sourceId));

  // Plain-text projection, as `services/cases` measures it server-side.
  const descriptionText = htmlText(description);
  const titleOver = title.length > CASE_TITLE_MAX_LEN;
  const descriptionOver =
    descriptionText.length > CASE_DESCRIPTION_MAX_LEN;
  const missing = missingCaseFields(title, descriptionText);
  // An over-long value is red as soon as it is typed, like its counter; a blank one after a blocked submit.
  const flagged = (key: CaseField) =>
    attempt > 0 && missing.some((m) => m.key === key);
  const titleInvalid = titleOver || flagged("title");
  const descriptionInvalid = descriptionOver || flagged("description");

  // What the save holds, for the map and Details: the picks, then the matched rows loaded so far.
  const { events: held, count: heldCount } = useMemo(
    () => dedupeHeldEvents(events, matched),
    [events, matched],
  );
  const dates = held.flatMap((event) => (event.occurred_date ? [event.occurred_date] : [])).sort();
  const spanKnown = !matched?.walk.hasMore;

  const submitWrite = usePublishAction({
    check: () => {
      if (missing.length > 0) {
        setAttempt((n) => n + 1);
        return false;
      }
      return true;
    },
    write: () =>
      onSubmit(
        title.trim(),
        description,
        events.map((event) => event.id),
        sources.map((source) => source.id),
      ),
  });

  const anyBusy = busy || deleteBusy;
  const actions = (
    <PublishActions
      disabled={anyBusy}
      error={error}
      beforeButtons={
        <Button action="cancel" type="button" variant="ghost" disabled={anyBusy} onClick={onCancel}>
          Cancel
        </Button>
      }
      buttons={[
        {
          action: submitWrite,
          label: submitLabel,
          busyLabel: SAVING_LABEL,
          busy,
          variant: "primary",
          icon: submitAction,
          form: formId,
          missing,
        },
      ]}
      trailing={
        onDelete && (
          <ConfirmButton
            icon
            label={deleteLabel}
            disabled={anyBusy}
            onConfirm={onDelete}
          />
        )
      }
    />
  );

  return (
    <CaseShell
      title={pageTitle}
      titleField={
        <TitleField
          value={title}
          onChange={setTitle}
          invalid={titleInvalid}
          form={formId}
          placeholder="Title, e.g. Kupiansk rail corridor: three days of strikes"
          concept="case_title"
          maxLength={CASE_TITLE_MAX_LEN}
        />
      }
      owner={owner}
      backFallback={backFallback}
      actions={actions}
      below={
        <IncompleteFormAnnouncer
          attempt={attempt}
          missing={attempt > 0 ? missing.map((m) => m.label) : []}
        />
      }
      form={{
        id: formId,
        // `noValidate`: the red outlines and IncompleteFormAnnouncer own required-field feedback.
        noValidate: true,
        onSubmit: (e) => {
          e.preventDefault();
          if (!anyBusy) submitWrite.attempt();
        },
      }}
      main={
        <>
          <section>
            <div className="mb-3 flex items-center justify-between gap-2">
              <SectionEyebrow title="Description" margin="none" invalid={descriptionInvalid} />
              <CharCounter
                length={descriptionText.length}
                max={CASE_DESCRIPTION_MAX_LEN}
              />
            </div>
            {/* The editor is a contenteditable div, not a form control, so the group names it. */}
            <div role="group" aria-label="Description">
              <LazyRichTextEditor
                initialContent={initialDescription}
                onChange={setDescription}
                allowImages={false}
                invalid={descriptionInvalid}
              />
            </div>
            {hint && <p className="mt-1.5 text-xs text-neutral-500">{hint}</p>}
          </section>

          <EventPicker
            username={username}
            events={events}
            onAdd={addEvent}
            onRemove={removeEvent}
            matched={matched}
          />

          <CaseSourcesField
            sources={sources}
            onAdd={addSource}
            onRemove={removeSource}
          />
        </>
      }
      side={
        <>
          <CaseCoverage events={held} emptyMessage="The map shows the events you add." />
          <CaseDetails
            count={heldCount}
            first={spanKnown ? (dates[0] ?? null) : null}
            last={spanKnown ? (dates[dates.length - 1] ?? null) : null}
          />
        </>
      }
    />
  );
}
