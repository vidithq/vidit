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
import { SegmentedControl, type SegmentedControlOption } from "@/components/ui/SegmentedControl";
import { useMutation } from "@/hooks/useMutation";
import { apiFetch, errorMessage } from "@/lib/api";
import {
  ASSIST_SOURCE_KIND_LABELS,
  detectAssistShots,
  formatShotRangeLabel,
  parseViditSourceId,
  type AssistShotRead,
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

export type AssistUiSourceKind = "link" | "upload" | "source";

const SOURCE_OPTIONS: SegmentedControlOption<AssistUiSourceKind>[] = [
  { value: "link", label: ASSIST_SOURCE_KIND_LABELS.link },
  { value: "upload", label: ASSIST_SOURCE_KIND_LABELS.upload },
  { value: "source", label: ASSIST_SOURCE_KIND_LABELS.source },
];

/** One staged media of a run. `postIndex` is its position in the fetched post; a file the
 *  analyst added has none. */
export interface AssistStagedMedia {
  upload: Upload;
  postIndex?: number;
}

export interface AssistLinkState {
  url: string;
  media: AssistStagedMedia[];
  postedAt: string | null;
  postText: string | null;
  postKinds: Upload["kind"][];
}

export interface AssistUploadState {
  media: AssistStagedMedia[];
  sourceUrl: string;
}

export interface AssistReusedRunMedia {
  runId: string;
  label: string;
  thumbnailUrl: string | null;
  mediaCount: number;
}

export interface AssistShotSelection {
  mediaKey: string;
  shots: AssistShotRead[];
  selectedIndices: number[];
}

export interface AssistSourceValue {
  kind: AssistUiSourceKind;
  link: AssistLinkState;
  directUpload: AssistUploadState;
  reusedRun: AssistReusedRunMedia | null;
  sourceInput: string;
  matchedSource: SourceDetail | null;
  shotSelection: AssistShotSelection | null;
  shotDetectionError: { mediaKey: string; message: string } | null;
}

export function emptyAssistLink(url: string): AssistLinkState {
  return { url, media: [], postedAt: null, postText: null, postKinds: [] };
}

/** The staged media of the active source kind, in the order the run sends them. */
export function assistStagedMedia(value: AssistSourceValue): AssistStagedMedia[] {
  if (value.reusedRun) return [];
  if (value.kind === "link") return value.link.media;
  if (value.kind === "upload") return value.directUpload.media;
  return [];
}

/** The video shot detection runs on: the staged video, or the video of the matched source. */
function shotVideo(value: AssistSourceValue) {
  const uploadId =
    assistStagedMedia(value).find((entry) => entry.upload.kind === "video")?.upload.id ?? null;
  const sourceId =
    !value.reusedRun && value.kind === "source" && value.matchedSource?.media?.kind === "video"
      ? value.matchedSource.id
      : null;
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

function withStagedMedia(value: AssistSourceValue, media: AssistStagedMedia[]): AssistSourceValue {
  return value.kind === "link"
    ? { ...value, link: { ...value.link, media } }
    : { ...value, directUpload: { ...value.directUpload, media } };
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
 * Source input section for `/assist`, switching between the media of a social link, uploaded
 * photos and one video (with a required original source link), or an existing Vidit source.
 * Staged media are views of the same place, one `Item` row each.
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
  const uploadUrlInputId = useId();
  const sourceInputId = useId();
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

  const staged = assistStagedMedia(value);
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
      const first = await importSourceFile(url, 0);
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
          ...valueRef.current,
          reusedRun: null,
          shotSelection: null,
          link: {
            url,
            media,
            postedAt: first.posted_at ?? null,
            postText: first.post_text ?? null,
            postKinds: first.post_media,
          },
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
          link: {
            ...current.link,
            media: current.link.media.map((entry) =>
              entry.postIndex !== undefined && entry.upload.kind === "video"
                ? { upload, postIndex: index }
                : entry,
            ),
          },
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
        const media = assistStagedMedia(current);
        if (media.some((entry) => entry.upload.sha256 === upload.sha256)) {
          directUploadMutation.setError("That file is already staged.");
          return;
        }
        if (upload.kind === "video" && media.some((entry) => entry.upload.kind === "video")) {
          directUploadMutation.setError(ONE_VIDEO_ERROR);
          return;
        }
        onChange(withStagedMedia({ ...current, reusedRun: null }, [...media, { upload }]));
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
          onChange({ ...valueRef.current, matchedSource: null, shotSelection: null });
          return;
        }
        onChange({ ...valueRef.current, reusedRun: null, matchedSource: detail, shotSelection: null });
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
            ...valueRef.current,
            kind: "source",
            sourceInput: autoLookupSourceId,
            reusedRun: null,
            matchedSource: detail,
            shotSelection: null,
          });
        }
      })
      .catch(() => {
        // Ignore prefill lookup failure; the analyst can still click Look up.
      });
    return () => controller.abort();
  }, [autoLookupSourceId]);

  const handleStageLink = (explicitUrl?: string) => {
    const trimmed = (explicitUrl ?? value.link.url).trim();
    if (!trimmed) {
      stageLinkMutation.setError("Paste a link to stage its media.");
      return;
    }
    if (!isImportableLink(trimmed)) {
      stageLinkMutation.setError("Paste a direct X, Bluesky, Telegram, or TikTok post URL.");
      return;
    }
    swapLinkVideoMutation.reset();
    directUploadMutation.reset();
    void stageLinkMutation.run(trimmed);
  };

  const handleLookupSource = () => {
    const id = parseViditSourceId(value.sourceInput);
    if (!id) {
      lookupSourceMutation.setError("Paste a Vidit source URL or UUID.");
      onChange({ ...value, matchedSource: null, shotSelection: null });
      return;
    }
    void lookupSourceMutation.run(id);
  };

  const reusedRun = value.reusedRun;
  const trimmedUploadUrl = value.directUpload.sourceUrl.trim();
  const uploadUrlError =
    trimmedUploadUrl.length > 0 && parseHttp(trimmedUploadUrl) === null
      ? "Enter a valid http:// or https:// URL where this footage was posted."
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

  const postVideoIndices = value.link.postKinds.flatMap((kind, index) =>
    kind === "video" ? [index] : [],
  );

  const stagedList = staged.length > 0 && (
    <div className="space-y-2">
      {staged.map((entry) => {
        const { upload, postIndex } = entry;
        const title =
          upload.original_filename ||
          (postIndex !== undefined ? safeHostname(value.link.url) : "Uploaded media");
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
                        value.link.url.trim(),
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
                    onChange(
                      withStagedMedia(
                        {
                          ...value,
                          shotSelection: upload.kind === "video" ? null : value.shotSelection,
                        },
                        staged.filter((other) => other !== entry),
                      ),
                    );
                  }}
                />
              </div>
            }
          />
        );
      })}
    </div>
  );

  const addZone = !reusedRun &&
    staged.length < ASSIST_MAX_MEDIA &&
    (value.kind === "upload" || staged.length > 0) && (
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
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <SectionEyebrow title="Source" margin="none" />
        <SegmentedControl<AssistUiSourceKind>
          aria-label="Source type"
          options={SOURCE_OPTIONS}
          value={value.kind}
          onChange={(kind) => {
            stageLinkMutation.reset();
            swapLinkVideoMutation.reset();
            directUploadMutation.reset();
            lookupSourceMutation.reset();
            onChange({
              ...value,
              kind,
              reusedRun: kind === value.kind ? value.reusedRun : null,
              shotSelection: kind === value.kind ? value.shotSelection : null,
            });
          }}
        />
      </div>

      <Card dense>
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
                      reusedRun: null,
                      shotSelection: null,
                      link: emptyAssistLink(e.target.value),
                    });
                  }}
                  onPaste={(e) => {
                    const pasted = e.clipboardData.getData("text").trim();
                    if (pasted && isImportableLink(pasted)) {
                      e.preventDefault();
                      stageLinkMutation.reset();
                      onChange({
                        ...value,
                        reusedRun: null,
                        shotSelection: null,
                        link: emptyAssistLink(pasted),
                      });
                      handleStageLink(pasted);
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      handleStageLink();
                    }
                  }}
                  placeholder="https://x.com/user/status/..., https://t.me/..., or https://bsky.app/..."
                  invalid={!!stageLinkMutation.error}
                />
                <Button
                  action="import"
                  variant="secondary"
                  disabled={stageLinkMutation.loading || !value.link.url.trim()}
                  onClick={() => handleStageLink()}
                  className="shrink-0 whitespace-nowrap"
                >
                  {stageLinkMutation.loading ? "Fetching…" : "Fetch media"}
                </Button>
              </div>
              <FieldError alert>{stageLinkMutation.error ?? swapLinkVideoMutation.error}</FieldError>
              {!stageLinkMutation.error &&
                !stageLinkMutation.loading &&
                staged.length === 0 &&
                !reusedRun &&
                value.link.url.trim().length > 0 && (
                  <p className="text-xs text-neutral-500">
                    Press Enter or click Fetch media to stage the footage.
                  </p>
                )}
            </div>

            {reusedItem}
            {stagedList}
            {addZone}
          </div>
        )}

        {value.kind === "upload" && (
          <div className="space-y-3">
            {reusedItem}
            {stagedList}
            {addZone}

            <div className="space-y-1.5">
              <FieldLabel
                label={
                  <span>
                    Source link <span className="text-neutral-500">(required)</span>
                  </span>
                }
                htmlFor={uploadUrlInputId}
                invalid={!!uploadUrlError}
              />
              <Input
                id={uploadUrlInputId}
                type="url"
                required
                value={value.directUpload.sourceUrl}
                onChange={(e) =>
                  onChange({
                    ...value,
                    directUpload: { ...value.directUpload, sourceUrl: e.target.value },
                  })
                }
                placeholder="https://... (original post where the footage appeared)"
                invalid={!!uploadUrlError}
              />
              <FieldError alert>{uploadUrlError}</FieldError>
            </div>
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
                      reusedRun: null,
                      sourceInput: e.target.value,
                      matchedSource: null,
                      shotSelection: null,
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
                badge={videoBadge}
                actions={
                  <RemoveButton
                    label="Clear matched source"
                    onClick={() => onChange({ ...value, matchedSource: null, shotSelection: null })}
                  />
                }
              />
            )}
          </div>
        )}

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
