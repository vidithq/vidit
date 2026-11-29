"use client";

import { useEffect, useId, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { TriangleAlert } from "lucide-react";

import { TitleField } from "@/components/records/TitleField";
import { SourceEditor } from "@/components/sources/SourceEditor";
import { sourcesBlockWrite, sourceDraftUpdaters } from "@/components/sources/SourcesField";
import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { ErrorNotice, FieldError } from "@/components/ui/ErrorNotice";
import { PageShell } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { TEXT_LINK, WARNING_CALLOUT } from "@/components/ui/styles";
import { useApiResource } from "@/hooks/useApiResource";
import { useDebouncedEffect } from "@/hooks/useDebouncedEffect";
import { useMutation } from "@/hooks/useMutation";
import { apiFetch } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatDate, safeHostname } from "@/lib/format";
import { sourceHref, submitHref } from "@/lib/routes";
import {
  capturePositionInvalid,
  createStandaloneSource,
  draftUrls,
  holdsFile,
  newSourceDraft,
  probeStandaloneSource,
  SOURCE_TITLE_MAX_LEN,
  sourceCitationLabel,
  sourceDisplayTitle,
  sourceDraftFromStandalone,
  sourceWriteError,
  standaloneCreatePayload,
  standaloneUpdatePayload,
  updateStandaloneSource,
  type SourceDraft,
  type SourceMatchingCopy,
  type StandaloneSourceDetail,
} from "@/lib/sources";
import type { Tag } from "@/types";

const PROBE_DEBOUNCE_MS = 450;

function isProbeableUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && Boolean(parsed.hostname);
  } catch {
    return false;
  }
}

