"use client";

import { useId, useMemo, useState } from "react";
import Link from "next/link";
import { FileArchive, FileJson, Upload } from "lucide-react";

import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { Callout } from "@/components/ui/Callout";
import { Card } from "@/components/ui/Card";
import { ErrorNotice, FieldError } from "@/components/ui/ErrorNotice";
import { FileManager } from "@/components/ui/FileManager";
import { OptionSearch } from "@/components/ui/OptionSearch";
import { Pill } from "@/components/ui/Pill";
import { FORM_LABEL, FORM_SUCCESS_BANNER } from "@/components/ui/form-styles";
import { TEXT_LINK } from "@/components/ui/styles";
import type { ImportShell } from "@/components/event-form/ImportPostPanel";
import { useOptionalAuth } from "@/contexts/AuthContext";
import { useDetectionsCount } from "@/contexts/DetectionsContext";
import { useApiResource } from "@/hooks/useApiResource";
import { cn } from "@/lib/cn";
import { conflictLabel, sortConflicts } from "@/lib/conflicts";
import { readError, type ReadableError } from "@/lib/errors";
import { formatNumber } from "@/lib/format";
import {
  OsaImportError,
  importOsaFile,
  isOsaImportFile,
  type OsaImportResult,
  type OsaValidationIssue,
} from "@/lib/osa";
import { detectionsQueueHref, profileHref } from "@/lib/routes";
import { profileSearchHref } from "@/lib/search";
import type { Conflict } from "@/types";

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function summarizeCounts(parts: Array<[number, string]>): string {
  return parts
    .filter(([count]) => count > 0)
    .map(([count, label]) => `${formatNumber(count)} ${label}`)
    .join(", ");
}

export function OsaImportCard({ shell }: { shell?: ImportShell } = {}) {
  const auth = useOptionalAuth();
  const user = auth?.user ?? null;
  const { refresh: refreshDetections } = useDetectionsCount();
  const formId = useId();
  const conflictFieldId = useId();

  const [file, setFile] = useState<File | null>(null);
  const [refused, setRefused] = useState(false);
  const [conflictId, setConflictId] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ReadableError | null>(null);
  const [issues, setIssues] = useState<OsaValidationIssue[]>([]);
  const [result, setResult] = useState<OsaImportResult | null>(null);

  const { data: conflictsData } = useApiResource<Conflict[]>(user ? "/conflicts" : null);
  const { data: suggestedData } = useApiResource<Conflict[]>(user ? "/conflicts/suggested" : null);

  const conflictOptions = useMemo(
    () =>
      sortConflicts(conflictsData ?? []).map((conflict) => ({
        value: conflict.id,
        label: conflictLabel(conflict),
      })),
    [conflictsData],
  );
  const suggestedOptions = useMemo(
    () =>
      (suggestedData ?? []).slice(0, 3).map((conflict) => ({
        value: conflict.id,
        label: conflictLabel(conflict),
      })),
    [suggestedData],
  );
  const selectedConflictLabel = useMemo(
    () => conflictOptions.find((option) => option.value === conflictId)?.label ?? null,
    [conflictOptions, conflictId],
  );

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!file || loading) return;
    setLoading(true);
    setError(null);
    setIssues([]);
    setResult(null);
    try {
      const imported = await importOsaFile(file, conflictId ? { conflictId } : undefined);
      setResult(imported);
      refreshDetections();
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
  const isZip = file ? file.name.toLowerCase().endsWith(".zip") : false;

  const submitButton = (
    <Button
      action="import"
      type="submit"
      form={shell ? formId : undefined}
      variant="primary"
      disabled={!file || loading}
      className="whitespace-nowrap"
    >
      {loading ? "Importing…" : "Import OSA file"}
    </Button>
  );

  const card = (
    <Card as="section">
      <h2 id="osa" className="inline-flex items-center gap-1.5 text-sm font-medium text-neutral-200">
        <Upload size={16} aria-hidden />
        Import an OSA file
      </h2>
      <p className="text-sm leading-relaxed text-neutral-300">
        Upload an OSA 0.5.0 document (.osa.json) or package (.osa.zip) to import events, sources,
        and cases into your account.
      </p>

      {!user ? (
        <div>
          <Link href="/login" className={buttonClasses("secondary")}>
            <ActionIcon action="signIn" />
            Sign in to import
          </Link>
        </div>
      ) : (
        <form id={formId} onSubmit={(e) => void handleSubmit(e)} className="space-y-4" noValidate>
          <FileManager
            items={
              file
                ? [
                    {
                      key: file.name,
                      content: (
                        <Card className="w-60 max-w-full space-y-0 overflow-hidden p-0">
                          <div className="flex aspect-video items-center justify-center bg-neutral-950">
                            {isZip ? (
                              <FileArchive size={44} strokeWidth={1.3} className="text-orange-400" />
                            ) : (
                              <FileJson size={44} strokeWidth={1.3} className="text-orange-400" />
                            )}
                          </div>
                          <div className="border-t border-neutral-800 px-3 py-2">
                            <p className="truncate text-sm text-neutral-100">{file.name}</p>
                            <p className="text-xs text-neutral-500">{formatFileSize(file.size)}</p>
                          </div>
                        </Card>
                      ),
                      onRemove: () => {
                        setFile(null);
                        setError(null);
                        setIssues([]);
                        setResult(null);
                      },
                      removeLabel: "Remove file",
                    },
                  ]
                : []
            }
            onAddFiles={(files) => {
              const picked = files[0] ?? null;
              const valid = picked !== null && isOsaImportFile(picked);
              setRefused(picked !== null && !valid);
              setFile(valid ? picked : null);
              setError(null);
              setIssues([]);
              setResult(null);
            }}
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

          {conflictOptions.length > 0 && (
            <div className="space-y-1.5">
              <label htmlFor={conflictFieldId} className={FORM_LABEL}>
                Conflict (optional)
              </label>
              <OptionSearch
                id={conflictFieldId}
                aria-label="Conflict (optional)"
                placeholder="Search conflicts"
                options={conflictOptions}
                selected={conflictId ? [conflictId] : []}
                onChange={(next) => setConflictId(next[0] ?? null)}
                suggestions={suggestedOptions}
                single
                picks={false}
              />
              {selectedConflictLabel && (
                <div className="flex flex-wrap gap-1.5 pt-1">
                  <Pill
                    tone="accent"
                    title={`Remove ${selectedConflictLabel}`}
                    onRemove={() => setConflictId(null)}
                  >
                    {selectedConflictLabel}
                  </Pill>
                </div>
              )}
            </div>
          )}

          {!shell && (
            <div className="flex flex-wrap items-center gap-3">{submitButton}</div>
          )}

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
                  <li>Events: {eventSummary || "none"}</li>
                  {caseSummary && <li>Cases: {caseSummary}</li>}
                  {sourceSummary && <li>Sources: {sourceSummary}</li>}
                </ul>
                <div className="flex flex-wrap gap-x-4 gap-y-1 pt-1 text-xs">
                  <Link href={detectionsQueueHref(user.username)} className={TEXT_LINK}>
                    Review detections
                  </Link>
                  <Link href={profileSearchHref(user.username)} className={TEXT_LINK}>
                    Your events
                  </Link>
                  <Link href={profileHref(user.username)} className={TEXT_LINK}>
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
        </form>
      )}
    </Card>
  );

  return shell ? shell({ actions: user ? submitButton : null, body: card }) : card;
}
