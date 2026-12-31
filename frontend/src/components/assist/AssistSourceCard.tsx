"use client";

import { useEffect, useRef, useState } from "react";
import { Link2, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { DetailRow } from "@/components/ui/DetailRow";
import { Dialog } from "@/components/ui/Dialog";
import { FieldError } from "@/components/ui/ErrorNotice";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { FileManager } from "@/components/ui/FileManager";
import { Input, Select } from "@/components/ui/Input";
import { MediaLightboxBody } from "@/components/ui/MediaLightbox";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SourceLabel } from "@/components/ui/SourceLabel";
import { cn } from "@/lib/cn";
import { Item } from "@/components/ui/Item";
import { Pill } from "@/components/ui/Pill";
import { ApiError, errorMessage } from "@/lib/api";
import { ASSIST_MAX_MEDIA, ASSIST_MAX_VIDEO_DURATION_S, SOURCE_URL_MAX_LEN } from "@/lib/api-constants";
import { detectAssistShots, formatTimecode } from "@/lib/assist";
import { parseHttp, pluralNoun } from "@/lib/format";
import { importSourceFile, isAssistLink, uploadVideoFrame } from "@/lib/sources";
import { AssistClipPreview } from "./AssistClipPreview";
import {
  asset,
  captureFrame,
  emptyAssistSource,
  inspect,
  sourceGroups,
  videoLimitError,
  type Asset,
  type Film,
  type AssistSourceValue,
} from "./assistMedia";

