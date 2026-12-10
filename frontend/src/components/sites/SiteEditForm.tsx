"use client";

import { useEffect, useId, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { RotateCcw } from "lucide-react";

import { RecordShell } from "@/components/records/RecordShell";
import { SectionHeader } from "@/components/records/SectionHeader";
import { VersionNotePanel } from "@/components/records/VersionNotePanel";
import { PublishActions, PUBLISHING_LABEL, usePublishAction } from "@/components/records/PublishActions";
import {
  snapshotMismatchHeading,
  SnapshotMismatchList,
} from "@/components/sources/ArchivedCopies";
import { SourceBlock } from "@/components/sources/SourceBlock";
import { SourcesRow } from "@/components/sources/SourcesRow";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { IncompleteFormAnnouncer } from "@/components/ui/IncompleteFormAnnouncer";
import type { HorizontalScrollerHandle } from "@/components/ui/HorizontalScroller";
import { PageColumns } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { useMutation } from "@/hooks/useMutation";
import { cn } from "@/lib/cn";
import type { components } from "@/lib/api-types";
import { nothingChangedMessage } from "@/lib/versions";
import { formatDate } from "@/lib/format";
import { CONTOUR_REQUIREMENT, zoneVertices } from "@/lib/siteZone";
import { positionsBounds } from "@/lib/viewport";
import {
  contourOfSource,
  saveSiteVersion,
  siteHref,
  sortSources,
  utcDay,
  type Site,
  type SiteSource,
  type SiteKind,
  type SiteVersionCreate,
  type Zone,
} from "@/lib/sites";
import { sourceName, sourceWriteError } from "@/lib/sources";
import { padBounds } from "@/lib/viewport";
import { ContourDraft, SiteKindCard, SiteNameField, type ContourDraftValue } from "./SiteFormFields";
import { ShowOnMap, removeSourceLabel, siteSourceExtras, siteSourceMention } from "./SiteSourceBlock";
import { SiteSourceEditor, useSiteSourceDraft } from "./SiteSourceEditor";

type Author = components["schemas"]["AuthorRef"];

/** The contour key of the source the form adds, beside the live sources' ids. */
const ADDED = "added";

function safeUtcDay(iso: string | null | undefined): string | null {
  if (!iso || Number.isNaN(Date.parse(iso))) return null;
  return utcDay(iso);
}

/**
 * The owner's edit of a site, laid out like the site page: the name typed in the page title, the
 * Sources section (each source with its filer's Remove, and **Add a source**) in the main column;
 * the Location block, where the owner draws the contour of one
 * source, then the Details block with the kind, in the side column. One **Publish version N** writes
 * everything through `POST /sites/{id}/versions`, which files one version: like an event edit, its
 * first click asks for the optional note that version keeps, and an edit that changes nothing is
 * refused there, not counted on the button.
 *
 * A source is removed once it carries no contour: the owner first redraws that contour on another
 * source, or clears it with **Start over**. The site keeps at least one source with a contour.
 */
export function SiteEditForm({
  site,
  owner,
  initialSource,
}: {
  site: Site;
  owner: Author;
  /** The source the Location block opens on (`?source=`). */
  initialSource: string | null;
}) {
  const router = useRouter();
  const [name, setName] = useState(site.name);
  const [kind, setKind] = useState<SiteKind | "">(site.kind);
  const formId = useId();
  const [adding, setAdding] = useState(false);
  // The new source leads the row, so adding one scrolls the row back to it.
  const scroller = useRef<HorizontalScrollerHandle>(null);
  useEffect(() => {
    if (adding) scroller.current?.show(0);
  }, [adding]);
  const newSource = useSiteSourceDraft();
  const [removed, setRemoved] = useState<ReadonlySet<string>>(new Set());
  const [drafts, setDrafts] = useState<Record<string, ContourDraftValue>>({});
  const [attempt, setAttempt] = useState(0);
  const [note, setNote] = useState("");
  const [confirmingSave, setConfirmingSave] = useState(false);

  const sources = sortSources(site.sources);
  const addedName = sourceName(sources.length);
  const kept = sources.filter((i) => !removed.has(i.id));
  const keys = [...kept.map((i) => i.id), ...(adding ? [ADDED] : [])];
  const current = site.contours.find((c) => c.id === site.contour_id);
  const [picked, setPicked] = useState(
    initialSource && sources.some((i) => i.id === initialSource)
      ? initialSource
      : (current?.source_id ?? sources[0]?.id ?? ""),
  );
  const pickedKey = keys.includes(picked) ? picked : (keys[0] ?? "");

  const liveZone = (key: string): Zone | null =>
    key === ADDED ? null : (contourOfSource(site.contours, key)?.zone ?? null);
  const zoneOf = (key: string): Zone | null | "open" => {
    const draft = drafts[key];
    return draft === undefined ? liveZone(key) : draft;
  };
  const setDraft = (key: string, value: ContourDraftValue) =>
    setDrafts((prev) => {
      const next = { ...prev };
      if (value === undefined) delete next[key];
      else next[key] = value;
      return next;
    });
  const pickSource = (nextKey: string) => {
    if (nextKey !== pickedKey && drafts[pickedKey] === "open") {
      setDraft(pickedKey, undefined);
    }
    setPicked(nextKey);
  };

  const changes = Object.entries(drafts).filter(([key]) => key !== ADDED || adding);
  const contours: SiteVersionCreate["contours"] = changes.flatMap(([key, value]) =>
    value === undefined || value === "open"
      ? []
      : [key === ADDED ? { added_source: 0, zone: value } : { source_id: key, zone: value }],
  );
  const open = changes.some(([, value]) => value === "open");
  const anyContour = keys.some((key) => {
    const zone = zoneOf(key);
    return zone !== null && zone !== "open";
  });
  const changed =
    name.trim() !== site.name ||
    kind !== site.kind ||
    adding ||
    removed.size > 0 ||
    contours.length > 0;
  const missing = [
    ...(name.trim() ? [] : ["Name"]),
    ...(adding ? newSource.missing : []),
    ...(open ? [CONTOUR_REQUIREMENT] : []),
    ...(anyContour ? [] : ["A source with a contour"]),
  ];
  const flagged = attempt > 0;

  const effectiveContourDates: string[] = [];
  for (const source of kept) {
    const zone = zoneOf(source.id);
    if (zone !== null && zone !== "open" && safeUtcDay(source.captured_at)) {
      effectiveContourDates.push(source.captured_at!);
    }
  }
  const addedCapturedAt = adding ? newSource.payload().captured_at : "";
  if (adding) {
    const addedZone = zoneOf(ADDED);
    if (addedZone !== null && addedZone !== "open" && safeUtcDay(addedCapturedAt)) {
      effectiveContourDates.push(addedCapturedAt);
    }
  }
  const latestContourCapturedAt = effectiveContourDates.reduce<string | null>((latest, iso) => {
    const day = safeUtcDay(iso);
    const latestDay = safeUtcDay(latest);
    if (!day) return latest;
    return !latestDay || day > latestDay ? iso : latest;
  }, null);
  const predatedContours: { key: string; label: string; capturedAt: string }[] = [];
  const latestDay = safeUtcDay(latestContourCapturedAt);
  if (latestDay) {
    for (const [key, value] of changes) {
      if (value === undefined || value === "open" || value === null) continue;
      if (key === ADDED) {
        const day = safeUtcDay(addedCapturedAt);
        if (day && day < latestDay) {
          predatedContours.push({ key, label: addedName, capturedAt: addedCapturedAt });
        }
      } else {
        const source = kept.find((s) => s.id === key);
        const day = safeUtcDay(source?.captured_at);
        if (source?.captured_at && day && day < latestDay) {
          predatedContours.push({
            key,
            label: siteSourceMention(source),
            capturedAt: source.captured_at,
          });
        }
      }
    }
  }
  const snapshotMismatches = adding ? newSource.mismatchedSnapshots : [];
  const hasPredatedContours = predatedContours.length > 0;
  const hasSnapshotMismatches = snapshotMismatches.length > 0;
  const hasWarnings = hasPredatedContours || hasSnapshotMismatches;

  if (confirmingSave && !hasWarnings) {
    setConfirmingSave(false);
  }

  const save = useMutation(
    () =>
      saveSiteVersion(site.id, {
        version_no: site.version_no,
        name: name.trim(),
        kind: kind as SiteKind,
        added_sources: adding ? [newSource.payload()] : [],
        removed_source_ids: [...removed],
        contours,
        note,
      }),
    {
      fallback: "The site was not published. Try again.",
      onError: sourceWriteError,
      onSuccess: () => {
        setConfirmingSave(false);
        router.push(siteHref(site.id));
      },
    },
  );
  const publishLabel = `Publish version ${site.version_no + 1}`;
  const write = usePublishAction({
    check: () => {
      setAttempt((n) => n + 1);
      if (missing.length > 0) return false;
      const held = !changed ? nothingChangedMessage(site.version_no) : adding ? newSource.held : null;
      save.setError(held);
      if (held !== null) return false;
      if (hasWarnings) {
        save.reset();
        setConfirmingSave(true);
        return false;
      }
      return true;
    },
    write: () => void save.run(),
    ask: !hasWarnings,
  });

  const sourceControls = (source: SiteSource) => {
    if (source.author?.id !== owner.id) return null;
    if (removed.has(source.id)) {
      return (
        <>
          <Pill tone="danger">Removed on publish</Pill>
          <Button
            icon
            variant="ghost"
            aria-label={`Keep ${siteSourceMention(source)}`}
            onClick={() => setRemoved((prev) => new Set([...prev].filter((id) => id !== source.id)))}
          >
            <RotateCcw size={14} />
          </Button>
        </>
      );
    }
    const carries = zoneOf(source.id) !== null;
    return (
      <RemoveButton
        label={removeSourceLabel(source, carries)}
        disabled={carries}
        onClick={() => setRemoved((prev) => new Set([...prev, source.id]))}
      />
    );
  };

  const pickedZone = zoneOf(pickedKey);
  const bounds = positionsBounds(site.contours.flatMap((c) => zoneVertices(c.zone)));

  return (
    <>
      <RecordShell
        title="Edit the site"
        titleField={
          <SiteNameField value={name} onChange={setName} invalid={flagged && !name.trim()} form={formId} />
        }
        backFallback={siteHref(site.id)}
        actions={{
          pinned: (
            <PublishActions
              disabled={save.loading}
              error={confirmingSave ? null : save.error}
              buttons={[
                {
                  action: write,
                  label: publishLabel,
                  busyLabel: PUBLISHING_LABEL,
                  busy: save.loading,
                  variant: "primary",
                  icon: "publish",
                  form: formId,
                  missing: missing.map((label) => ({ label })),
                  ...(!hasWarnings && {
                    ask: {
                      label: "Version note",
                      content: (
                        <VersionNotePanel
                          note={note}
                          setNote={setNote}
                          publishLabel={publishLabel}
                          onPublish={write.confirmAsk}
                        />
                      ),
                    },
                  }),
                },
              ]}
            />
          ),
          below: <IncompleteFormAnnouncer attempt={attempt} missing={attempt > 0 ? missing : []} />,
        }}
        form={{
          id: formId,
          noValidate: true,
          onSubmit: (e) => {
            e.preventDefault();
            if (!save.loading) write.attempt();
          },
        }}
      >
        <PageColumns
          main={
            <SourcesRow
              ref={scroller}
              count={kept.length + (adding ? 1 : 0)}
              invalid={flagged && adding && newSource.missing.length > 0}
              actions={
                !adding && (
                  <Button
                    action="add"
                    variant="secondary"
                    onClick={() => {
                      setAdding(true);
                      pickSource(ADDED);
                    }}
                  >
                    Add a source
                  </Button>
                )
              }
            >
              {adding && (
                <SiteSourceEditor
                  state={newSource}
                  flagged={flagged}
                  name={addedName}
                  actions={
                    <>
                      <ShowOnMap
                        name={addedName}
                        shown={pickedKey === ADDED}
                        onShow={() => pickSource(ADDED)}
                      />
                      <RemoveButton
                        label="Discard the new source"
                        onClick={() => {
                          setAdding(false);
                          setDraft(ADDED, undefined);
                        }}
                      />
                    </>
                  }
                />
              )}
              {sources.map((source, index) => {
                const zone = zoneOf(source.id);
                return (
                  <SourceBlock
                    key={source.id}
                    source={source}
                    index={index}
                    alt={site.name}
                    wide={sources.length === 1 && !adding}
                    {...siteSourceExtras({
                      source,
                      contour: zone && zone !== "open" ? { zone } : null,
                      shown: source.id === pickedKey,
                      onShow: () => pickSource(source.id),
                      controls: sourceControls(source),
                    })}
                    className={cn(
                      source.id === pickedKey && "border-orange-500/50",
                      removed.has(source.id) && "opacity-60",
                    )}
                  />
                );
              })}
            </SourcesRow>
          }
          side={
            <>
              <SectionHeader
                name="location"
                concept="site_location"
                besideScroller
                slot={{
                  invalid: flagged && (open || !anyContour),
                  content: (
                    <div className="space-y-3">
                      {pickedKey && (
                        <ContourDraft
                          key={pickedKey}
                          live={liveZone(pickedKey)}
                          start={pickedZone === "open" ? liveZone(pickedKey) : pickedZone}
                          reference={liveZone(pickedKey) ?? site.zone}
                          onChange={(value) => setDraft(pickedKey, value)}
                          bounds={bounds ? padBounds(bounds) : undefined}
                          invalid={flagged && (pickedZone === "open" || !anyContour)}
                        />
                      )}
                    </div>
                  ),
                }}
              />
              <SectionHeader
                name="details"
                concept="site_details"
                slot={{ content: <SiteKindCard value={kind} onChange={setKind} invalid={flagged && !kind} /> }}
              />
            </>
          }
        />
      </RecordShell>
      {confirmingSave && hasWarnings && (
        <ConfirmDialog
          title={
            hasPredatedContours
              ? predatedContours.length === 1
                ? "Contour predates the current zone"
                : "Contours predate the current zone"
              : snapshotMismatchHeading(snapshotMismatches.length)
          }
          confirmLabel="Publish anyway"
          confirmAction="publish"
          busyLabel={PUBLISHING_LABEL}
          busy={save.loading}
          error={save.error}
          className="w-[min(34rem,calc(100vw-3rem))]"
          onConfirm={() => void save.run()}
          onCancel={() => {
            save.reset();
            setConfirmingSave(false);
          }}
        >
          {hasPredatedContours && latestContourCapturedAt && (
            predatedContours.length === 1 ? (
              <p>
                This source predates the current contour, from{" "}
                {formatDate(latestContourCapturedAt)}. A contour drawn on it holds from{" "}
                {formatDate(predatedContours[0].capturedAt)} until then, and the current zone
                stays as it is.
              </p>
            ) : (
              <div className="space-y-2">
                <p>
                  These sources predate the current contour, from{" "}
                  {formatDate(latestContourCapturedAt)}. Contours drawn on them hold until then,
                  and the current zone stays as it is.
                </p>
                <ul className="space-y-1 text-xs text-neutral-300">
                  {predatedContours.map((entry) => (
                    <li key={entry.key}>
                      <span className="font-medium text-neutral-200">{entry.label}</span>: holds
                      from {formatDate(entry.capturedAt)} until{" "}
                      {formatDate(latestContourCapturedAt)}.
                    </li>
                  ))}
                </ul>
              </div>
            )
          )}
          {hasSnapshotMismatches &&
            (hasPredatedContours ? (
              <div className="space-y-2 border-t border-neutral-800 pt-3">
                <p className="text-xs font-medium text-neutral-300">
                  {snapshotMismatchHeading(snapshotMismatches.length)}
                </p>
                <SnapshotMismatchList mismatches={snapshotMismatches} />
              </div>
            ) : (
              <>
                <p>Check that you pasted the right archived copy before publishing.</p>
                <SnapshotMismatchList mismatches={snapshotMismatches} />
              </>
            ))}
          <div className="border-t border-neutral-800 pt-3">
            <VersionNotePanel
              note={note}
              setNote={setNote}
              onPublish={() => void save.run()}
              autoFocus={false}
            />
          </div>
        </ConfirmDialog>
      )}
    </>
  );
}
