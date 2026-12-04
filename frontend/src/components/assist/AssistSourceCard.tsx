"use client";

import { useEffect, useId, useRef, useState } from "react";
import { FileArchive, FileJson, Film } from "lucide-react";

import { sourceItem } from "@/components/items";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { FieldError } from "@/components/ui/ErrorNotice";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { FileManager } from "@/components/ui/FileManager";
import { Input } from "@/components/ui/Input";
import { Item } from "@/components/ui/Item";
import { Pill } from "@/components/ui/Pill";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SegmentedControl, type SegmentedControlOption } from "@/components/ui/SegmentedControl";
import { useMutation } from "@/hooks/useMutation";
import { apiFetch } from "@/lib/api";
import {
  ASSIST_SOURCE_KIND_LABELS,
  parseViditSourceId,
  type AssistSourceKind,
} from "@/lib/assist";
import { formatFileSize, safeHostname } from "@/lib/format";
import { isOsaImportFile, osaFileSizeRefusal } from "@/lib/osa";
import {
  importSourceFile,
  isImportableLink,
  type StandaloneSourceDetail,
  type Upload,
} from "@/lib/sources";

const SOURCE_OPTIONS: SegmentedControlOption<AssistSourceKind>[] = [
  { value: "link", label: ASSIST_SOURCE_KIND_LABELS.link },
  { value: "osa", label: ASSIST_SOURCE_KIND_LABELS.osa },
  { value: "source", label: ASSIST_SOURCE_KIND_LABELS.source },
];

export interface AssistLinkState {
  url: string;
  upload: Upload | null;
  mediaIndex: number;
  mediaCount: number;
}

export interface AssistSourceValue {
  kind: AssistSourceKind;
  link: AssistLinkState;
  osaFile: File | null;
  sourceInput: string;
  matchedSource: StandaloneSourceDetail | null;
}

/**
 * Source input card for `/assist`, switching between a staged social link upload, an uploaded OSA
 * file (`.osa.zip` / `.osa.json`), or an existing public Vidit source.
 */
