"use client";

import { useEffect, useId, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { FileArchive, FileJson, FilePen, Link2, MapPin, Upload } from "lucide-react";

import type { ImportShell } from "@/components/event-form/importShell";
import { StatusBadge } from "@/components/event/StatusBadge";
import { renderProof } from "@/components/records/ProofBody";
import { ACTION_ICONS, Button } from "@/components/ui/Button";
import { Callout } from "@/components/ui/Callout";
import { Card } from "@/components/ui/Card";
import { DetailCard, DetailRow } from "@/components/ui/DetailRow";
import { ErrorNotice, FieldError } from "@/components/ui/ErrorNotice";
import { FileManager } from "@/components/ui/FileManager";
import { Item } from "@/components/ui/Item";
import { OptionSearch } from "@/components/ui/OptionSearch";
import { PageColumns, PageLoading } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { FORM_LABEL, FORM_SUCCESS_BANNER } from "@/components/ui/form-styles";
import { META_LINE, TEXT_LINK } from "@/components/ui/styles";
import { useDetectionsCount } from "@/contexts/DetectionsContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useConflicts } from "@/hooks/useTaxonomy";
import { caseHref } from "@/lib/cases";
import { cn } from "@/lib/cn";
import { conflictOption, sortConflicts } from "@/lib/conflicts";
import { formatCoordinates } from "@/lib/coordinates";
import { plainError, readError, type ReadableError } from "@/lib/errors";
import { countLabel, formatDate, formatNumber, pluralNoun, safeHostname } from "@/lib/format";
import { posterFrameUrl } from "@/lib/mediaUrls";
import {
  OsaImportError,
  importOsaFile,
  isOsaImportFile,
  osaFileSizeRefusal,
  type OsaImportResult,
  type OsaValidationIssue,
} from "@/lib/osa";
import {
  setSubmitHandoff,
  stageOsaEventToDraft,
  stageOsaSourcesToDraft,
} from "@/lib/osaHandoff";
import {
  evaluateOsaEventStatus,
  matchEventConflicts,
  osaMarkdownToEditorHtml,
  osaSourceLabel,
  parseOsaFile,
  type ParsedOsaMedia,
  type ParsedOsaPackage,
  type ParsedOsaSource,
} from "@/lib/osaParser";
import {
  draftsHref,
  eventHref,
  profileHref,
  sourceHref,
  submitHref,
} from "@/lib/routes";
import { profileSearchHref } from "@/lib/search";
import { captureDeviceLabel } from "@/lib/sources";
import type { Tag } from "@/types";

function summarizeCounts(parts: Array<[number, string]>): string {
  return parts
    .filter(([count]) => count > 0)
    .map(([count, label]) => `${formatNumber(count)} ${label}`)
    .join(", ");
}

function sourceArchiveSummary(source: ParsedOsaSource): string | null {
  if (source.links.length === 0) return null;
  const archived = source.links.filter((link) => link.snapshotUrl !== null).length;
  return `${archived} of ${source.links.length} ${pluralNoun(source.links.length, "link")} archived`;
}

function MediaThumb({ media }: { media: ParsedOsaMedia | null }) {
  if (!media?.previewUrl) {
    return (
      <div className="flex aspect-video w-20 shrink-0 items-center justify-center rounded-md border border-neutral-800 bg-neutral-950 text-neutral-600">
        <Link2 size={14} aria-hidden />
      </div>
    );
  }
  return (
    <div className="relative aspect-video w-20 shrink-0 overflow-hidden rounded-md border border-neutral-800 bg-neutral-950">
      {media.kind === "video" ? (
        <video
          src={posterFrameUrl(media.previewUrl)}
          className="h-full w-full object-contain"
          preload="metadata"
          playsInline
          muted
        />
      ) : (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={media.previewUrl} alt="" className="h-full w-full object-cover" />
      )}
    </div>
  );
}

function ProofThumb({ src }: { src: string }) {
  return (
    <div className="relative aspect-video w-20 shrink-0 overflow-hidden rounded-md border border-neutral-800 bg-neutral-950">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={src} alt="" className="h-full w-full object-cover" />
    </div>
  );
}

function PreviewSourceItem({ source }: { source: ParsedOsaSource }) {
  const title = osaSourceLabel(source);
  const host = source.links[0]?.url ? safeHostname(source.links[0].url) : null;
  const archive = sourceArchiveSummary(source);
  const capture = captureDeviceLabel({
    capture_device: source.captureDevice,
    media: source.media,
  });
  const extra: string[] = [];
  if (host && host !== title) extra.push(host);
  if (archive) extra.push(archive);
  return (
    <Item
      variant="list"
      kind="source"
      title={title}
      media={
        source.media?.previewUrl
          ? {
              file: {
                storage_url: source.media.previewUrl,
                kind: source.media.kind,
                role: "source",
              },
              isGraphic: source.isGraphic,
            }
          : undefined
      }
      extra={extra}
      badge={capture ? <Pill tone="neutral">{capture}</Pill> : undefined}
    />
  );
}

export function OsaImportCard({ username, shell }: { username: string; shell?: ImportShell }) {
  const router = useRouter();
  const { refresh: refreshDetections } = useDetectionsCount();
  const conflictFieldId = useId();

  const [file, setFile] = useState<File | null>(null);
  const [parsed, setParsed] = useState<ParsedOsaPackage | null>(null);
  const [refused, setRefused] = useState(false);
  const [conflictId, setConflictId] = useState<string | null>(null);
  const [stagingLabel, setStagingLabel] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ReadableError | null>(null);
  const [issues, setIssues] = useState<OsaValidationIssue[]>([]);
  const [result, setResult] = useState<OsaImportResult | null>(null);

  const pickTokenRef = useRef(0);
  const parsedRef = useRef<ParsedOsaPackage | null>(null);

  useEffect(() => {
    return () => {
      parsedRef.current?.revoke();
      parsedRef.current = null;
    };
  }, []);

  const { conflicts, suggestedConflicts } = useConflicts();
  const { data: tagsData } = useApiResource<Tag[]>("/tags");
  const tags = useMemo(() => tagsData ?? [], [tagsData]);

  const conflictOptions = useMemo(
    () => sortConflicts(conflicts).map(conflictOption),
    [conflicts],
  );
  const suggestedOptions = useMemo(
    () => suggestedConflicts.slice(0, 3).map(conflictOption),
    [suggestedConflicts],
  );
  const selectedConflict = useMemo(
    () => conflicts.find((conflict) => conflict.id === conflictId) ?? null,
    [conflicts, conflictId],
  );

  // Re-resolve event topic QIDs whenever the conflicts list arrives.
  const resolvedEvents = useMemo(
    () => (parsed ? parsed.events.map((ev) => matchEventConflicts(ev, conflicts)) : []),
    [parsed, conflicts],
  );

  const eventRows = useMemo(
    () =>
      resolvedEvents.map((event) => ({
        event,
        readiness: evaluateOsaEventStatus(event, selectedConflict),
      })),
    [resolvedEvents, selectedConflict],
  );

  const geolocatedCount = useMemo(
    () => eventRows.filter((row) => row.readiness.status === "geolocated").length,
    [eventRows],
  );
  const draftCount = eventRows.length - geolocatedCount;
  const unlocatedCount = eventRows.filter(({ event }) => event.coords === null).length;
  const anyMissingConflict = useMemo(
    () => resolvedEvents.some((event) => event.matchedConflicts.length === 0),
    [resolvedEvents],
  );

  const resetFile = () => {
    pickTokenRef.current += 1;
    parsedRef.current?.revoke();
    parsedRef.current = null;
    setFile(null);
    setParsed(null);
    setRefused(false);
    setConflictId(null);
    setStagingLabel(null);
    setError(null);
    setIssues([]);
    setResult(null);
  };

  const handlePickFile = async (picked: File) => {
    const valid = isOsaImportFile(picked);
    resetFile();
    if (!valid) {
      setRefused(true);
      return;
    }
    const tooLarge = osaFileSizeRefusal(picked);
    if (tooLarge) {
      setError(plainError(tooLarge));
      return;
    }

    const token = ++pickTokenRef.current;
    setFile(picked);
    setStagingLabel(`Reading ${picked.name}…`);

    let pkg: ParsedOsaPackage;
    try {
      pkg = await parseOsaFile(picked, conflicts);
    } catch (err: unknown) {
      if (pickTokenRef.current !== token) return;
      setFile(null);
      setStagingLabel(null);
      setError(readError(err));
      return;
    }

    if (pickTokenRef.current !== token) {
      pkg.revoke();
      return;
    }

    if (pkg.kind === "single-event") {
      setStagingLabel(`Preparing ${picked.name} for editing…`);
      const matchedEvent = matchEventConflicts(pkg.events[0], conflicts);
      try {
        const handoff = await stageOsaEventToDraft(matchedEvent, {
          fileName: picked.name,
          tags,
        });
        pkg.revoke();
        if (pickTokenRef.current !== token) return;
        setSubmitHandoff(handoff);
        router.push(submitHref("single"));
      } catch (err: unknown) {
        pkg.revoke();
        if (pickTokenRef.current !== token) return;
        setFile(null);
        setStagingLabel(null);
        setError(readError(err));
      }
      return;
    }

    parsedRef.current = pkg;
    setParsed(pkg);
    setStagingLabel(null);
  };

  const handleOpenSourcesInSubmit = async () => {
    if (!parsed || parsed.kind !== "sources-only" || stagingLabel || loading) return;
    setStagingLabel(`Preparing ${parsed.fileName} for editing…`);
    setError(null);
    try {
      const handoff = await stageOsaSourcesToDraft(parsed.sources, {
        fileName: parsed.fileName,
        tags,
      });
      setSubmitHandoff(handoff);
      router.push(submitHref("single"));
    } catch (err: unknown) {
      setError(readError(err));
      setStagingLabel(null);
    }
  };

  const handleImport = async () => {
    if (!file || loading) return;
    setLoading(true);
    setError(null);
    setIssues([]);
    setResult(null);
    try {
      const imported = await importOsaFile(file, conflictId ? { conflictId } : undefined);
      refreshDetections();

      if (parsed?.kind === "sources-only") {
        const sourceIds = imported.created_source_ids ?? [];
        if (sourceIds.length === 1) {
          router.push(sourceHref(sourceIds[0]));
          return;
        }
        if (sourceIds.length > 1) {
          router.push(profileHref(username));
          return;
        }
      } else {
        if (imported.created_case_ids?.[0]) {
          router.push(caseHref(imported.created_case_ids[0]));
          return;
        }
        if (imported.draft_event_ids && imported.draft_event_ids.length > 0) {
          router.push(draftsHref(username));
          return;
        }
        if (imported.created_event_ids?.[0]) {
          router.push(eventHref(imported.created_event_ids[0]));
          return;
        }
      }

      setResult(imported);
    } catch (err: unknown) {
      setError(readError(err));
      if (err instanceof OsaImportError) {
        setIssues(err.issues);
      }
    } finally {
      setLoading(false);
    }
  };

  const eventSummary = result?.events
    ? summarizeCounts([
        [result.events.created ?? 0, "created"],
        [result.events.updated ?? 0, "updated"],
        [result.events.skipped ?? 0, "skipped"],
      ])
    : "";
  const caseSummary = result?.cases
    ? summarizeCounts([
        [result.cases.created ?? 0, "created"],
        [result.cases.updated ?? 0, "updated"],
        [result.cases.skipped ?? 0, "skipped"],
      ])
    : "";
  const sourceSummary = result?.sources
    ? summarizeCounts([
        [result.sources.created ?? 0, "created"],
        [result.sources.reused ?? 0, "reused"],
      ])
    : "";
  const warnings = result?.warnings ?? [];

  const feedbackBlocks = (
    <>
      {error && <ErrorNotice error={error} />}

      {issues.length > 0 && (
        <Card dense className="space-y-2 border-red-500/30">
          <p className="text-xs font-medium text-red-400">Validation errors</p>
          <ul className="space-y-1 text-xs text-neutral-300">
            {issues.map((issue, index) => (
              <li key={`${issue.path}-${issue.code}-${index}`} className="break-words">
                <code className="text-neutral-200">{issue.path}</code>: {issue.message}
              </li>
            ))}
          </ul>
        </Card>
      )}

      {result && (
        <div role="status" className="space-y-3">
          <div className={cn(FORM_SUCCESS_BANNER, "space-y-2")}>
            <p className="font-medium text-orange-100">Import complete</p>
            <ul className="space-y-0.5 text-xs text-orange-200">
              {eventSummary && <li>Events: {eventSummary}</li>}
              {caseSummary && <li>Cases: {caseSummary}</li>}
              {sourceSummary && <li>Sources: {sourceSummary}</li>}
            </ul>
            <div className="flex flex-wrap gap-x-4 gap-y-1 pt-1 text-xs">
              <Link href={draftsHref(username)} className={TEXT_LINK}>
                Review drafts
              </Link>
              <Link href={profileSearchHref(username)} className={TEXT_LINK}>
                Your events
              </Link>
              <Link href={profileHref(username)} className={TEXT_LINK}>
                Your profile and cases
              </Link>
            </div>
          </div>

          {warnings.length > 0 && (
            <Callout className="space-y-1 rounded-md p-3 text-xs">
              <p className="font-medium">Warnings</p>
              <ul className="list-disc space-y-1 pl-4">
                {warnings.map((warning, index) => (
                  <li key={index}>{warning}</li>
                ))}
              </ul>
            </Callout>
          )}
        </div>
      )}
    </>
  );

  // Parsing or staging a single-event or sources-only handoff.
  if (stagingLabel) {
    const body = (
      <Card as="section" className="space-y-3">
        <h2 id="osa" className="inline-flex items-center gap-1.5 text-sm font-medium text-neutral-200">
          <Upload size={16} aria-hidden />
          Import an OSA file
        </h2>
        <div role="status" className="flex items-center gap-2 text-sm text-neutral-300">
          <PageLoading variant="line" className="text-neutral-300" />
          <span>{stagingLabel}</span>
        </div>
        {feedbackBlocks}
      </Card>
    );
    return shell ? shell({ actions: null, body }) : body;
  }

  // Case or multi-event 65:35 preview.
  if (parsed && parsed.kind === "case-or-multi") {
    const actions = (
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Button action="revert" variant="ghost" disabled={loading} onClick={resetFile}>
          Choose another file
        </Button>
        <Button
          action="import"
          variant="primary"
          disabled={loading || unlocatedCount > 0}
          onClick={() => void handleImport()}
          className="whitespace-nowrap"
        >
          {loading ? "Importing…" : "Import"}
        </Button>
      </div>
    );

    const main = (
      <>
        {feedbackBlocks}

        {unlocatedCount > 0 && (
          <ErrorNotice
            error={plainError(
              `${countLabel(unlocatedCount, "event")} in this file ${unlocatedCount === 1 ? "has" : "have"} no location. Every event needs one before the file can be imported.`,
            )}
          />
        )}

        {parsed.cases.map((caseRecord) => (
          <div key={caseRecord.osaId} className="space-y-4">
            <header className="space-y-2">
              <h2 className="text-xl font-semibold text-neutral-100 [overflow-wrap:anywhere]">
                {caseRecord.title}
              </h2>
              <div className="flex flex-wrap items-center gap-2">
                <Pill tone="neutral" icon={<ACTION_ICONS.collect size={11} />}>
                  Case
                </Pill>
                <p className={cn(META_LINE, "flex-wrap gap-x-1.5")}>
                  <span>{countLabel(caseRecord.eventIds.length, "event")}</span>
                  {caseRecord.sourceIds.length > 0 && (
                    <>
                      <span aria-hidden>·</span>
                      <span>{countLabel(caseRecord.sourceIds.length, "source")}</span>
                    </>
                  )}
                  {caseRecord.dateSpan && (
                    <>
                      <span aria-hidden>·</span>
                      <span>{caseRecord.dateSpan}</span>
                    </>
                  )}
                </p>
              </div>
            </header>
            {caseRecord.description && (
              <section>
                <SectionEyebrow title="Description" />
                <Card dense>
                  <div className="text-sm text-neutral-300">
                    {renderProof(osaMarkdownToEditorHtml(caseRecord.description))}
                  </div>
                </Card>
              </section>
            )}
          </div>
        ))}

        {eventRows.length > 0 && (
          <section className="space-y-3">
            <SectionEyebrow title={`Events (${eventRows.length})`} margin="none" />
            <div className="space-y-2">
              {eventRows.map(({ event, readiness }) => {
                const sourceMedia =
                  event.sources.find((ref) => ref.source.media?.previewUrl)?.source.media ?? null;
                const proofMedia = event.proofMedia.find((m) => m.previewUrl) ?? null;
                const metaParts: string[] = [];
                if (event.occurredDate) metaParts.push(formatDate(event.occurredDate));
                if (event.coords) metaParts.push(formatCoordinates(event.coords.lat, event.coords.lng));
                if (readiness.conflictNames.length > 0) {
                  metaParts.push(readiness.conflictNames.join(", "));
                }

                return (
                  <div
                    key={event.osaId}
                    className="flex flex-col gap-3 rounded-md border border-neutral-800 bg-neutral-900 p-3 sm:flex-row sm:items-start"
                  >
                    <div className="flex shrink-0 items-center gap-2">
                      <MediaThumb media={sourceMedia} />
                      {proofMedia?.previewUrl && <ProofThumb src={proofMedia.previewUrl} />}
                    </div>
                    <div className="min-w-0 flex-1 space-y-1.5">
                      <h3 className="text-sm font-medium text-neutral-100 [overflow-wrap:anywhere]">
                        {event.title}
                      </h3>
                      {metaParts.length > 0 && (
                        <p className={cn(META_LINE, "flex-wrap gap-x-1.5")}>
                          {metaParts.map((part, i) => (
                            <span key={`${part}-${i}`} className="inline-flex items-center gap-1.5">
                              {i > 0 && <span aria-hidden>·</span>}
                              {part}
                            </span>
                          ))}
                        </p>
                      )}
                      <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                        {readiness.status === "geolocated" ? (
                          <StatusBadge status="geolocated" />
                        ) : (
                          <>
                            <StatusBadge status="detected" />
                            {readiness.missing.map((reason) => (
                              <Pill key={reason} tone="warning">
                                {reason}
                              </Pill>
                            ))}
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        )}

        {parsed.unattachedSources.length > 0 && (
          <section className="space-y-3">
            <SectionEyebrow
              title={`Sources (${parsed.unattachedSources.length})`}
              margin="none"
            />
            <div className="space-y-2">
              {parsed.unattachedSources.map((src) => (
                <PreviewSourceItem key={src.osaId} source={src} />
              ))}
            </div>
          </section>
        )}
      </>
    );

    const side = (
      <>
        {(anyMissingConflict || conflictId !== null) && conflictOptions.length > 0 && (
          <Card dense className="space-y-2">
            <label htmlFor={conflictFieldId} className={FORM_LABEL}>
              Default conflict
            </label>
            <OptionSearch
              id={conflictFieldId}
              aria-label="Default conflict"
              placeholder="Search conflicts"
              options={conflictOptions}
              selected={conflictId ? [conflictId] : []}
              onChange={(next) => setConflictId(next[0] ?? null)}
              suggestions={suggestedOptions}
              single
              clearable
            />
          </Card>
        )}

        <section>
          <SectionEyebrow title="Import summary" />
          <DetailCard label="Import summary">
            <DetailRow label="File" align="center">
              <span
                title={parsed.fileName}
                className="inline-flex min-w-0 items-center gap-1.5 text-sm text-neutral-200"
              >
                {parsed.isZip ? (
                  <FileArchive size={12} className="shrink-0 text-neutral-400" aria-hidden />
                ) : (
                  <FileJson size={12} className="shrink-0 text-neutral-400" aria-hidden />
                )}
                <span className="truncate">{parsed.fileName}</span>
              </span>
            </DetailRow>
            <DetailRow label="Geolocated" align="center">
              <Pill tone="neutral" icon={<MapPin size={11} />}>
                {countLabel(geolocatedCount, "event")}
              </Pill>
            </DetailRow>
            <DetailRow label="Draft" align="center">
              <Pill tone={draftCount > 0 ? "accent" : "neutral"} icon={<FilePen size={11} />}>
                {countLabel(draftCount, "event")}
              </Pill>
            </DetailRow>
            {parsed.cases.length === 0 && parsed.unattachedSources.length > 0 && (
              <DetailRow label="Sources" value={String(parsed.unattachedSources.length)} />
            )}
          </DetailCard>
        </section>
      </>
    );

    const body = (
      <div className="space-y-4">
        {!shell && <div className="flex flex-wrap items-center justify-end gap-2">{actions}</div>}
        <PageColumns stickySide main={main} side={side} />
      </div>
    );

    return shell ? shell({ actions, body, column: "wide" }) : body;
  }

  // Sources-only preview.
  if (parsed && parsed.kind === "sources-only") {
    const actions = (
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Button action="revert" variant="ghost" disabled={loading} onClick={resetFile}>
          Choose another file
        </Button>
        <Button
          action="continue"
          variant="secondary"
          disabled={loading}
          onClick={() => void handleOpenSourcesInSubmit()}
          className="whitespace-nowrap"
        >
          Submit an event
        </Button>
        <Button
          action="import"
          variant="primary"
          disabled={loading}
          onClick={() => void handleImport()}
          className="whitespace-nowrap"
        >
          {loading ? "Importing…" : "Import as sources"}
        </Button>
      </div>
    );

    const body = (
      <div className="space-y-4">
        {!shell && <div className="flex flex-wrap items-center justify-end gap-2">{actions}</div>}
        {feedbackBlocks}
        <Card as="section" className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <SectionEyebrow title={`Sources (${parsed.sources.length})`} margin="none" />
            <Pill
              tone="neutral"
              icon={parsed.isZip ? <FileArchive size={11} /> : <FileJson size={11} />}
            >
              {parsed.fileName}
            </Pill>
          </div>
          <div className="space-y-2">
            {parsed.sources.map((src) => (
              <PreviewSourceItem key={src.osaId} source={src} />
            ))}
          </div>
        </Card>
      </div>
    );

    return shell ? shell({ actions, body }) : body;
  }

  // Initial dropzone state: clean file dropzone only (no isolated conflict selector).
  const dropzoneCard = (
    <Card as="section" className="space-y-4">
      <h2 id="osa" className="inline-flex items-center gap-1.5 text-sm font-medium text-neutral-200">
        <Upload size={16} aria-hidden />
        Import an OSA file
      </h2>
      <FileManager
        item={null}
        onAddFile={(picked) => void handlePickFile(picked)}
        accept=".osa.json,.json,.osa.zip,.zip,application/json,application/zip"
        addLabel="Choose an OSA file (.osa.json or .osa.zip)"
        addHint="or drag it onto this box"
        layout="stack"
      />
      {refused && (
        <FieldError alert>
          Pick an OSA JSON (.osa.json) or package (.osa.zip) file.
        </FieldError>
      )}
      {feedbackBlocks}
    </Card>
  );

  return shell ? shell({ actions: null, body: dropzoneCard }) : dropzoneCard;
}
