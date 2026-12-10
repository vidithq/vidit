"use client";

import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useRequireAuth } from "@/hooks/useRequireAuth";
import { useStoredDraft } from "@/hooks/useStoredDraft";
import { cn } from "@/lib/cn";
import { createEvent } from "@/lib/events";
import { countLabel } from "@/lib/format";
import { consumeSubmitHandoff } from "@/lib/osaHandoff";
import {
  citedMatchDraft,
  draftUrls,
  fetchCitingEventsForDrafts,
  modifiedOwnedSourceIds,
  withSourcePublishEventIds,
  type CitingEvent,
} from "@/lib/sources";
import { Callout } from "@/components/ui/Callout";
import { PageLoading, PageShell } from "@/components/ui/PageShell";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { FORM_SUCCESS_BANNER } from "@/components/ui/form-styles";
import { ImportArchivePanel } from "@/components/event-form/ImportArchivePanel";
import { ImportPostPanel } from "@/components/event-form/ImportPostPanel";
import type { ImportShell } from "@/components/event-form/importShell";
import { SubmitChooser } from "@/components/event-form/SubmitChooser";
import { OsaImportCard } from "@/components/osa/OsaImportCard";
import { EventFormShell, useEventForm } from "@/components/event-form/EventFormFields";
import {
  PUBLISH_CONFIRM,
  PublishActions,
  publishEventButton,
} from "@/components/records/PublishActions";
import {
  CITING_PAUSED,
  WRITE_FALLBACK,
  useEventWrite,
} from "@/components/event-form/useEventWrite";
import { PublishCitingEventsDialog } from "@/components/sources/PublishCitingEventsDialog";
import {
  EventSourceMatchesDialog,
  useEventSourcesProbe,
} from "@/components/sources/SourceProbeMatches";
import { useDraftGeolocatorsByline } from "@/components/event/useGeolocatorsByline";
import { DuplicateProbe } from "@/components/event-form/fields/DuplicateProbe";
import { eventHref, submitHref, type SubmitMode } from "@/lib/routes";

// The page's paths, differing only in where the work starts: `single` is one geolocation by hand,
// `xpost` reads one of your own X posts into a detection you review, `bulk` backfills an
// archive, `osa` uploads an OSA JSON or ZIP file.
const MODES: readonly SubmitMode[] = ["single", "xpost", "bulk", "osa"];

/** The path the `mode` query names; `null` is the chooser. */
function modeFrom(params: URLSearchParams): SubmitMode | null {
  return MODES.find((m) => m === params.get("mode")) ?? null;
}

export default function SubmitPage() {
  // `useSearchParams` opts out of static prerender, so Next requires a Suspense boundary.
  return (
    <Suspense fallback={<PageLoading />}>
      <SubmitForm />
    </Suspense>
  );
}

