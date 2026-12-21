"use client";

import { useEffect, useRef, useState, type DragEvent } from "react";
import { Link2, Loader2, Pencil } from "lucide-react";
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
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { SourceLabel } from "@/components/ui/SourceLabel";
import { cn } from "@/lib/cn";
import { sourceItem } from "@/components/items";
import { Item } from "@/components/ui/Item";
import { Pill } from "@/components/ui/Pill";
import { apiFetch, errorMessage } from "@/lib/api";
import {
  ACCEPTED_IMAGE_TYPES,
  ACCEPTED_VIDEO_TYPES,
  ASSIST_MAX_MEDIA,
  ASSIST_MAX_CLIP_RANGES,
  SOURCE_URL_MAX_LEN,
} from "@/lib/api-constants";
import { detectAssistShots, formatShotTimecode, parseViditSourceId } from "@/lib/assist";
import { parseHttp, pluralNoun, safeHostname } from "@/lib/format";
import { importSourceFile, isImportableLink, uploadSourceFile, type SourceDetail } from "@/lib/sources";
import { AssistClipPreview } from "./AssistClipPreview";
import {
  asset,
  captureFrame,
  emptyAssistSource,
  inspect,
  sourceGroups,
  validLink,
  type Asset,
  type Film,
  type AssistSourceValue,
} from "./assistMedia";

const accepted = [...ACCEPTED_IMAGE_TYPES, "image/gif", ...ACCEPTED_VIDEO_TYPES];

async function matchedSource(id: string, signal: AbortSignal): Promise<AssistSourceValue> {
  const detail = await apiFetch<SourceDetail>(`/sources/${encodeURIComponent(id)}`, { signal });
  if (!detail.media && !detail.links.length) throw new Error("This source has no media or link.");
  return {
    link: detail.links[0]?.url ?? "",
    matchedSource: detail,
    items: detail.media?.kind === "video" ? [asset(detail.media)] : [],
  };
}