export function AssistSourceCard({
  value,
  onChange,
  autoLookupSourceId,
}: {
  value: AssistSourceValue;
  onChange: (next: AssistSourceValue) => void;
  /** Optional source UUID prefilled from query params to resolve automatically once on mount. */
  autoLookupSourceId?: string | null;
}) {
  const linkInputId = useId();
  const sourceInputId = useId();
  const [osaError, setOsaError] = useState<string | null>(null);
  const autoLookedUpRef = useRef<string | null>(null);
  const valueRef = useRef(value);
  useEffect(() => {
    valueRef.current = value;
  }, [value]);
  const onChangeRef = useRef(onChange);
  useEffect(() => {
    onChangeRef.current = onChange;
  }, [onChange]);

  const stageLinkMutation = useMutation(
    async (url: string, index: number) => importSourceFile(url, index),
    {
      fallback: "Could not import media from that link.",
      onSuccess: (result, url, index) => {
        const { post_media, ...upload } = result;
        onChange({
          ...value,
          link: {
            url,
            upload,
            mediaIndex: index,
            mediaCount: post_media.length,
          },
        });
      },
    },
  );

  const lookupSourceMutation = useMutation(
    async (sourceId: string) =>
      apiFetch<StandaloneSourceDetail>(`/sources/${encodeURIComponent(sourceId)}`),
    {
      fallback: "Could not load that Vidit source.",
      onSuccess: (detail) => {
        if (detail.media === null && detail.links.length === 0) {
          lookupSourceMutation.setError(
            "This source has no media or link and cannot be used for an assist run.",
          );
          onChange({ ...value, matchedSource: null });
          return;
        }
        onChange({ ...value, matchedSource: detail });
      },
    },
  );

  useEffect(() => {
    if (!autoLookupSourceId || autoLookedUpRef.current === autoLookupSourceId) return;
    autoLookedUpRef.current = autoLookupSourceId;
    const controller = new AbortController();
    apiFetch<StandaloneSourceDetail>(`/sources/${encodeURIComponent(autoLookupSourceId)}`, {
      signal: controller.signal,
    })
      .then((detail) => {
        if (controller.signal.aborted) return;
        if (detail.media !== null || detail.links.length > 0) {
          onChangeRef.current({ ...valueRef.current, matchedSource: detail });
        }
      })
      .catch(() => {
        // Ignore prefill lookup failure; the analyst can still click Look up.
      });
    return () => controller.abort();
  }, [autoLookupSourceId]);

  const handleStageLink = (index = 0) => {
    const trimmed = value.link.url.trim();
    if (!trimmed) {
      stageLinkMutation.setError("Paste a link to stage its media.");
      return;
    }
    if (!isImportableLink(trimmed)) {
      stageLinkMutation.setError("Paste a direct X, Telegram, or TikTok post URL.");
      return;
    }
    void stageLinkMutation.run(trimmed, index);
  };

  const handlePickOsaFile = (picked: File) => {
    if (!isOsaImportFile(picked)) {
      setOsaError("Pick an OSA JSON (.osa.json) or package (.osa.zip) file.");
      onChange({ ...value, osaFile: null });
      return;
    }
    const tooLarge = osaFileSizeRefusal(picked);
    if (tooLarge) {
      setOsaError(tooLarge);
      onChange({ ...value, osaFile: null });
      return;
    }
    setOsaError(null);
    onChange({ ...value, osaFile: picked });
  };

  const handleLookupSource = () => {
    const id = parseViditSourceId(value.sourceInput);
    if (!id) {
      lookupSourceMutation.setError("Paste a Vidit source URL or UUID.");
      onChange({ ...value, matchedSource: null });
      return;
    }
    void lookupSourceMutation.run(id);
  };

  const stagedUpload = value.link.upload;
  const osaFile = value.osaFile;

  return (
    <Card as="section" aria-label="Source">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <SectionEyebrow title="Source" margin="none" />
        <SegmentedControl<AssistSourceKind>
          aria-label="Source type"
          options={SOURCE_OPTIONS}
          value={value.kind}
          onChange={(kind) => {
            stageLinkMutation.reset();
            lookupSourceMutation.reset();
            setOsaError(null);
            onChange({ ...value, kind });
          }}
        />
      </div>

      {value.kind === "link" && (
        <div className="space-y-3">
          <div className="space-y-1.5">
            <FieldLabel label="Post link" htmlFor={linkInputId} />
            <div className="flex flex-col gap-2 sm:flex-row">
              <Input
                id={linkInputId}
                type="url"
                value={value.link.url}
                onChange={(e) => {
                  stageLinkMutation.reset();
                  onChange({
                    ...value,
                    link: {
                      url: e.target.value,
                      upload: null,
                      mediaIndex: 0,
                      mediaCount: 0,
                    },
                  });
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    handleStageLink(0);
                  }
                }}
                placeholder="https://x.com/user/status/..., https://t.me/..., or https://tiktok.com/..."
                invalid={!!stageLinkMutation.error}
              />
              <Button
                action="import"
                variant="secondary"
                disabled={stageLinkMutation.loading || !value.link.url.trim()}
                onClick={() => handleStageLink(0)}
                className="shrink-0 whitespace-nowrap"
              >
                {stageLinkMutation.loading ? "Fetching…" : "Fetch media"}
              </Button>
            </div>
            <FieldError alert>{stageLinkMutation.error}</FieldError>
          </div>

          {stagedUpload && (
            <div className="flex items-center gap-3 rounded-md border border-neutral-800 bg-neutral-950 p-3">
              <div className="relative flex aspect-video w-20 shrink-0 items-center justify-center overflow-hidden rounded border border-neutral-800 bg-neutral-900 text-neutral-500">
                {stagedUpload.kind === "image" ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    src={stagedUpload.storage_url}
                    alt=""
                    className="h-full w-full object-cover"
                  />
                ) : (
                  <Film size={18} aria-hidden />
                )}
              </div>
              <div className="min-w-0 flex-1 space-y-1">
                <p className="truncate text-sm text-neutral-100">
                  {stagedUpload.original_filename || safeHostname(value.link.url)}
                </p>
                <p className="text-xs text-neutral-500">
                  {stagedUpload.kind === "video" ? "Video" : "Image"}
                  {value.link.mediaCount > 1
                    ? ` · Item ${value.link.mediaIndex + 1} of ${value.link.mediaCount}`
                    : ""}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                {value.link.mediaCount > 1 && (
                  <Button
                    action="next"
                    variant="ghost"
                    disabled={stageLinkMutation.loading}
                    onClick={() =>
                      handleStageLink((value.link.mediaIndex + 1) % value.link.mediaCount)
                    }
                  >
                    Next
                  </Button>
                )}
                <Pill tone="accent">Ready</Pill>
                <RemoveButton
                  label="Remove staged media"
                  onClick={() =>
                    onChange({
                      ...value,
                      link: { ...value.link, upload: null, mediaIndex: 0, mediaCount: 0 },
                    })
                  }
                />
              </div>
            </div>
          )}
        </div>
      )}

      {value.kind === "osa" && (
        <div className="space-y-2">
          <FileManager
            layout="stack"
            accept=".osa.json,.json,.osa.zip,.zip,application/json,application/zip"
            addLabel="Choose an OSA file (.osa.json or .osa.zip)"
            addHint="or drag it onto this box"
            onAddFile={handlePickOsaFile}
            item={
              osaFile
                ? {
                    key: `${osaFile.name}-${osaFile.size}`,
                    onRemove: () => {
                      setOsaError(null);
                      onChange({ ...value, osaFile: null });
                    },
                    removeLabel: "Remove OSA file",
                    content: (
                      <div className="flex items-center gap-3 rounded-md border border-neutral-800 bg-neutral-950 py-3 pl-3 pr-10">
                        <span className="flex size-9 shrink-0 items-center justify-center rounded bg-neutral-900 text-neutral-400">
                          {osaFile.name.toLowerCase().endsWith(".zip") ? (
                            <FileArchive size={16} aria-hidden />
                          ) : (
                            <FileJson size={16} aria-hidden />
                          )}
                        </span>
                        <div className="min-w-0 space-y-0.5">
                          <p className="truncate text-sm text-neutral-100">{osaFile.name}</p>
                          <div className="flex items-center gap-2 text-xs text-neutral-500">
                            <span>{formatFileSize(osaFile.size)}</span>
                            <Pill tone="accent">Ready</Pill>
                          </div>
                        </div>
                      </div>
                    ),
                  }
                : null
            }
          />
          <FieldError alert>{osaError}</FieldError>
        </div>
      )}

      {value.kind === "source" && (
        <div className="space-y-3">
          <div className="space-y-1.5">
            <FieldLabel label="Vidit source URL or ID" htmlFor={sourceInputId} />
            <div className="flex flex-col gap-2 sm:flex-row">
              <Input
                id={sourceInputId}
                type="text"
                value={value.sourceInput}
                onChange={(e) => {
                  lookupSourceMutation.reset();
                  onChange({
                    ...value,
                    sourceInput: e.target.value,
                    matchedSource: null,
                  });
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    handleLookupSource();
                  }
                }}
                placeholder="https://example.org/sources/... or source UUID"
                invalid={!!lookupSourceMutation.error}
              />
              <Button
                action="search"
                variant="secondary"
                disabled={lookupSourceMutation.loading || !value.sourceInput.trim()}
                onClick={handleLookupSource}
                className="shrink-0 whitespace-nowrap"
              >
                {lookupSourceMutation.loading ? "Looking up…" : "Look up"}
              </Button>
            </div>
            <FieldError alert>{lookupSourceMutation.error}</FieldError>
          </div>

          {value.matchedSource && (
            <Item
              variant="list"
              newTab
              {...sourceItem(value.matchedSource)}
              badge={<Pill tone="accent">Ready</Pill>}
              actions={
                <RemoveButton
                  label="Clear matched source"
                  onClick={() => onChange({ ...value, matchedSource: null })}
                />
              }
            />
          )}
        </div>
      )}
    </Card>
  );
}