export function AssistSourceCard({
  value,
  onChange,
  onBusy,
  reviewOpen,
  onPostTextExtracted,
}: {
  value: AssistSourceValue;
  onChange: (next: AssistSourceValue) => void;
  reviewOpen?: boolean;
  onBusy?: (busy: boolean) => void;
  onPostTextExtracted?: (text: string) => void;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const linkInput = useRef<HTMLInputElement>(null);
  const state = useRef(value);
  const [adding, setAdding] = useState(false);
  const request = useRef<AbortController | null>(null);
  const revealAdded = useRef(false);
  const lastGroup = useRef<HTMLElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [draft, setDraft] = useState("");
  const [captured, setCaptured] = useState<string>();
  const { video, videos, photos } = inspect(value);
  const groups = sourceGroups(value);
  const populated = !!value.items.length;
  const { reusedRun } = value;
  const reusedHasVideo = !!reusedRun?.videoUrl;
  const reusedCount = reusedRun?.mediaCount ?? 0;
  const capacity = Math.max(0, ASSIST_MAX_MEDIA - reusedCount - photos.length - Number(!reusedHasVideo && !!video));
  const changeRef = useRef(onChange);
  useEffect(() => {
    changeRef.current = onChange;
  }, [onChange]);
  const set = (next: AssistSourceValue) => {
    state.current = next;
    changeRef.current(next);
  };
  useEffect(() => {
    state.current = value;
    if (revealAdded.current && !adding) {
      revealAdded.current = false;
      lastGroup.current?.scrollIntoView({ block: "nearest" });
    }
  }, [value, adding]);
  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    onBusy?.(busy || adding);
    if (adding) linkInput.current?.focus();
  }, [onBusy, busy, adding]);

  useEffect(() => {
    if (!captured) return;
    const timer = window.setTimeout(() => setCaptured(undefined), 2600);
    return () => window.clearTimeout(timer);
  }, [captured]);

  useEffect(() => {
    if (reviewOpen) panel.current?.querySelector("video")?.pause();
  }, [reviewOpen]);

  const pendingId = !reusedHasVideo && video?.status === "loading" ? video.id : null;
  useEffect(() => {
    if (!pendingId) return;
    const controller = new AbortController();
    const { signal } = controller;
    function finish(
      shots: Film["shots"],
      duration?: number,
      detectionError?: string,
      rejected = false,
    ) {
      if (signal.aborted) return;
      const current = state.current;
      const items = current.items.map((item): Asset => {
        if (item.id !== pendingId || item.kind !== "video") return item;
        const length = duration || item.duration;
        const status: Film["status"] = detectionError ? (rejected ? "rejected" : "failed") : "ready";
        const canSelectAll = !rejected && length > 0 && length <= ASSIST_MAX_VIDEO_DURATION_S;
        return {
          ...item,
          duration: length,
          shots,
          detectionError,
          status,
          ranges: rejected
            ? []
            : item.ranges.length
              ? item.ranges
              : shots.length > 1 || !canSelectAll
                ? []
                : [[0, length]],
        };
      });
      state.current = { ...current, items };
      changeRef.current(state.current);
    }
    void detectAssistShots({ upload_id: pendingId }, { signal })
      .then((result) => finish(result.shots ?? [], result.duration_s))
      .catch((err) =>
        finish(
          [],
          undefined,
          errorMessage(err, "Shot detection failed."),
          err instanceof ApiError && (err.status === 400 || err.status === 413),
        ),
      );
    return () => controller.abort();
  }, [pendingId]);

  const pendingReusedRunId =
    reusedRun?.videoUrl && reusedRun.status === "loading" ? reusedRun.runId : null;
  useEffect(() => {
    if (!pendingReusedRunId) return;
    const controller = new AbortController();
    const { signal } = controller;
    function finish(
      shots: Film["shots"],
      duration?: number,
      detectionError?: string,
      rejected = false,
    ) {
      if (signal.aborted) return;
      const current = state.current;
      const rr = current.reusedRun;
      if (!rr || rr.runId !== pendingReusedRunId) return;
      const length = duration || rr.duration;
      const status: Film["status"] = detectionError ? (rejected ? "rejected" : "failed") : "ready";
      const canSelectAll = !rejected && length > 0 && length <= ASSIST_MAX_VIDEO_DURATION_S;
      state.current = {
        ...current,
        reusedRun: {
          ...rr,
          duration: length,
          shots,
          detectionError,
          status,
          ranges: rejected
            ? []
            : rr.ranges.length
              ? rr.ranges
              : shots.length > 1 || !canSelectAll
                ? []
                : [[0, length]],
        },
      };
      changeRef.current(state.current);
    }
    void detectAssistShots({ run_id: pendingReusedRunId }, { signal })
      .then((result) => finish(result.shots ?? [], result.duration_s))
      .catch((err) =>
        finish(
          [],
          undefined,
          errorMessage(err, "Shot detection failed."),
          err instanceof ApiError && (err.status === 400 || err.status === 413),
        ),
      );
    return () => controller.abort();
  }, [pendingReusedRunId]);
  function updateVideo(fields: Partial<Film>) {
    if (!video) return;
    const current = state.current;
    set({
      ...current,
      items: current.items.map((item) =>
        item.kind === "video" && item.id === video.id ? { ...item, ...fields } : item,
      ),
    });
  }

  function remove(...removed: Asset[]) {
    const current = state.current;
    const items = current.items.filter((item) => !removed.includes(item));
    setError("");
    set(
      items.length || current.reusedRun
        ? { ...current, items, current: items.some((item) => item.id === current.current) ? current.current : undefined }
        : emptyAssistSource(),
    );
  }

  /** Runs one import, which `cancel` aborts, and adds the files that `load` appends. */
  async function add(load: (append: (file: Asset) => void, issues: Set<string>, signal: AbortSignal) => Promise<void>) {
    if (busy) return false;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError("");
    const added: Asset[] = [];
    const issues = new Set<string>();
    function append(file: Asset) {
      const rr = state.current.reusedRun;
      const rrHasVideo = !!rr?.videoUrl;
      const rrCount = rr?.mediaCount ?? 0;
      const current = [...state.current.items, ...added];
      if (current.some((item) => item.id === file.id || item.sha256 === file.sha256)) {
        issues.add("This file is already attached.");
        return;
      }
      if (rrHasVideo && file.kind === "video") {
        issues.add("A run takes one video at most.");
        return;
      }
      const hasVideo = current.some((item) => item.kind === "video");
      const total = rrCount + current.filter((item) => item.kind === "image").length + Number(!rrHasVideo && hasVideo);
      if (total >= ASSIST_MAX_MEDIA && (file.kind === "image" || rrHasVideo || !hasVideo)) {
        issues.add(`Limit of ${ASSIST_MAX_MEDIA} files per run.`);
        return;
      }
      added.push(file);
    }
    try {
      await load(append, issues, controller.signal);
      if (controller.signal.aborted || !added.length) return false;
      set({ ...state.current, link: "", items: [...state.current.items, ...added] });
      return true;
    } catch (err) {
      issues.add(errorMessage(err, "Could not import this post."));
      return false;
    } finally {
      if (request.current === controller) {
        request.current = null;
        setBusy(false);
        setError([...issues].join(" "));
      }
    }
  }

  async function importPost(raw: string) {
    const url = parseHttp(raw.trim())?.href;
    if (!url || !isAssistLink(url)) {
      setError("Enter the link of an X, public Telegram, TikTok or Facebook post.");
      return;
    }
    if (
      groups.some((group) => group.link === url) ||
      (state.current.reusedRun?.sourceUrl && state.current.reusedRun.sourceUrl === url)
    ) {
      setError("This link is already in use.");
      return;
    }
    let text = "";
    const imported = await add(async (append, issues, signal) => {
      const first = await importSourceFile(url, 0, true);
      text = first.post_text?.trim() ?? "";
      const count = first.post_media.length;
      append(asset(first, url));
      for (let i = 1; i < Math.min(count, ASSIST_MAX_MEDIA); i++) {
        if (signal.aborted) return;
        try {
          append(asset(await importSourceFile(url, i), url));
        } catch (err) {
          issues.add(errorMessage(err, "Some files could not be imported."));
        }
      }
      if (count > ASSIST_MAX_MEDIA) issues.add(`Only the first ${ASSIST_MAX_MEDIA} files were imported.`);
    });
    if (!imported) return;
    revealAdded.current = populated || !!state.current.reusedRun;
    if (text) onPostTextExtracted?.(text);
    setDraft("");
    setAdding(false);
  }

  async function addFrame() {
    const el = panel.current?.querySelector("video");
    if (!el || !video || el.readyState < 2 || busy) return;
    el.pause();
    setCaptured(undefined);
    try {
      const time = formatTimecode(el.currentTime);
      const file = await captureFrame(el);
      const staged = await add(async (append) => {
        for (const upload of await uploadVideoFrame(file, video.id)) append(asset(upload, video.source));
      });
      if (staged) setCaptured("Frame added · " + time);
    } catch {
      setError("Try pausing the video on a frame first.");
    }
  }

  function cancel() {
    request.current?.abort();
    request.current = null;
    setBusy(false);
    setError("");
    setDraft("");
    setAdding(false);
  }

  const query = adding ? draft : value.link;
  const linkField = (
    <div className="space-y-1.5">
      <FieldLabel label="X, Telegram, TikTok or Facebook post link" htmlFor="assist-source-link" />
      <div className="flex items-center gap-2">
        <Input
          id="assist-source-link"
          ref={linkInput}
          type="url"
          icon={<Link2 size={15} />}
          placeholder="Paste a link"
          disabled={busy}
          maxLength={SOURCE_URL_MAX_LEN}
          value={query}
          onChange={(e) => {
            setError("");
            if (adding) setDraft(e.target.value);
            else set({ ...value, link: e.target.value });
          }}
          onKeyDown={(e) => {
            if (e.key !== "Enter") return;
            e.preventDefault();
            if (!busy && query.trim()) void importPost(query);
          }}
        />
        <Button
          action="import"
          className="shrink-0"
          variant="secondary"
          disabled={!query.trim() || busy}
          onClick={() => void importPost(query)}
        >
          {busy ? "Importing…" : "Import"}
        </Button>
      </div>
    </div>
  );
  function gallery(photos: Extract<Asset, { kind: "image" }>[]) {
    return (
      photos.length > 0 && (
        <div className="min-w-0 space-y-2.5">
          <h3 className="text-sm font-medium text-neutral-100">
            {photos.length} {pluralNoun(photos.length, "photo")}
          </h3>
          <div
            className={cn(
              "grid gap-2",
              video
                ? "grid-cols-3 @min-[450px]:grid-cols-5 @min-[700px]:grid-cols-7"
                : photos.length === 1
                  ? "grid-cols-1"
                  : "grid-cols-2 sm:grid-cols-3",
            )}
          >
            {photos.map((item) => (
              <FileManager
                key={item.id}
                accept="image/*"
                addLabel=""
                item={{
                  key: item.id,
                  content: (
                    /* eslint-disable-next-line @next/next/no-img-element */
                    <img
                      src={item.src}
                      alt={item.name}
                      className={cn(
                        "size-full",
                        !video && photos.length === 1 ? "object-contain" : "object-cover",
                      )}
                    />
                  ),
                  viewContent: (
                    <MediaLightboxBody source={{ src: item.src, kind: "image" }} alt={item.name} />
                  ),
                  viewLabel: "View " + item.name,
                  removeLabel: "Remove " + item.name,
                  onRemove: () => remove(item),
                }}
              />
            ))}
          </div>
        </div>
      )
    );
  }
  const reusedItem = reusedRun && (
    <div className="space-y-3">
      <Item
        variant="list"
        kind="assist"
        title={reusedRun.label}
        media={reusedRun.videoUrl ? undefined : { file: reusedRun.preview }}
        extra={[
          reusedRun.mediaCount > 1
            ? `Reusing ${reusedRun.mediaCount} media files from previous run`
            : "Reusing media from previous run",
        ]}
        badge={<Pill tone="accent">Ready</Pill>}
        actions={
          <div className="flex shrink-0 items-center gap-1.5">
            <Button
              action="add"
              variant="secondary"
              disabled={busy || !capacity}
              className="shrink-0"
              onClick={() => {
                setError("");
                panel.current?.querySelector("video")?.pause();
                setAdding(true);
              }}
            >
              Add source
            </Button>
            <RemoveButton label="Use different media" onClick={() => set(emptyAssistSource(value.link))} />
          </div>
        }
      />
      {!capacity && (
        <p className="text-xs text-neutral-400">File limit reached ({ASSIST_MAX_MEDIA}).</p>
      )}
      {reusedRun.videoUrl && (
        <AssistClipPreview
          key={reusedRun.runId}
          src={reusedRun.videoUrl}
          status={reusedRun.status}
          detectionError={reusedRun.detectionError}
          shots={reusedRun.shots}
          choice={{ duration: reusedRun.duration, ranges: reusedRun.ranges }}
          label={
            <span role="status" className="min-w-0 truncate text-xs text-neutral-400">
              {reusedRun.duration > 0 ? formatTimecode(reusedRun.duration) : "Video"}
            </span>
          }
          onDuration={(duration) => {
            if (!reusedRun.duration && duration > 0) {
              set({
                ...state.current,
                reusedRun: {
                  ...reusedRun,
                  duration,
                  ...(reusedRun.status === "failed" &&
                  !reusedRun.ranges.length &&
                  duration <= ASSIST_MAX_VIDEO_DURATION_S
                    ? { ranges: [[0, duration]] }
                    : {}),
                },
              });
            }
          }}
          onPlaybackError={(unplayable) => {
            if (Boolean(reusedRun.unplayable) !== unplayable) {
              set({
                ...state.current,
                reusedRun: { ...reusedRun, unplayable },
              });
            }
          }}
          onRemove={() => set(emptyAssistSource(value.link))}
          onRetry={() =>
            set({
              ...state.current,
              reusedRun: { ...reusedRun, status: "loading", detectionError: undefined },
            })
          }
          onChange={(clip) =>
            set({
              ...state.current,
              reusedRun: { ...reusedRun, duration: clip.duration, ranges: clip.ranges },
            })
          }
        />
      )}
      {reusedRun.videoUrl && videoLimitError(reusedRun) && (
        <FieldError alert>{videoLimitError(reusedRun)}</FieldError>
      )}
    </div>
  );

  const player = !reusedHasVideo && video && (
    <AssistClipPreview
      key={video.id}
      src={video.src}
      status={video.status}
      detectionError={video.detectionError}
      onDuration={(duration) => {
        if (!video.duration && duration > 0)
          updateVideo({
            duration,
            ...(video.status === "failed" && duration <= ASSIST_MAX_VIDEO_DURATION_S
              ? { ranges: [[0, duration]] }
              : {}),
          });
      }}
      onPlaybackError={(unplayable) => {
        if (Boolean(video.unplayable) !== unplayable) updateVideo({ unplayable });
      }}
      shots={video.shots}
      choice={video}
      label={
        <span role="status" className="min-w-0 truncate text-xs text-neutral-400">
          {captured ?? formatTimecode(video.duration) + (videos.length === 1 ? " · " + video.name : "")}
        </span>
      }
      onCaptureFrame={capacity && !busy ? () => void addFrame() : undefined}
      onRemove={() => remove(video)}
      onRetry={() => updateVideo({ status: "loading", ranges: [], detectionError: undefined })}
      onChange={(clip) => updateVideo({ ranges: clip.ranges })}
    />
  );

  const groupOffset = reusedRun ? 1 : 0;
  const totalSources = groups.length + groupOffset;
  const addedGroups = groups.map(({ link, items }, i) => {
    const num = i + 1 + groupOffset;
    const isFirst = !reusedRun && i === 0;
    return (
      <section
        key={link}
        ref={i === groups.length - 1 ? lastGroup : undefined}
        className={cn(
          "min-w-0 space-y-4 scroll-mb-8",
          (i > 0 || !!reusedRun) && "border-t border-neutral-700 pt-4",
        )}
        aria-label={"Source " + num}
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-neutral-800 pb-3">
          <DetailRow
            compact
            align="center"
            className="min-w-0 flex-1 justify-start gap-x-3 text-sm"
            label={totalSources > 1 ? "Source " + num : "Link"}
          >
            <div className="flex min-w-0 items-center gap-1">
              <SourceLabel url={link} variant="link" className="text-sm" />
              <RemoveButton
                disabled={busy}
                label={"Remove source " + num}
                onClick={() => remove(...items)}
              />
            </div>
          </DetailRow>
          {isFirst && (
            <Button
              action="add"
              variant="secondary"
              disabled={busy || !capacity}
              className="shrink-0"
              onClick={() => {
                setError("");
                panel.current?.querySelector("video")?.pause();
                setAdding(true);
              }}
            >
              Add source
            </Button>
          )}
        </div>
        {isFirst && !capacity && (
          <p className="text-xs text-neutral-400">File limit reached ({ASSIST_MAX_MEDIA}).</p>
        )}
        {!reusedHasVideo &&
          video?.source !== link &&
          items
            .filter((item) => item.kind === "video")
            .map((item) => (
              <div key={item.id} className="flex items-center gap-2">
                <span className="min-w-0 flex-1 truncate text-sm text-neutral-300">
                  {item.name} · Not included
                </span>
                <Button
                  variant="secondary"
                  action="accept"
                  onClick={() => set({ ...value, current: item.id })}
                >
                  Use video
                </Button>
                <RemoveButton label={"Remove " + item.name} onClick={() => remove(item)} />
              </div>
            ))}
        {!reusedHasVideo && videos.length > 1 && video.source === link && (
          <div className="flex flex-wrap items-center gap-2">
            <FieldLabel label="Video to analyze" htmlFor="active-video" />
            <div className="min-w-0 max-w-full sm:w-72">
              <Select
                id="active-video"
                value={video.id}
                aria-label="Video to analyze"
                onChange={(e) => {
                  setError("");
                  set({ ...value, current: e.target.value });
                }}
              >
                {videos.map((v, idx) => (
                  <option key={v.id} value={v.id}>
                    Video {idx + 1} of {videos.length} · {v.name}
                  </option>
                ))}
              </Select>
            </div>
          </div>
        )}
        {!reusedHasVideo && video?.source === link && player}
        {!reusedHasVideo && video && video.source === link && videoLimitError(video) && (
          <FieldError alert>{videoLimitError(video)}</FieldError>
        )}
        {gallery(photos.filter((photo) => photo.source === link))}
      </section>
    );
  });

  return (
    <section>
      <SectionEyebrow title={totalSources > 1 ? "Sources" : "Source"} concept="assist_source" />
      <div ref={panel}>
        <Card dense className="@container min-w-0">
          {reusedRun ? (
            <div className="min-w-0 space-y-4">
              {reusedItem}
              {addedGroups}
            </div>
          ) : !populated ? (
            linkField
          ) : (
            addedGroups
          )}
          {!adding && <FieldError alert>{error}</FieldError>}
          {busy && !adding && (populated || !!reusedRun) && (
            <p className="flex items-center gap-2 text-xs text-neutral-300" role="status">
              <Loader2 size={14} className="animate-spin" />
              Importing…
            </p>
          )}
        </Card>
        {adding && (
          <Dialog title="Add source" onClose={cancel}>
            {linkField}
            <FieldError alert>{error}</FieldError>
          </Dialog>
        )}
      </div>
    </section>
  );
}