export function StandaloneSourceForm({
  mode,
  initial,
}: {
  mode: "create" | "edit";
  initial?: StandaloneSourceDetail;
}) {
  const router = useRouter();
  const formId = useId();

  const [drafts, setDrafts] = useState<SourceDraft[]>(() => [
    initial ? sourceDraftFromStandalone(initial) : { ...newSourceDraft(), role: null },
  ]);
  const [tags, setTags] = useState<Tag[]>([]);
  const { data: suggestedTagsData } = useApiResource<Tag[]>("/tags/suggested");
  const suggestedTags = useMemo(() => suggestedTagsData ?? [], [suggestedTagsData]);

  useEffect(() => {
    let live = true;
    apiFetch<Tag[]>("/tags")
      .then((rows) => {
        if (live) setTags(rows);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  const draft = drafts[0];
  const { update, pickFile, importLink } = useMemo(() => sourceDraftUpdaters(setDrafts, 1), []);

  const [linkInvalid, setLinkInvalid] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);

  const probeUrls = useMemo(() => draftUrls(draft).filter(isProbeableUrl), [draft]);
  const stagedUploadId = draft.file?.state === "staged" ? draft.file.upload.id : null;
  const excludeSourceId = initial?.id ?? null;

  const probeKey = useMemo(() => {
    if (probeUrls.length === 0 && !stagedUploadId) return null;
    return JSON.stringify({
      urls: probeUrls,
      upload_id: stagedUploadId,
      exclude_source_id: excludeSourceId,
    });
  }, [probeUrls, stagedUploadId, excludeSourceId]);

  const [probeResult, setProbeResult] = useState<{
    key: string | null;
    matches: SourceMatchingCopy[];
  }>({ key: null, matches: [] });

  useDebouncedEffect(
    () => {
      if (!probeKey) return;
      const controller = new AbortController();
      probeStandaloneSource(
        {
          urls: probeUrls,
          upload_id: stagedUploadId,
          exclude_source_id: excludeSourceId,
        },
        controller.signal,
      )
        .then((res) => {
          if (controller.signal.aborted) return;
          setProbeResult({ key: probeKey, matches: res.matches ?? [] });
        })
        .catch(() => {});
      return () => controller.abort();
    },
    [probeKey],
    PROBE_DEBOUNCE_MS,
  );

  const duplicateMatches = probeResult.key === probeKey ? probeResult.matches : [];

  const save = useMutation(
    () => {
      if (mode === "edit" && initial) {
        return updateStandaloneSource(initial.id, standaloneUpdatePayload(draft, initial));
      }
      return createStandaloneSource(standaloneCreatePayload(draft));
    },
    {
      fallback: mode === "edit" ? "Failed to save the source." : "Failed to publish the source.",
      onError: sourceWriteError,
      onSuccess: (saved) => router.push(sourceHref(saved.id)),
    },
  );

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (save.loading) return;
    setValidationError(null);

    const blocked = sourcesBlockWrite([draft]);
    if (blocked) {
      setValidationError(blocked);
      return;
    }

    if (draftUrls(draft).length === 0 && !holdsFile(draft)) {
      setLinkInvalid(true);
      setValidationError("Add at least one link or file.");
      return;
    }

    if (capturePositionInvalid(draft)) {
      setValidationError("Enter valid capture coordinates, or clear both fields.");
      return;
    }

    setLinkInvalid(false);
    void save.run();
  };

  const stickyActions =
    mode === "edit" && initial ? (
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Link href={sourceHref(initial.id)} className={buttonClasses("ghost")}>
          <ActionIcon action="cancel" />
          Cancel
        </Link>
        <Button
          action="save"
          type="submit"
          form={formId}
          variant="primary"
          disabled={save.loading}
        >
          {save.loading ? "Saving…" : "Save"}
        </Button>
      </div>
    ) : (
      <Button
        action="send"
        type="submit"
        form={formId}
        variant="primary"
        disabled={save.loading}
        className="whitespace-nowrap"
      >
        {save.loading ? "Publishing…" : "Publish source"}
      </Button>
    );

  const pageTitle = mode === "edit" ? "Edit source" : "New source";

  return (
    <>
      <title>{`${pageTitle} on Vidit`}</title>
      <PageShell
        column="reading"
        back
        backFallback={initial ? sourceHref(initial.id) : submitHref()}
        title={pageTitle}
        titleField={
          <TitleField
            value={draft.title}
            onChange={(title) => {
              if (validationError) setValidationError(null);
              update(draft.key)({ title });
            }}
            form={formId}
            label="Source title"
            placeholder="Source title (optional), e.g. Drone footage of the strike"
            concept={null}
            required={false}
            maxLength={SOURCE_TITLE_MAX_LEN}
          />
        }
        stickyActions={stickyActions}
      >
        <form id={formId} onSubmit={handleSubmit} noValidate className="space-y-4">
          {save.error && <ErrorNotice error={save.error} />}
          {validationError && <FieldError alert>{validationError}</FieldError>}

          <SourceEditor
            draft={draft}
            index={0}
            wide
            variant="standalone"
            name="Source"
            hideTitleField
            update={(patch) => {
              if (linkInvalid) setLinkInvalid(false);
              if (validationError) setValidationError(null);
              update(draft.key)(patch);
            }}
            onPickFile={(file) => {
              if (linkInvalid) setLinkInvalid(false);
              if (validationError) setValidationError(null);
              void pickFile(draft.key)(file);
            }}
            onImportLink={(post) => {
              if (linkInvalid) setLinkInvalid(false);
              if (validationError) setValidationError(null);
              void importLink(draft.key)(post);
            }}
            tags={tags}
            setTags={setTags}
            suggestedTags={suggestedTags}
            invalid={{ link: linkInvalid }}
          />

          {duplicateMatches.length > 0 && (
            <section
              role="status"
              aria-live="polite"
              className={cn("space-y-2.5 rounded-md p-4 text-sm", WARNING_CALLOUT)}
            >
              <header className="flex items-start gap-2">
                <TriangleAlert size={16} className="mt-0.5 shrink-0" />
                <div className="space-y-0.5">
                  <h2 className="text-sm font-medium">
                    {duplicateMatches.length === 1
                      ? "1 matching source already exists"
                      : `${duplicateMatches.length} matching sources already exist`}
                  </h2>
                  <p className="text-xs opacity-85">
                    Check before publishing. Saving is not blocked.
                  </p>
                </div>
              </header>
              <ul className="space-y-2">
                {duplicateMatches.map((match) => {
                  const host =
                    match.host ??
                    (match.links[0]?.url ? safeHostname(match.links[0].url) : null);
                  const label = sourceDisplayTitle(match);
                  return (
                    <li
                      key={match.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-amber-500/20 bg-neutral-950/50 px-3 py-2 text-xs"
                    >
                      <div className="min-w-0 space-y-0.5">
                        <Link
                          href={sourceHref(match.id)}
                          target="_blank"
                          rel="noopener noreferrer"
                          className={cn(TEXT_LINK, "font-medium")}
                        >
                          {label}
                        </Link>
                        <p className="text-[11px] text-neutral-400">
                          {match.owner.username}
                          {host && host !== label ? ` · ${host}` : ""}
                          {match.created_at ? ` · ${formatDate(match.created_at)}` : ""}
                          {match.match_reason ? ` · ${match.match_reason}` : ""}
                        </p>
                      </div>
                      <Pill tone="neutral">
                        {sourceCitationLabel(match.event_citation_count, match.case_citation_count)}
                      </Pill>
                    </li>
                  );
                })}
              </ul>
            </section>
          )}
        </form>
      </PageShell>
    </>
  );
}