function SubmitForm() {
  const { user, loading: authLoading } = useRequireAuth();
  const router = useRouter();
  const searchParams = useSearchParams();

  const mode = modeFrom(searchParams);
  // Whether the entry under this one in the history is the chooser: the path was opened from it
  // on this page. Back then walks back to it, and otherwise opens it.
  const fromChooser = useRef(false);
  const lastMode = useRef(mode);
  useEffect(() => {
    fromChooser.current = mode !== null && lastMode.current === null;
    lastMode.current = mode;
  }, [mode]);

  // Every field the publish path fills, empty. A publish clicked while its floor is short
  // outlines the missing fields red.
  const form = useEventForm();
  // Above the shells with the draft: the picks survive a trip through the chooser.
  const geolocators = useDraftGeolocatorsByline();

  // The draft, the picks included, also survives a reload: it is stored in the browser for the
  // signed-in analyst, and a publish drops it.
  const draft = useMemo(
    () => ({ form: form.draft, geolocators: geolocators.picks }),
    [form.draft, geolocators.picks]
  );
  const stored = useStoredDraft(user ? `submit:${user.id}` : null, draft, (restored) => {
    form.restoreDraft(restored.form);
    geolocators.setPicks(restored.geolocators);
  });

  const [handoffNotice, setHandoffNotice] = useState<{ label: string; warnings: string[] } | null>(
    null,
  );
  useEffect(() => {
    if (mode !== "single" || !stored.ready) return;
    let active = true;
    void Promise.resolve().then(() => {
      if (!active) return;
      const handoff = consumeSubmitHandoff();
      if (!handoff) return;
      form.restoreDraft(handoff.draft);
      setHandoffNotice({ label: handoff.label, warnings: handoff.warnings });
    });
    return () => {
      active = false;
    };
    // Only consume a pending handoff when entering `single` once the stored draft settles.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, stored.ready]);

  const [confirmingProbe, setConfirmingProbe] = useState(false);
  const [citingPrompt, setCitingPrompt] = useState<{
    events: CitingEvent[];
    sourceIdsByEvent: Record<string, string[]>;
  } | null>(null);
  const [citingNote, setCitingNote] = useState("");

  const slotMatches = useEventSourcesProbe({
    enabled: mode === "single",
    sources: form.fields.sources,
    currentUsername: user?.username ?? null,
  });
  const hasProbeMatches = mode === "single" && slotMatches.length > 0;
  if (confirmingProbe && !hasProbeMatches) {
    setConfirmingProbe(false);
  }

  const checkCiting = async () => {
    if (!user || modifiedOwnedSourceIds(form.fields.sources, [], user.username).length === 0) {
      return false;
    }
    const found = await fetchCitingEventsForDrafts(form.fields.sources, {
      currentUsername: user.username,
    });
    if (found.events.length > 0) {
      setCitingPrompt(found);
      return true;
    }
    return false;
  };

  // Publishing is public, so the button arms on a first click and writes on the second.
  const publication = useEventWrite(form, {
    post: async (override) => {
      if (!override?.probeConfirmed && hasProbeMatches) {
        setConfirmingProbe(true);
        return CITING_PAUSED;
      }
      if (!override?.citing && (await checkCiting())) {
        setConfirmingProbe(false);
        return CITING_PAUSED;
      }
      const base = form.publishInput(geolocators.invitees);
      const citing = override?.citing;
      const sources = citing
        ? withSourcePublishEventIds(base.sources, citing.pickedEventIds, citing.sourceIdsByEvent)
        : base.sources;
      const note = citing && citing.pickedEventIds.length > 0 ? citing.note : undefined;
      const created = await createEvent({
        ...base,
        sources,
        ...(note !== undefined && { note }),
      });
      // The event is published: a refused link must not hold the redirect, or a retry would
      // publish it twice. The event page lists the links that hold.
      await form.siteLinks.save(created.id).catch(() => undefined);
      return created;
    },
    fallback: WRITE_FALLBACK.publish,
    onSuccess: (result) => {
      setConfirmingProbe(false);
      stored.clear();
      router.push(eventHref(result.id));
    },
    confirm: hasProbeMatches ? undefined : PUBLISH_CONFIRM,
    beforeWrite: () => {
      if (hasProbeMatches) {
        setConfirmingProbe(true);
        return false;
      }
      return true;
    },
  });

  if (authLoading || !user || !stored.ready) {
    return <PageLoading />;
  }

  // The page's sticky actions: the publish button counting the conditions it still misses, then
  // the banner.
  const actions = (
    <PublishActions
      disabled={publication.busy}
      error={confirmingProbe ? null : publication.error}
      help="action_submit"
      buttons={[publishEventButton(publication, "Publish geolocation")]}
    />
  );

  // A path's back arrow returns to the chooser.
  const backToChooser = () => (fromChooser.current ? router.back() : router.push(submitHref()));

  // The draft lives in `form`, above both shells, so it survives a trip through the chooser: the
  // fields reseed from it when the form opens again.
  if (mode === "single") {
    const handoffPanels = handoffNotice ? (
      <div className="space-y-2">
        <div
          role="status"
          className={cn(FORM_SUCCESS_BANNER, "flex items-center justify-between gap-3")}
        >
          <span>{handoffNotice.label}</span>
          <RemoveButton label="Dismiss notice" onClick={() => setHandoffNotice(null)} />
        </div>
        {handoffNotice.warnings.length > 0 && (
          <Callout as="ul" className="list-disc space-y-1 rounded-md py-2.5 pl-7 pr-3 text-xs">
            {handoffNotice.warnings.map((warning, i) => (
              <li key={i}>{warning}</li>
            ))}
          </Callout>
        )}
      </div>
    ) : undefined;

    const duplicateProbe = (
      <DuplicateProbe
        lat={form.fields.lat}
        lng={form.fields.lng}
        sourceUrl={form.fields.sources.flatMap(draftUrls)[0] ?? ""}
        eventDate={form.fields.eventDate}
      />
    );

    // No `onSubmit`: the publishes are explicit buttons, and one clicked while its floor is short
    // flags the missing fields red.
    return (
      <>
        <EventFormShell
          form={form}
          title="Submit"
          byline={geolocators.byline}
          onBack={backToChooser}
          actions={actions}
          panels={
            <>
              {handoffPanels}
              {duplicateProbe}
            </>
          }
        />
        {confirmingProbe && hasProbeMatches && (
          <EventSourceMatchesDialog
            slotMatches={slotMatches}
            totalSources={form.fields.sources.length}
            currentUsername={user.username}
            busy={publication.busy}
            error={publication.error}
            onCiteSlot={(draftKey, detail) => {
              form.set("sources")((prev) =>
                prev.map((d) =>
                  d.key === draftKey ? citedMatchDraft(d, detail, user.username) : d,
                ),
              );
            }}
            onConfirm={() => publication.commit({ probeConfirmed: true })}
            onCancel={() => {
              publication.reset();
              setConfirmingProbe(false);
            }}
          />
        )}
        {citingPrompt && (
          <PublishCitingEventsDialog
            events={citingPrompt.events}
            note={citingNote}
            setNote={setCitingNote}
            title="Publish to your other events too?"
            description="Your other published events cite the edited source. Each event you include gets a new version with the edited source, which asks for a new approval."
            onlyLabel="Publish this event only"
            includeLabel={(count) => `Publish with ${countLabel(count, "other event")}`}
            onCancel={() => setCitingPrompt(null)}
            onPublishOnly={() => {
              const active = citingPrompt;
              setCitingPrompt(null);
              publication.commit({
                probeConfirmed: true,
                citing: {
                  pickedEventIds: [],
                  sourceIdsByEvent: active.sourceIdsByEvent,
                  note: "",
                },
              });
            }}
            onPublishWithEvents={(pickedEventIds) => {
              const active = citingPrompt;
              setCitingPrompt(null);
              publication.commit({
                probeConfirmed: true,
                citing: {
                  pickedEventIds,
                  sourceIdsByEvent: active.sourceIdsByEvent,
                  note: citingNote,
                },
              });
            }}
          />
        )}
      </>
    );
  }

  // All import entries take the chooser's shell, their submit pinned like the form's publishes.
  const importShell: ImportShell = ({ actions, body, column }) => (
    <PageShell title="Submit" column={column} back onBack={backToChooser} stickyActions={actions}>
      {body}
    </PageShell>
  );
  if (mode === "xpost") return <ImportPostPanel username={user.username} shell={importShell} />;
  if (mode === "bulk") return <ImportArchivePanel username={user.username} shell={importShell} />;
  if (mode === "osa") return <OsaImportCard username={user.username} shell={importShell} />;

  return (
    <PageShell title="Submit" column="wide">
      <SubmitChooser />
    </PageShell>
  );
}
