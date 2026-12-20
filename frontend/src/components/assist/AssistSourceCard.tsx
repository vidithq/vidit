"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Loader2 } from "lucide-react";

import { sourceItem } from "@/components/items";
import { ActionIcon, Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { FieldError } from "@/components/ui/ErrorNotice";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { FileManager } from "@/components/ui/FileManager";
import { Input } from "@/components/ui/Input";
import { Item } from "@/components/ui/Item";
import { Pill } from "@/components/ui/Pill";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { useMutation } from "@/hooks/useMutation";
import { apiFetch, errorMessage } from "@/lib/api";
import {
  detectAssistShots,
  formatShotRangeLabel,
  parseViditSourceId,
  type AssistShotRead,
  type AssistSourceKind,
} from "@/lib/assist";
import { ASSIST_MAX_MEDIA } from "@/lib/api-constants";
import { cn } from "@/lib/cn";
import { parseHttp, safeHostname } from "@/lib/format";
import {
  importSourceFile,
  isImportableLink,
  uploadSourceFile,
  type SourceDetail,
  type Upload,
} from "@/lib/sources";

type AssistFormSourceKind = Exclude<AssistSourceKind, "osa">;

/** One staged media of a run. `postIndex` is its position in the fetched post; a file the
 *  analyst added has none. */
export interface AssistStagedMedia {
  upload: Upload;
  postIndex?: number;
}

export interface AssistReusedRunMedia {
  runId: string;
  kind: "link" | "upload";
  label: string;
  thumbnailUrl: string | null;
  mediaCount: number;
}

export interface AssistShotSelection {
  mediaKey: string;
  shots: AssistShotRead[];
  selectedIndices: number[];
}

/** At most one of `media`, `reusedRun` and `matchedSource` is set: the footage the run takes. */
export interface AssistSourceValue {
  /** The one text field: a post link to fetch, a Vidit source link or UUID to look up, or the
   *  page the added files come from. */
  link: string;
  media: AssistStagedMedia[];
  postedAt: string | null;
  postKinds: Upload["kind"][];
  reusedRun: AssistReusedRunMedia | null;
  matchedSource: SourceDetail | null;
  shotSelection: AssistShotSelection | null;
  shotDetectionError: { mediaKey: string; message: string } | null;
}

export function emptyAssistSource(link = ""): AssistSourceValue {
  return {
    link,
    media: [],
    postedAt: null,
    postKinds: [],
    reusedRun: null,
    matchedSource: null,
    shotSelection: null,
    shotDetectionError: null,
  };
}

/** The `source_kind` a run sends, read from the staged footage: files alone are an upload. */
export function assistSourceKind(value: AssistSourceValue): AssistFormSourceKind {
  if (value.matchedSource) return "source";
  if (value.reusedRun) return value.reusedRun.kind;
  return value.media.some((entry) => entry.postIndex !== undefined) ? "link" : "upload";
}

/** True when the link names where uploaded footage comes from, so it is neither fetched nor
 *  looked up and a run requires it. */
export function assistLinkIsOrigin(value: AssistSourceValue): boolean {
  return (
    assistSourceKind(value) === "upload" && (value.media.length > 0 || value.reusedRun !== null)
  );
}

type LinkIntent = "source" | "post" | "origin" | "invalid";

function linkIntent(link: string): LinkIntent | null {
  const trimmed = link.trim();
  if (!trimmed) return null;
  if (parseViditSourceId(trimmed)) return "source";
  if (isImportableLink(trimmed)) return "post";
  return parseHttp(trimmed) ? "origin" : "invalid";
}

/** The video shot detection runs on: the staged video, or the video of the matched source. */
function shotVideo(value: AssistSourceValue) {
  const uploadId = value.media.find((entry) => entry.upload.kind === "video")?.upload.id ?? null;
  const sourceId =
    value.matchedSource?.media?.kind === "video" ? value.matchedSource.id : null;
  const mediaKey = uploadId ? `upload:${uploadId}` : sourceId ? `source:${sourceId}` : null;
  return { uploadId, sourceId, mediaKey };
}

/** True while shot detection runs on the video. A run started now would skip the shot choice. */
export function assistShotsPending(value: AssistSourceValue): boolean {
  const { mediaKey } = shotVideo(value);
  return (
    mediaKey !== null &&
    value.shotSelection?.mediaKey !== mediaKey &&
    value.shotDetectionError?.mediaKey !== mediaKey
  );
}

/** The post media a run takes: every image and the first video, up to the media limit. */
function postMediaIndices(kinds: Upload["kind"][]): number[] {
  const firstVideo = kinds.indexOf("video");
  const picked = kinds.flatMap((kind, index) =>
    index === 0 || kind === "image" || index === firstVideo ? [index] : [],
  );
  return (picked.length > 0 ? picked : [0]).slice(0, ASSIST_MAX_MEDIA);
}

const ONE_VIDEO_ERROR = "A run takes one video at most. Remove the staged video to use this one.";

/**
 * Source section of `/assist`: one link field and one file box, with no source type to pick. The
 * link decides what happens: a social post is fetched, a Vidit source is looked up, and any other
 * page stays as the origin of the files the analyst adds. Staged media are views of the same
 * place, one `Item` row each.
 */
export function AssistSourceCard({
  value,
  onChange,
  autoLookupSourceId,
  onPostTextExtracted,
}: {
  value: AssistSourceValue;
  onChange: (next: AssistSourceValue) => void;
  /** Optional source UUID prefilled from query params to resolve automatically once on mount. */
  autoLookupSourceId?: string | null;
  /** Called when fetching a social link returns post text so empty context can be prefilled. */
  onPostTextExtracted?: (postText: string) => void;
}) {
  const linkInputId = useId();
  const autoLookedUpRef = useRef<string | null>(null);
  const valueRef = useRef(value);
  useEffect(() => {
    valueRef.current = value;
  }, [value]);
  const onChangeRef = useRef(onChange);
  useEffect(() => {
    onChangeRef.current = onChange;
  }, [onChange]);

  const [shotAttempt, setShotAttempt] = useState(0);
  const [minWarnKey, setMinWarnKey] = useState<string | null>(null);

  const staged = value.media;
  const {
    uploadId: activeUploadId,
    sourceId: activeSourceId,
    mediaKey: activeMediaKey,
  } = shotVideo(value);
  const shotsPending = assistShotsPending(value);
  const videoBadge = shotsPending ? (
    <Pill tone="warning" icon={<Loader2 size={11} className="animate-spin" aria-hidden />}>
      Detecting shots
    </Pill>
  ) : (
    <Pill tone="accent">Ready</Pill>
  );

  useEffect(() => {
    if (!activeMediaKey) return;
    if (valueRef.current.shotSelection?.mediaKey === activeMediaKey) return;
    const req = activeUploadId ? { upload_id: activeUploadId } : { source_id: activeSourceId };
    const controller = new AbortController();
    detectAssistShots(req, { signal: controller.signal })
      .then((res) => {
        if (controller.signal.aborted) return;
        const shots = res.shots ?? [];
        onChangeRef.current({
          ...valueRef.current,
          shotSelection: {
            mediaKey: activeMediaKey,
            shots,
            selectedIndices: shots.map((shot) => shot.index),
          },
        });
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        onChangeRef.current({
          ...valueRef.current,
          shotDetectionError: {
            mediaKey: activeMediaKey,
            message: errorMessage(err, "Shot detection failed."),
          },
        });
      });
    return () => controller.abort();
  }, [activeMediaKey, activeUploadId, activeSourceId, shotAttempt]);

  const stageLinkMutation = useMutation(
    async (url: string) => {
      const first = await importSourceFile(url, 0, true);
      const indices = postMediaIndices(first.post_media);
      const media: AssistStagedMedia[] = [];
      for (const index of indices) {
        try {
          const { post_media, posted_at, post_text, ...upload } =
            index === 0 ? first : await importSourceFile(url, index);
          media.push({ upload, postIndex: index });
        } catch {
          // The files that did import stay staged; the count below names the rest.
        }
      }
      return { first, media, missed: indices.length - media.length };
    },
    {
      fallback: "Could not import media from that link.",
      onSuccess: ({ first, media, missed }, url) => {
        onChange({
          ...emptyAssistSource(url),
          media,
          postedAt: first.posted_at ?? null,
          postKinds: first.post_media,
        });
        if (missed > 0) {
          stageLinkMutation.setError(
            `Could not import ${missed} of the ${media.length + missed} media files of that post.`,
          );
        }
        if (first.post_text && first.post_text.trim()) {
          onPostTextExtracted?.(first.post_text.trim());
        }
      },
    },
  );

  const swapLinkVideoMutation = useMutation(
    async (url: string, index: number) => importSourceFile(url, index),
    {
      fallback: "Could not import that video.",
      onSuccess: (result, _url, index) => {
        const { post_media, posted_at, post_text, ...upload } = result;
        const current = valueRef.current;
        onChange({
          ...current,
          shotSelection: null,
          media: current.media.map((entry) =>
            entry.postIndex !== undefined && entry.upload.kind === "video"
              ? { upload, postIndex: index }
              : entry,
          ),
        });
      },
    },
  );

  const directUploadMutation = useMutation(
    async (file: File) => {
      const uploads = await uploadSourceFile(file);
      if (!uploads[0]) {
        throw new Error("Upload did not return a staged file.");
      }
      return uploads[0];
    },
    {
      fallback: "Could not stage that media file.",
      onSuccess: (upload) => {
        const current = valueRef.current;
        if (current.media.some((entry) => entry.upload.sha256 === upload.sha256)) {
          directUploadMutation.setError("That file is already staged.");
          return;
        }
        if (
          upload.kind === "video" &&
          current.media.some((entry) => entry.upload.kind === "video")
        ) {
          directUploadMutation.setError(ONE_VIDEO_ERROR);
          return;
        }
        onChange({
          ...current,
          reusedRun: null,
          matchedSource: null,
          media: [...current.media, { upload }],
        });
      },
    },
  );

  const lookupSourceMutation = useMutation(
    async (sourceId: string) =>
      apiFetch<SourceDetail>(`/sources/${encodeURIComponent(sourceId)}`),
    {
      fallback: "Could not load that Vidit source.",
      onSuccess: (detail) => {
        if (detail.media === null && detail.links.length === 0) {
          lookupSourceMutation.setError(
            "This source has no media or link and cannot be used for an assist run.",
          );
          return;
        }
        onChange({ ...emptyAssistSource(valueRef.current.link), matchedSource: detail });
      },
    },
  );

  useEffect(() => {
    if (!autoLookupSourceId || autoLookedUpRef.current === autoLookupSourceId) return;
    const controller = new AbortController();
    apiFetch<SourceDetail>(`/sources/${encodeURIComponent(autoLookupSourceId)}`, {
      signal: controller.signal,
    })
      .then((detail) => {
        if (controller.signal.aborted) return;
        autoLookedUpRef.current = autoLookupSourceId;
        if (detail.media !== null || detail.links.length > 0) {
          onChangeRef.current({
            ...emptyAssistSource(autoLookupSourceId),
            matchedSource: detail,
          });
        }
      })
      .catch(() => {
        // Ignore prefill lookup failure; the analyst can still click Look up.
      });
    return () => controller.abort();
  }, [autoLookupSourceId]);

  const reusedRun = value.reusedRun;
  const linkIsOrigin = assistLinkIsOrigin(value);
  const intent = linkIntent(value.link);
  const linkBusy = stageLinkMutation.loading || lookupSourceMutation.loading;

  const resetLinkErrors = () => {
    stageLinkMutation.reset();
    swapLinkVideoMutation.reset();
    lookupSourceMutation.reset();
  };

  // Footage fetched or looked up belongs to the link it came from, so a new link drops it.
  const changeLink = (link: string) => {
    resetLinkErrors();
    onChange(linkIsOrigin ? { ...value, link } : emptyAssistSource(link));
  };

  const submitLink = (explicitLink?: string) => {
    if (linkIsOrigin) return;
    const link = (explicitLink ?? value.link).trim();
    resetLinkErrors();
    const sourceId = parseViditSourceId(link);
    if (sourceId) {
      void lookupSourceMutation.run(sourceId);
    } else if (isImportableLink(link)) {
      directUploadMutation.reset();
      void stageLinkMutation.run(link);
    } else if (parseHttp(link) === null) {
      stageLinkMutation.setError(
        "Paste an X, Bluesky, Telegram, or TikTok post link, a Vidit source link, or the page the footage comes from.",
      );
    }
  };

  const originError =
    linkIsOrigin && intent === "invalid"
      ? "Enter a valid http:// or https:// URL where this footage was posted."
      : null;
  const linkError =
    stageLinkMutation.error ??
    swapLinkVideoMutation.error ??
    lookupSourceMutation.error ??
    originError;
  const linkHint =
    linkError || linkBusy || linkIsOrigin || staged.length > 0 || reusedRun || value.matchedSource
      ? null
      : intent === "post"
        ? "Press Enter or click Fetch media to stage the footage."
        : intent === "source"
          ? "Press Enter or click Look up to load the source."
          : intent === "origin"
            ? "Nothing to fetch from this page. Add the photo or video below."
            : null;

  const reusedItem = reusedRun && (
    <Item
      variant="list"
      kind="assist"
      title={reusedRun.label}
      media={
        reusedRun.thumbnailUrl
          ? { file: { storage_url: reusedRun.thumbnailUrl, kind: "image", role: "proof" } }
          : undefined
      }
      extra={[
        reusedRun.mediaCount > 1
          ? `Reusing ${reusedRun.mediaCount} media files from previous run`
          : "Reusing media from previous run",
      ]}
      badge={<Pill tone="accent">Ready</Pill>}
      actions={
        <RemoveButton
          label="Use different media"
          onClick={() => onChange({ ...value, reusedRun: null, shotSelection: null })}
        />
      }
    />
  );

  const postVideoIndices = value.postKinds.flatMap((kind, index) =>
    kind === "video" ? [index] : [],
  );

  const stagedList = staged.length > 0 && (
    <div className="space-y-2">
      {staged.map((entry) => {
        const { upload, postIndex } = entry;
        const title =
          upload.original_filename ||
          (postIndex !== undefined ? safeHostname(value.link) : "Uploaded media");
        const videoPosition =
          upload.kind === "video" && postIndex !== undefined
            ? postVideoIndices.indexOf(postIndex)
            : -1;
        const swappable = videoPosition >= 0 && postVideoIndices.length > 1;
        return (
          <Item
            key={upload.id}
            variant="list"
            kind="source"
            title={title}
            media={{ file: { storage_url: upload.storage_url, kind: upload.kind, role: "proof" } }}
            extra={[
              swappable
                ? `Video ${videoPosition + 1} of ${postVideoIndices.length}`
                : upload.kind === "video"
                  ? "Video"
                  : "Image",
            ]}
            badge={upload.kind === "video" ? videoBadge : <Pill tone="accent">Ready</Pill>}
            actions={
              <div className="flex items-center gap-1">
                {swappable && (
                  <Button
                    action="next"
                    variant="ghost"
                    disabled={swapLinkVideoMutation.loading}
                    onClick={() =>
                      void swapLinkVideoMutation.run(
                        value.link.trim(),
                        postVideoIndices[(videoPosition + 1) % postVideoIndices.length],
                      )
                    }
                  >
                    Next
                  </Button>
                )}
                <RemoveButton
                  label={`Remove ${title}`}
                  onClick={() => {
                    directUploadMutation.reset();
                    onChange({
                      ...value,
                      shotSelection: upload.kind === "video" ? null : value.shotSelection,
                      media: staged.filter((other) => other !== entry),
                    });
                  }}
                />
              </div>
            }
          />
        );
      })}
    </div>
  );

  const addZone = !reusedRun && !value.matchedSource && staged.length < ASSIST_MAX_MEDIA && (
    <>
      <FileManager
        layout="stack"
        accept="image/*,video/*"
        addLabel={
          directUploadMutation.loading
            ? "Uploading media…"
            : staged.length === 0
              ? "Choose a photo or video"
              : "Add a photo or video of the same place"
        }
        addHint={
          staged.length === 0
            ? "or drag it onto this box"
            : `Up to ${ASSIST_MAX_MEDIA} files, one video`
        }
        onAddFile={(picked) => {
          if (
            picked.type.startsWith("video/") &&
            staged.some((entry) => entry.upload.kind === "video")
          ) {
            directUploadMutation.setError(ONE_VIDEO_ERROR);
            return;
          }
          directUploadMutation.reset();
          void directUploadMutation.run(picked);
        }}
        item={null}
      />
      <FieldError alert>{directUploadMutation.error}</FieldError>
    </>
  );

  return (
    <section>
      <SectionEyebrow title="Source" />

      <Card dense>
        <div className="space-y-3">
          <div className="space-y-1.5">
            <FieldLabel
              label={
                linkIsOrigin ? (
                  <span>
                    Source link <span className="text-neutral-500">(required)</span>
                  </span>
                ) : (
                  "Post or Vidit source link"
                )
              }
              htmlFor={linkInputId}
              invalid={!!originError}
            />
            <div className="flex flex-col gap-2 sm:flex-row">
              <Input
                id={linkInputId}
                type="text"
                inputMode="url"
                required={linkIsOrigin}
                value={value.link}
                onChange={(e) => changeLink(e.target.value)}
                onPaste={(e) => {
                  const pasted = e.clipboardData.getData("text").trim();
                  const pastedIntent = linkIntent(pasted);
                  if (!linkIsOrigin && (pastedIntent === "post" || pastedIntent === "source")) {
                    e.preventDefault();
                    onChange(emptyAssistSource(pasted));
                    submitLink(pasted);
                  }
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    submitLink();
                  }
                }}
                placeholder={
                  linkIsOrigin
                    ? "https://... (original post where the footage appeared)"
                    : "https://x.com/user/status/..., https://t.me/..., or a Vidit source link"
                }
                invalid={!!linkError}
              />
              {!linkIsOrigin && (
                <Button
                  action={intent === "source" ? "search" : "import"}
                  variant="secondary"
                  disabled={linkBusy || (intent !== "post" && intent !== "source")}
                  onClick={() => submitLink()}
                  className="shrink-0 whitespace-nowrap"
                >
                  {intent === "source"
                    ? lookupSourceMutation.loading
                      ? "Looking up…"
                      : "Look up"
                    : stageLinkMutation.loading
                      ? "Fetching…"
                      : "Fetch media"}
                </Button>
              )}
            </div>
            <FieldError alert>{linkError}</FieldError>
            {linkHint && <p className="text-xs text-neutral-500">{linkHint}</p>}
          </div>

          {value.matchedSource && (
            <Item
              variant="list"
              newTab
              {...sourceItem(value.matchedSource)}
              badge={videoBadge}
              actions={
                <RemoveButton
                  label="Clear matched source"
                  onClick={() => onChange(emptyAssistSource())}
                />
              }
            />
          )}
          {reusedItem}
          {stagedList}
          {addZone}
        </div>

        {activeMediaKey !== null && (
          <ShotSelectionPanel
            mediaKey={activeMediaKey}
            selection={
              value.shotSelection?.mediaKey === activeMediaKey ? value.shotSelection : null
            }
            loading={shotsPending}
            error={
              value.shotSelection?.mediaKey !== activeMediaKey &&
              value.shotDetectionError?.mediaKey === activeMediaKey
                ? value.shotDetectionError.message
                : null
            }
            onRetry={() => {
              onChange({ ...value, shotDetectionError: null });
              setShotAttempt((n) => n + 1);
            }}
            minGuardVisible={minWarnKey === activeMediaKey}
            onToggle={(shotIndex) => {
              const current = value.shotSelection;
              if (!current || current.mediaKey !== activeMediaKey) return;
              const selectedSet = new Set(current.selectedIndices);
              if (selectedSet.has(shotIndex)) {
                if (selectedSet.size <= 1) {
                  setMinWarnKey(activeMediaKey);
                  return;
                }
                selectedSet.delete(shotIndex);
              } else {
                selectedSet.add(shotIndex);
              }
              setMinWarnKey(null);
              const nextIndices = current.shots
                .map((s) => s.index)
                .filter((idx) => selectedSet.has(idx));
              onChange({
                ...value,
                shotSelection: {
                  ...current,
                  selectedIndices: nextIndices,
                },
              });
            }}
            onSelectAll={() => {
              const current = value.shotSelection;
              if (!current || current.mediaKey !== activeMediaKey) return;
              setMinWarnKey(null);
              onChange({
                ...value,
                shotSelection: {
                  ...current,
                  selectedIndices: current.shots.map((s) => s.index),
                },
              });
            }}
          />
        )}
      </Card>
    </section>
  );
}