export function AssistSourceCard({
  value,
  onChange,
  onBusy,
  reviewOpen,
  autoLookupSourceId,
  onPostTextExtracted,
}: {
  value: AssistSourceValue;
  onChange: (next: AssistSourceValue) => void;
  reviewOpen?: boolean;
  onBusy?: (busy: boolean) => void;
  autoLookupSourceId?: string | null;
  onPostTextExtracted?: (text: string) => void;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const linkInput = useRef<HTMLInputElement>(null);
  const state = useRef(value);
  const [dialog, setDialog] = useState<"add" | "files" | "edit" | null>(null);
  const [editing, setEditing] = useState<string>();
  const [pending, setPending] = useState<File[]>([]);
  const [destination, setDestination] = useState("main");
  const targetSource = useRef<string | undefined>(undefined);
  const request = useRef<AbortController | null>(null);
  const revealAdded = useRef(false);
  const lastGroup = useRef<HTMLElement>(null);
  const [saving, setBusy] = useState(false);
  const [lookedUp, setLookedUp] = useState<string>();
  const busy = saving || (!!autoLookupSourceId && autoLookupSourceId !== lookedUp);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState("");
  const [draft, setDraft] = useState("");
  const [captured, setCaptured] = useState<string>();
  const { video, videos, photos } = inspect(value);
  const groups = sourceGroups(value);
  const populated = !!value.items.length || groups.length > 1 || !!value.linkOnly;
  const capacity = ASSIST_MAX_MEDIA - photos.length - Number(!!video);
  const { reusedRun, matchedSource: matched } = value;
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
    if (revealAdded.current && !dialog) {
      revealAdded.current = false;
      lastGroup.current?.scrollIntoView({ block: "nearest" });
    }
  }, [value, dialog]);
  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    if (!autoLookupSourceId) return;
    const controller = new AbortController();
    request.current = controller;
    matchedSource(autoLookupSourceId, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) changeRef.current(result);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(errorMessage(err, "Could not load this Vidit source."));
      })
      .finally(() => {
        if (request.current === controller) {
          request.current = null;
          setLookedUp(autoLookupSourceId);
        }
      });
    return () => controller.abort();
  }, [autoLookupSourceId]);
  useEffect(() => {
    onBusy?.(busy || !!dialog);
    if (dialog === "add" || dialog === "edit" || (dialog === "files" && destination === "new")) {
      linkInput.current?.focus();
    }
  }, [onBusy, busy, dialog, destination]);

  useEffect(() => {
    if (!captured) return;
    const timer = window.setTimeout(() => setCaptured(undefined), 2600);
    return () => window.clearTimeout(timer);
  }, [captured]);

  useEffect(() => {
    if (reviewOpen) panel.current?.querySelector("video")?.pause();
  }, [reviewOpen]);

  const pendingId = video?.status === "loading" ? video.id : null;
  const sourceId = matched?.id;
  useEffect(() => {
    if (!pendingId) return;
    const controller = new AbortController();
    const { signal } = controller;
    function finish(shots: Film["shots"], duration?: number, detectionError?: string) {
      if (signal.aborted) return;
      const current = state.current;
      const items = current.items.map((item): Asset => {
        if (item.id !== pendingId || item.kind !== "video") return item;
        const length = duration || item.duration;
        return {
          ...item,
          duration: length,
          shots,
          detectionError,
          status: detectionError ? "failed" : "ready",
          ranges: item.ranges.length ? item.ranges : shots.length > 1 || !length ? [] : [[0, length]],
        };
      });
      state.current = { ...current, items };
      changeRef.current(state.current);
    }
    void detectAssistShots(sourceId ? { source_id: sourceId } : { upload_id: pendingId }, { signal })
      .then((result) => finish(result.shots ?? [], result.duration_s))
      .catch((err) => finish([], undefined, errorMessage(err, "Shot detection failed.")));
    return () => controller.abort();
  }, [pendingId, sourceId]);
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

  function remove(item: Asset) {
    const current = state.current;
    const items = current.items.filter((other) => other.id !== item.id);
    if (matched) return set(emptyAssistSource());
    setError("");
    set(
      items.length || current.extraLinks?.length
        ? { ...current, items, current: current.current === item.id ? undefined : current.current }
        : emptyAssistSource(current.link),
    );
  }

  function resolveLink(raw: string) {
    const url = validLink(raw);
    if (!url) setError("Enter a valid http:// or https:// URL.");
    return url;
  }

  async function saveLink(raw: string) {
    if (busy) return;
    const id = parseViditSourceId(raw);
    if (id && dialog !== "edit") {
      if (populated) {
        setError("A Vidit source must be used on its own.");
        return;
      }
      const controller = new AbortController();
      request.current = controller;
      setBusy(true);
      try {
        const result = await matchedSource(id, controller.signal);
        if (!controller.signal.aborted) {
          set(result);
          cancel();
        }
      } catch (err) {
        if (!controller.signal.aborted) setError(errorMessage(err, "Could not load this Vidit source."));
      } finally {
        if (request.current === controller) {
          request.current = null;
          setBusy(false);
        }
      }
      return;
    }
    const url = resolveLink(raw);
    if (!url) return;
    if (populated && groups.some((g) => parseHttp(g.link)?.href === url)) {
      setError("This link is already in use.");
      return;
    }
    const current = state.current;
    if (dialog === "edit") {
      set({
        ...current,
        link: editing ? current.link : url,
        extraLinks: current.extraLinks?.map((link) => (link === editing ? url : link)),
        items: current.items.map((item) =>
          item.source === editing
            ? { ...item, source: editing ? url : undefined, imported: false, postedAt: null }
            : item,
        ),
      });
    } else if (isImportableLink(url)) {
      await stage({ url }, populated ? url : undefined, populated ? undefined : url);
      return;
    } else if (populated) {
      revealAdded.current = true;
      set({ ...current, extraLinks: [...(current.extraLinks ?? []), url] });
    } else set({ ...emptyAssistSource(url), linkOnly: true });
    cancel();
  }
  function removeLink(link?: string) {
    if (!link) {
      const [next, ...rest] = value.extraLinks ?? [];
      if (!next) {
        set(emptyAssistSource());
        setError("");
        return;
      }
      set({
        ...value,
        link: next,
        extraLinks: rest,

        items: value.items.map((item) => (item.source === next ? { ...item, source: undefined } : item)),
      });
      setError("");
      return;
    }
    const extraLinks = value.extraLinks?.filter((url) => url !== link);
    set({ ...value, extraLinks });
    setError("");
  }

  function chooseFiles(files: File[], target?: string) {
    if (matched || reusedRun || !files.length || busy || dialog === "edit") return;
    panel.current?.querySelector("video")?.pause();
    setError("");
    if (dialog === "files") {
      setPending((current) => [...current, ...files]);
      return;
    }
    const text = dialog === "add" ? draft.trim() : populated ? "" : value.link.trim();
    const href = parseHttp(text)?.href;
    const existing = href && groups.find((g) => parseHttp(g.link)?.href === href);
    setPending(files);
    setDestination(
      !populated ? "new" : (target ?? (existing ? (existing.source ?? "main") : text ? "new" : "main")),
    );
    setDraft(text);
    setDialog("files");
  }

  function attachPending() {
    if (destination !== "new") {
      void stage(pending, destination === "main" ? undefined : destination);
      return;
    }
    if (!populated && !draft.trim()) {
      void stage(pending, undefined, "");
      return;
    }
    const url = resolveLink(draft);
    if (!url) return;
    const existing = groups.find((g) => parseHttp(g.link)?.href === url);
    void stage(
      pending,
      populated ? (existing ? existing.source : url) : undefined,
      populated ? undefined : url,
    );
  }

  async function stage(input: File[] | { url: string }, source?: string, firstLink?: string) {
    if (busy) return false;
    const controller = new AbortController();
    const { signal } = controller;
    request.current = controller;
    setBusy(true);
    setError("");
    const added: Asset[] = [];
    const issues = new Set<string>();
    let text = "";
    function append(file: Asset) {
      const current = [...state.current.items, ...added];
      if (current.some((item) => item.id === file.id || (file.sha256 && file.sha256 === item.sha256))) {
        issues.add("This file is already attached.");
        return;
      }
      const hasVideo = current.some((item) => item.kind === "video");
      const total = current.filter((item) => item.kind === "image").length + Number(hasVideo);
      if (total >= ASSIST_MAX_MEDIA && (file.kind === "image" || !hasVideo)) {
        issues.add(`Limit of ${ASSIST_MAX_MEDIA} files per run.`);
        return;
      }
      added.push({ ...file, source });
    }
    try {
      if (Array.isArray(input)) {
        for (const file of input) {
          if (signal.aborted) return false;
          try {
            const uploads = await uploadSourceFile(file);
            if (!uploads.length) issues.add("No media uploaded.");
            for (const upload of uploads) append(asset(upload));
          } catch (err) {
            issues.add(errorMessage(err, "Could not upload " + file.name + "."));
          }
        }
      } else {
        const first = await importSourceFile(input.url, 0, true);
        text = first.post_text?.trim() ?? "";
        const count = first.post_media.length;
        for (let i = 0; i < Math.min(count, ASSIST_MAX_MEDIA); i++) {
          if (signal.aborted) return false;
          try {
            const upload = i === 0 ? first : await importSourceFile(input.url, i);
            append(asset(upload, input.url, first.posted_at));
          } catch (err) {
            issues.add(errorMessage(err, "Some files could not be imported."));
          }
        }
        if (count > ASSIST_MAX_MEDIA) issues.add(`Only the first ${ASSIST_MAX_MEDIA} files were imported.`);
      }
      if (signal.aborted || !added.length) return false;
      const current = state.current;
      const links = current.extraLinks ?? [];
      revealAdded.current = !!source && !links.includes(source);
      set({
        ...current,
        link: firstLink ?? current.link,
        linkOnly: false,
        items: [...current.items, ...added],
        extraLinks: source && !links.includes(source) ? [...links, source] : links,
      });
      if (text) onPostTextExtracted?.(text);
      setPending([]);
      setDestination("main");
      setDraft("");
      setDialog(null);
      return true;
    } catch (err) {
      issues.add(errorMessage(err, "Could not import this post. Upload the files instead."));
      return false;
    } finally {
      if (request.current === controller) {
        request.current = null;
        setBusy(false);
        setError([...issues].join(" "));
      }
    }
  }
  function showAdd() {
    setError("");
    setDraft("");
    targetSource.current = undefined;
    const el = panel.current?.querySelector("video");
    el?.pause();
    setDialog("add");
  }
  async function addFrame() {
    const el = panel.current?.querySelector("video");
    if (!el || el.readyState < 2 || busy) return;
    el.pause();
    setCaptured(undefined);
    try {
      const time = formatShotTimecode(el.currentTime);
      const file = await captureFrame(el);
      if (await stage([file], video?.source)) {
        setCaptured("Frame added · " + time);
      }
    } catch {
      setError("Try pausing the video on a frame first.");
    }
  }

  function drop(e: DragEvent) {
    e.preventDefault();
    e.stopPropagation();
    setDragging(false);
    chooseFiles(Array.from(e.dataTransfer.files));
  }
  const cancel = () => {
    request.current?.abort();
    request.current = null;
    setBusy(false);
    setError("");
    setPending([]);
    setDestination("main");
    setDraft("");
    setEditing(undefined);
    setDialog(null);
  };
  const border = dragging ? "border-orange-400 bg-orange-500/10" : "border-neutral-600 bg-neutral-950/30";
  const picker = (target?: string) => (
    <Button
      variant="ghost"
      action="import"
      disabled={busy || (!capacity && !video)}
      aria-label="Upload files"
      className={cn(
        "h-32 w-full flex-col gap-2 rounded-lg border border-dashed text-sm hover:border-orange-400",
        border,
      )}
      onClick={() => {
        targetSource.current = target;
        input.current?.click();
      }}
    >
      Upload files
      <span className="text-xs font-normal text-neutral-400">or drop files here</span>
    </Button>
  );
  const query = dialog ? draft : value.link;
  const importable = isImportableLink(query) || !!parseViditSourceId(query);
  const href = parseHttp(query)?.href;
  const knownLink = populated && href && groups.some((group) => parseHttp(group.link)?.href === href);
  const unchanged = dialog === "edit" && query.trim() === (editing ?? value.link);
  const linkField = (
    <div className="space-y-1.5">
      <FieldLabel
        label={dialog === "files" || dialog === "edit" ? "Source link" : "Post or Vidit source link"}
        htmlFor="assist-source-link"
      />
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
            if (dialog) setDraft(e.target.value);
            else set({ ...value, link: e.target.value });
          }}
          onKeyDown={(e) => {
            if (e.key !== "Enter") return;
            e.preventDefault();
            if (busy || unchanged || !query.trim()) return;
            if (dialog === "files") attachPending();
            else if (!knownLink || dialog === "edit") void saveLink(query);
          }}
        />
        {dialog !== "files" && (dialog === "edit" || (query.trim() && !knownLink)) && (
          <Button
            action={dialog === "edit" ? "accept" : importable ? "import" : "add"}
            className="shrink-0"
            variant="secondary"
            disabled={!query.trim() || busy || unchanged}
            onClick={() => saveLink(query)}
          >
            {dialog === "edit"
              ? "Save link"
              : busy
                ? "Importing…"
                : parseViditSourceId(query)
                  ? "Look up"
                  : importable
                    ? "Import"
                    : "Add link"}
          </Button>
        )}
      </div>
    </div>
  );
  const mediaInput = (
    <div className="space-y-4">
      {linkField}
      {picker()}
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
    <Item
      variant="list"
      kind="assist"
      title={reusedRun.label}
      media={{ file: reusedRun.preview }}
      extra={[
        reusedRun.mediaCount > 1
          ? `Reusing ${reusedRun.mediaCount} media files from previous run`
          : "Reusing media from previous run",
      ]}
      badge={<Pill tone="accent">Ready</Pill>}
      actions={
        <RemoveButton label="Use different media" onClick={() => set(emptyAssistSource(value.link))} />
      }
    />
  );

  const player = video && (
    <AssistClipPreview
      key={video.id}
      src={video.src}
      status={video.status}
      detectionError={video.detectionError}
      onDuration={(duration) => {
        if (!video.duration && duration > 0)
          updateVideo({ duration, ...(video.status === "failed" ? { ranges: [[0, duration]] } : {}) });
      }}
      shots={video.shots}
      choice={video}
      label={
        <span role="status" className="min-w-0 truncate text-xs text-neutral-400">
          {captured ?? formatShotTimecode(video.duration) + (videos.length === 1 ? " · " + video.name : "")}
        </span>
      }
      onCaptureFrame={!matched && capacity && !busy ? () => void addFrame() : undefined}
      onRemove={() => remove(video)}
      onRetry={() => updateVideo({ status: "loading", ranges: [], detectionError: undefined })}
      onChange={(clip) => updateVideo({ ranges: clip.ranges })}
    />
  );
  return (
    <section>
      <SectionEyebrow title={groups.length > 1 ? "Sources" : "Source"} />
      <div
        ref={panel}
        onDragOver={(e) => {
          if (e.dataTransfer.types.includes("Files")) {
            e.preventDefault();
            setDragging(true);
          }
        }}
        onDragLeave={(e) => {
          if (!(e.relatedTarget instanceof Node) || !e.currentTarget.contains(e.relatedTarget))
            setDragging(false);
        }}
        onDrop={drop}
        onPaste={(e) => {
          if (e.clipboardData.files.length) {
            e.preventDefault();
            chooseFiles(Array.from(e.clipboardData.files));
          }
        }}
      >
        <input
          hidden
          ref={input}
          type="file"
          multiple
          accept={accepted.join(",")}
          aria-label="Media files"
          onChange={(e) => {
            const files = Array.from(e.target.files ?? []);
            e.target.value = "";
            chooseFiles(files, targetSource.current);
            targetSource.current = undefined;
          }}
        />
        <Card dense className={cn("@container min-w-0", dragging && "border-orange-400")}>
          {reusedRun ? (
            reusedItem
          ) : matched ? (
            <>
              <Item
                variant="list"
                newTab
                {...sourceItem(matched)}
                actions={
                  <RemoveButton label="Clear matched source" onClick={() => set(emptyAssistSource())} />
                }
              />
              {player}
            </>
          ) : !populated ? (
            dialog ? (
              picker()
            ) : (
              mediaInput
            )
          ) : (
            groups.map(({ source, link, items }, i) => (
              <section
                key={i}
                ref={i === groups.length - 1 ? lastGroup : undefined}
                className={cn("min-w-0 space-y-4 scroll-mb-8", source && "border-t border-neutral-700 pt-4")}
                aria-label={"Source " + (i + 1)}
                onDrop={(e) => {
                  if (!source || dialog) return;
                  e.preventDefault();
                  e.stopPropagation();
                  setDragging(false);
                  chooseFiles(Array.from(e.dataTransfer.files), source);
                }}
                onPaste={(e) => {
                  if (!source || dialog || !e.clipboardData.files.length) return;
                  e.preventDefault();
                  e.stopPropagation();
                  chooseFiles(Array.from(e.clipboardData.files), source);
                }}
              >
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-neutral-800 pb-3">
                  <DetailRow
                    compact
                    align="center"
                    className="min-w-0 flex-1 justify-start gap-x-3 text-sm"
                    label={groups.length > 1 ? "Source " + (i + 1) : "Link"}
                  >
                    <div className="flex min-w-0 items-center gap-1">
                      {link && <SourceLabel url={link} variant="link" className="text-sm" />}
                      <Button
                        icon={!!link}
                        variant="ghost"
                        aria-label={
                          !link
                            ? "Add source link"
                            : source
                              ? "Change source " + (i + 1) + " link"
                              : "Change source link"
                        }
                        disabled={busy}
                        onClick={() => {
                          panel.current?.querySelector("video")?.pause();
                          setError("");
                          setEditing(source);
                          setDraft(link);
                          setDialog("edit");
                        }}
                      >
                        {link ? <Pencil size={14} /> : "Add source link"}
                      </Button>
                    </div>
                  </DetailRow>
                  {!source && (
                    <Button
                      action="add"
                      variant="secondary"
                      disabled={busy}
                      className="shrink-0"
                      onClick={showAdd}
                    >
                      Add media
                    </Button>
                  )}
                  {!items.length && (
                    <RemoveButton
                      disabled={busy}
                      label={"Remove source " + (i + 1)}
                      onClick={() => removeLink(source)}
                    />
                  )}
                </div>
                {!items.length && picker(source ?? "main")}
                {!source && !capacity && (
                  <p className="text-xs text-neutral-400">File limit reached ({ASSIST_MAX_MEDIA}).</p>
                )}
                {video?.source !== source &&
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
                {videos.length > 1 && video.source === source && (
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
                        {videos.map((v, i) => (
                          <option key={v.id} value={v.id}>
                            Video {i + 1} of {videos.length} · {v.name}
                          </option>
                        ))}
                      </Select>
                    </div>
                  </div>
                )}
                {video?.source === source && player}
                {video && video.source === source && video.ranges.length > ASSIST_MAX_CLIP_RANGES && (
                  <FieldError alert>
                    Keep up to {ASSIST_MAX_CLIP_RANGES} separate clips. Adjacent shots count as one clip.
                  </FieldError>
                )}
                {gallery(photos.filter((photo) => photo.source === source))}
              </section>
            ))
          )}
          {!dialog && <FieldError alert>{error}</FieldError>}
          {busy && !dialog && populated && (
            <p className="flex items-center gap-2 text-xs text-neutral-300" role="status">
              <Loader2 size={14} className="animate-spin" />
              Uploading…
            </p>
          )}
        </Card>
        {dialog === "add" && (
          <Dialog title="Add media" onClose={cancel}>
            {mediaInput}
            {capacity === 0 && <p className="text-xs text-neutral-400">Remove a photo to add another.</p>}
            <FieldError alert>{error}</FieldError>
          </Dialog>
        )}
        {dialog === "files" && (
          <Dialog title="Attach files" onClose={cancel}>
            <p className="truncate text-sm text-neutral-300" title={pending.map((f) => f.name).join(", ")}>
              {pending.length === 1 ? pending[0].name : pending.length + " files selected"}
            </p>
            {populated &&
              (groups.length === 1 ? (
                <SegmentedControl
                  fullWidth
                  aria-label="Source for these files"
                  value={destination}
                  options={[
                    {
                      value: "main",
                      label: value.link ? (
                        <SourceLabel url={value.link} variant="inline" />
                      ) : (
                        "Current source"
                      ),
                    },
                    { value: "new", label: "New source" },
                  ]}
                  onChange={(option) => {
                    setDestination(option);
                    setError("");
                  }}
                />
              ) : (
                <Select
                  aria-label="Choose source"
                  value={destination}
                  onChange={(e) => {
                    setDestination(e.target.value);
                    setError("");
                  }}
                >
                  {groups.map((group, i) => (
                    <option key={i} value={group.source ?? "main"} title={group.link}>
                      Source {i + 1}
                      {group.link && " · " + safeHostname(group.link)}
                    </option>
                  ))}
                  <option value="new">New source</option>
                </Select>
              ))}
            {destination === "new" && linkField}
            <FieldError alert>{error}</FieldError>
            <div className="flex justify-end">
              <Button
                action="accept"
                disabled={busy || (populated && destination === "new" && !draft.trim())}
                onClick={attachPending}
              >
                {busy ? "Uploading…" : pending.length === 1 ? "Add file" : "Add " + pending.length + " files"}
              </Button>
            </div>
          </Dialog>
        )}
        {dialog === "edit" && (
          <Dialog title={editing || value.link ? "Edit source link" : "Add source link"} onClose={cancel}>
            {linkField}
            <FieldError alert>{error}</FieldError>
            {groups.length === 1 && (
              <Button
                variant="ghost"
                action="remove"
                onClick={() => {
                  set(emptyAssistSource());
                  cancel();
                }}
              >
                Clear source
              </Button>
            )}
          </Dialog>
        )}
      </div>
    </section>
  );
}