function ShotSelectionPanel({
  mediaKey,
  selection,
  loading,
  error,
  onRetry,
  minGuardVisible,
  onToggle,
  onSelectAll,
}: {
  mediaKey: string;
  selection: AssistShotSelection | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  minGuardVisible: boolean;
  onToggle: (shotIndex: number) => void;
  onSelectAll: () => void;
}) {
  if (loading) {
    return (
      <div className="mt-3 space-y-2.5 border-t border-neutral-800 pt-3">
        <div className="flex items-center gap-2 text-xs font-medium text-neutral-200">
          <Loader2 size={14} className="shrink-0 animate-spin text-orange-400" aria-hidden />
          Shots
        </div>
        <div aria-hidden className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-4">
          {[0, 1, 2, 3].map((i) => (
            <div
              key={i}
              className="aspect-video animate-pulse rounded-md border border-neutral-800 bg-neutral-800/60"
            />
          ))}
        </div>
        <p role="status" className="text-xs text-neutral-400">
          Detecting video shots. A long or high-resolution video can take up to two minutes. You
          can start once detection ends.
        </p>
      </div>
    );
  }
  if (error !== null) {
    return (
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-neutral-800 pt-3">
        <p role="status" className="text-xs text-neutral-400">
          {error} The full video will be analyzed.
        </p>
        <Button action="retry" variant="ghost" onClick={onRetry}>
          Retry
        </Button>
      </div>
    );
  }
  if (!selection || selection.shots.length < 2) {
    return null;
  }

  const selectedSet = new Set(selection.selectedIndices);
  const selectedCount = selection.shots.filter((shot) => selectedSet.has(shot.index)).length;
  const allSelected = selectedCount === selection.shots.length;

  return (
    <div key={mediaKey} className="mt-3 space-y-2.5 border-t border-neutral-800 pt-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-xs font-medium text-neutral-200">Shots</span>
          <span className="font-mono text-xs text-neutral-400">
            {selectedCount}/{selection.shots.length}
          </span>
        </div>
        <Button
          action="accept"
          variant="ghost"
          disabled={allSelected}
          onClick={onSelectAll}
        >
          All
        </Button>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-4">
        {selection.shots.map((shot) => {
          const isSelected = selectedSet.has(shot.index);
          const rangeLabel = formatShotRangeLabel(shot);
          return (
            <button
              key={shot.index}
              type="button"
              aria-pressed={isSelected}
              aria-label={`Shot ${shot.index}, ${rangeLabel}`}
              onClick={() => onToggle(shot.index)}
              className={cn(
                "group min-w-0 cursor-pointer overflow-hidden rounded-md border text-left transition-colors",
                isSelected
                  ? "border-orange-500/50 bg-orange-500/10 hover:border-orange-500/70"
                  : "border-neutral-700 bg-neutral-950/60 opacity-65 hover:border-orange-500/40 hover:opacity-100",
              )}
            >
              <div className="relative aspect-video w-full overflow-hidden bg-neutral-950">
                {/* eslint-disable-next-line @next/next/no-img-element */}
                <img
                  src={shot.thumbnail_url}
                  alt=""
                  className="h-full w-full object-cover"
                />
                <span className="absolute top-1 left-1 rounded bg-black/70 px-1.5 py-0.5 font-mono text-[10px] text-neutral-200">
                  {shot.index}
                </span>
                <span
                  aria-hidden
                  className={cn(
                    "absolute top-1 right-1 flex size-5 items-center justify-center rounded border transition-colors",
                    isSelected
                      ? "border-orange-500 bg-orange-500 text-neutral-950"
                      : "border-neutral-500 bg-neutral-950/75 text-transparent",
                  )}
                >
                  {isSelected && <ActionIcon action="accept" />}
                </span>
              </div>
              <div className="px-2 py-1.5">
                <span
                  className={cn(
                    "block truncate font-mono text-[11px] leading-tight",
                    isSelected ? "text-neutral-200" : "text-neutral-400",
                  )}
                >
                  {rangeLabel}
                </span>
              </div>
            </button>
          );
        })}
      </div>

      {minGuardVisible && (
        <p role="status" className="text-xs text-amber-300">
          Keep at least one shot selected.
        </p>
      )}
    </div>
  );
}
