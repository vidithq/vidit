"use client";

import { type ReactNode, useEffect, useRef, useState } from "react";
import { Loader2 } from "lucide-react";

import { ActionIcon, Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { FieldError } from "@/components/ui/ErrorNotice";
import { VideoPlayer } from "@/components/ui/VideoPlayer";
import { ASSIST_MAX_VIDEO_DURATION_S } from "@/lib/api-constants";
import { formatTimecode, formatShotRangeLabel, type AssistShotRead } from "@/lib/assist";
import { cn } from "@/lib/cn";

import { ClipEditor, INSIDE, type Range } from "./ClipEditor";
export interface ClipChoice {
  duration: number;
  ranges: Range[];
}

function durationLabel(ranges: Range[]) {
  const seconds = ranges.reduce((sum, [a, b]) => sum + b - a, 0);
  return seconds < 1 ? seconds.toFixed(1) + " s" : formatTimecode(seconds);
}

function merge(ranges: Range[]) {
  const result: Range[] = [];
  for (const [a, b] of [...ranges].sort(([a], [b]) => a - b)) {
    const prev = result.at(-1);
    if (prev && a <= prev[1]) prev[1] = Math.max(prev[1], b);
    else result.push([a, b]);
  }
  return result;
}

function selectedShots(shots: AssistShotRead[], ranges: Range[]) {
  return shots.filter((s) => ranges.some(([a, b]) => s.start_s < b && s.end_s > a)).map((s) => s.index);
}

function paint(base: Range[], a: number, b: number, add: boolean) {
  if (add) return merge([...base, [a, b]]);
  const kept: Range[] = [];
  for (const [left, right] of base) {
    if (left < a) kept.push([left, Math.min(a, right)]);
    if (right > b) kept.push([Math.max(b, left), right]);
  }
  return kept;
}

type Stroke = { anchor: number; add: boolean; base: Range[]; pointer: number; last: number };

export type Detection = "loading" | "ready" | "failed" | "rejected";

export function AssistClipPreview({
  src,
  shots,
  choice,
  onChange,
  onRetry,
  status,
  detectionError,
  label,
  onDuration,
  onPlaybackError,
  onRemove,
  onCaptureFrame,
}: {
  src: string;
  shots: AssistShotRead[];
  choice: ClipChoice;
  onChange: (choice: ClipChoice) => void;
  onRetry: () => void;
  status: Detection;
  detectionError?: string;
  onDuration: (duration: number) => void;
  onPlaybackError?: (failed: boolean) => void;
  label: ReactNode;
  onRemove: () => void;
  onCaptureFrame?: () => void;
}) {
  const player = useRef<HTMLDivElement>(null);
  const [playing, setPlaying] = useState(false);
  const [failed, setFailed] = useState(false);
  const [now, setNow] = useState(-1);
  const [editAt, setEditAt] = useState(0);
  const video = () => player.current?.querySelector("video");
  const stop = () => {
    video()?.pause();
    setPlaying(false);
  };
  const { duration, ranges } = choice;
  const picked = new Set(selectedShots(shots, ranges));
  const all = ranges.length === 1 && ranges[0][0] === 0 && ranges[0][1] === duration;
  const drag = useRef<Stroke | null>(null);
  const anchor = useRef<number | null>(null);
  const [review, setReview] = useState(false);
  const full: Range[] = [[0, duration]];
  const apply = (next: Range[]) => {
    stop();
    onChange({ duration, ranges: next });
  };
  const select = (stroke: Stroke, i: number) => {
    stroke.last = i;
    const a = shots[Math.min(stroke.anchor, i)].start_s;
    const b = shots[Math.max(stroke.anchor, i)].end_s;
    apply(paint(stroke.base, a, b, stroke.add));
    const el = video();
    if (el) el.currentTime = shots[i].start_s + INSIDE;
  };
  const begin = (i: number, shift: boolean, pointer: number) => {
    const extending = shift && anchor.current !== null;
    const stroke = {
      anchor: extending ? anchor.current! : i,
      add: extending || !picked.has(shots[i].index),
      base: ranges,
      pointer,
      last: i,
    };
    if (!extending) anchor.current = i;
    select(stroke, i);
    return stroke;
  };
  const [videoSrc] = useState(() => src + "#t=" + ((ranges[0]?.[0] ?? 0) + INSIDE));
  const hasShots = shots.length > 1;
  const singleColumn = !hasShots && status !== "loading";
  const columns =
    shots.length === 2
      ? "grid-cols-2"
      : shots.length === 3
        ? "grid-cols-3"
        : shots.length === 4
          ? "grid-cols-2 @min-[500px]:grid-cols-4"
          : shots.length <= 8
            ? "grid-cols-3 @min-[500px]:grid-cols-4"
            : "grid-cols-4 sm:grid-cols-5 @min-[500px]:grid-cols-8";
  const selected = !!ranges.length;
  const summary = all ? "Full video" : ranges.length === 1 ? "1 clip" : ranges.length + " clips";
  const busy = status === "loading";
  function playSelection() {
    const el = video();
    if (!el || !ranges.length) return;
    if (playing) return stop();
    el.currentTime = ranges[0][0] + INSIDE;
    setPlaying(true);
    void el.play().catch(() => setPlaying(false));
  }
  useEffect(() => {
    const el = player.current?.querySelector("video");
    if (!el || !playing) return;
    let n = 0;
    let frame = 0;
    const tick = () => {
      if (el.currentTime >= ranges[n][1] - INSIDE) {
        if (n + 1 === ranges.length) {
          el.pause();
          el.currentTime = ranges[n][1] - INSIDE;
          setPlaying(false);
          return;
        }
        n++;
        el.currentTime = ranges[n][0] + INSIDE;
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, ranges]);

  const marks = ranges.map(
    ([a, b]) => "var(--color-orange-400) " + (100 * a) / duration + "% " + (100 * b) / duration + "%",
  );
  const gradient = ranges.flatMap(([a, b], i) => [
    "rgba(255,255,255,.25) " +
      ((ranges[i - 1]?.[1] ?? 0) * 100) / duration +
      "% " +
      (a * 100) / duration +
      "%",
    marks[i],
  ]);
  if (selected) gradient.push("rgba(255,255,255,.25) " + (ranges.at(-1)![1] * 100) / duration + "% 100%");
  const rejected = status === "rejected";
  const tooLong = duration > ASSIST_MAX_VIDEO_DURATION_S;
  const actions = (
    <div className="flex flex-wrap items-center justify-between gap-1.5">
      <span className="text-xs tabular-nums text-neutral-300" aria-live="polite">
        {busy
          ? ""
          : rejected || tooLong
            ? "Video not supported"
            : selected
              ? summary + " · " + durationLabel(ranges)
              : status === "failed" || !hasShots
                ? "Full video"
                : "No shots selected"}
      </span>
      <div className="flex flex-wrap gap-1">
        {!all && selected && !busy && !rejected && !tooLong && (
          <Button
            action={playing ? "cancel" : "play"}
            variant="ghost"
            disabled={failed}
            onClick={playSelection}
            className="px-2"
          >
            {playing ? "Stop" : "Play selection"}
          </Button>
        )}
        <Button
          variant="secondary"
          action="filter"
          disabled={busy || failed || rejected || tooLong || !duration}
          onClick={() => {
            stop();
            setEditAt(video()?.currentTime ?? 0);
            setReview(true);
          }}
        >
          Edit clips
        </Button>
      </div>
    </div>
  );
  return (
    <div
      className={cn("grid min-w-0 items-start gap-4", !singleColumn && "@min-[640px]:grid-cols-[1.14fr_1fr]")}
    >
      <div className="min-w-0 space-y-2.5">
        <div className="flex min-h-8 items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2">
            <h3 className="shrink-0 text-sm font-medium text-neutral-100">
              {playing ? "Playing selection" : "Original video"}
            </h3>
            {label}
          </div>
          <RemoveButton label="Remove video" onClick={onRemove} />
        </div>
        <div
          ref={player}
          className={cn(
            "aspect-video w-full overflow-hidden rounded-md bg-black",
            singleColumn && "max-h-[48dvh]",
            selected &&
              !all &&
              "[&_media-time-range]:[--media-range-track-background:var(--selected)] [&_media-time-range]:[--media-range-track-height:5px] [&_media-time-range]:[--media-time-range-buffered-color:transparent] [&_media-time-range]:[--media-range-bar-color:transparent]",
          )}
          style={
            { "--selected": "linear-gradient(to right," + gradient.join(",") + ")" } as React.CSSProperties
          }
          onPauseCapture={() => setPlaying(false)}
          onTimeUpdateCapture={(event) => {
            if (event.target instanceof HTMLVideoElement) {
              const time = event.target.currentTime;
              setNow(shots.findIndex((shot) => time >= shot.start_s && time < shot.end_s));
            }
          }}
          onLoadedMetadataCapture={(e) => {
            setFailed(false);
            onPlaybackError?.(false);
            if (
              e.target instanceof HTMLVideoElement &&
              Number.isFinite(e.target.duration) &&
              e.target.duration > 0
            )
              onDuration(Math.round(e.target.duration * 1000) / 1000);
          }}
          onErrorCapture={() => {
            setFailed(true);
            onPlaybackError?.(true);
          }}
          onPointerDownCapture={(e) => {
            if (e.target instanceof Element && e.target.closest("media-time-range")) setPlaying(false);
          }}
          onKeyDownCapture={(e) => {
            if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) setPlaying(false);
          }}
        >
          <VideoPlayer
            src={videoSrc}
            source={{ src }}
            title="Original video"
            onCaptureFrame={onCaptureFrame}
          />
        </div>
        {failed && <FieldError alert>Cannot play this video. Remove it and try another file.</FieldError>}
        {actions}
      </div>
      <div className="@container min-w-0 space-y-2.5">
        {hasShots && !busy ? (
          <>
            <div className="flex min-h-8 items-center justify-between gap-2">
              <h3 className="text-sm font-medium text-neutral-100">
                Select shots{" "}
                <span className="ml-1 text-xs font-normal tabular-nums text-neutral-400">
                  {picked.size}/{shots.length}
                </span>
              </h3>
              <Button
                action={selected ? "remove" : "accept"}
                variant="ghost"
                className="shrink-0 px-1"
                onClick={() => {
                  anchor.current = null;
                  apply(selected ? [] : full);
                }}
              >
                {selected ? "Clear" : "Select all"}
              </Button>
            </div>
            <div
              role="group"
              aria-label="Video shots"
              className={cn(
                "grid touch-pan-y select-none content-start gap-1.5 overflow-y-auto p-0.5",
                "max-h-[22rem] lg:max-h-80",
                columns,
              )}
              onPointerMove={(event) => {
                const stroke = drag.current;
                if (!stroke || stroke.pointer !== event.pointerId) return;
                const tile = document.elementFromPoint(event.clientX, event.clientY)?.closest("[data-shot]");
                if (!tile || !event.currentTarget.contains(tile)) return;
                const i = Number(tile.getAttribute("data-shot"));
                if (i !== stroke.last) select(stroke, i);
              }}
              onPointerUp={() => {
                drag.current = null;
              }}
              onPointerCancel={() => {
                if (drag.current) apply(drag.current.base);
                drag.current = null;
              }}
              onLostPointerCapture={() => {
                drag.current = null;
              }}
            >
              {shots.map((shot, i) => {
                const selected = picked.has(shot.index);
                const time = formatTimecode(shot.start_s);
                return (
                  <button
                    key={shot.index}
                    type="button"
                    aria-pressed={selected}
                    aria-current={now === i ? "time" : undefined}
                    data-shot={i}
                    aria-label={"Shot " + shot.index + ", " + formatShotRangeLabel(shot)}
                    className={cn(
                      "group relative aspect-video min-w-0 cursor-pointer overflow-hidden rounded-md bg-neutral-800 outline-offset-2 focus-visible:outline-2 focus-visible:outline-orange-400",
                      selected && "ring-2 ring-orange-400",
                      now === i && !selected && "ring-2 ring-white/80",
                    )}
                    onPointerDown={(event) => {
                      if (!event.isPrimary || event.button !== 0) return;
                      event.currentTarget.parentElement?.setPointerCapture(event.pointerId);
                      drag.current = begin(i, event.shiftKey, event.pointerId);
                    }}
                    onClick={(event) => {
                      if (!event.detail) begin(i, event.shiftKey, -1);
                    }}
                  >
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img
                      draggable={false}
                      src={shot.thumbnail_url}
                      alt=""
                      className={cn(
                        "pointer-events-none absolute inset-0 size-full object-cover transition-opacity group-hover:opacity-100",
                        picked.size && !selected && "opacity-65",
                      )}
                    />
                    <span className="pointer-events-none absolute inset-x-0 bottom-0 bg-linear-to-t from-black/75 to-transparent px-1.5 pb-1 pt-3 text-left text-[11px] font-medium leading-none tabular-nums text-white">
                      {time}
                    </span>
                    {now === i && (
                      <span className="absolute left-1 top-1 rounded bg-black/60 p-0.5 text-white">
                        <ActionIcon action="play" />
                      </span>
                    )}
                    <span
                      className={cn(
                        "pointer-events-none absolute right-1 top-1 flex size-4 items-center justify-center rounded-full",
                        selected
                          ? "bg-orange-400 text-neutral-950"
                          : "border border-white/80 bg-black/30 opacity-0 group-hover:opacity-100",
                      )}
                    >
                      {selected && <ActionIcon action="accept" />}
                    </span>
                  </button>
                );
              })}
            </div>
          </>
        ) : busy ? (
          <div className="space-y-3" role="status">
            <div className="flex min-h-8 items-center gap-2 text-sm text-neutral-300">
              <Loader2 size={14} className="animate-spin text-orange-400" /> Detecting shots
            </div>
            <div className="grid grid-cols-4 gap-1.5">
              {Array.from({ length: 12 }, (_, i) => (
                <div key={i} className="aspect-video animate-pulse rounded bg-neutral-800" />
              ))}
            </div>
          </div>
        ) : rejected ? (
          <div className="space-y-2 lg:pt-1">
            <FieldError alert>{detectionError || "This video cannot be analyzed."}</FieldError>
            <p className="text-xs text-neutral-400">
              Remove this video or capture a frame instead.
            </p>
          </div>
        ) : (
          <div className="space-y-2 lg:pt-1">
            <h3 className="text-sm font-medium text-neutral-100">
              {status === "failed" ? detectionError || "Shot detection failed" : "No cuts detected"}
            </h3>
            {status === "failed" && !tooLong && (
              <Button variant="ghost" action="retry" onClick={onRetry}>
                Retry detection
              </Button>
            )}
            {!all && duration > 0 && !tooLong && (
              <Button variant="ghost" action="revert" onClick={() => apply(full)}>
                Use full video
              </Button>
            )}
          </div>
        )}
      </div>
      {review && (
        <Dialog
          title="Edit clips"
          className="w-[min(46rem,calc(100vw-3rem))]"
          onClose={() => setReview(false)}
        >
          <ClipEditor
            src={src}
            duration={duration}
            initial={selected ? ranges : full}
            at={editAt}
            onApply={(next, index) => {
              apply(next);
              const el = video();
              if (el) el.currentTime = next[index][0] + INSIDE;
              setReview(false);
            }}
          />
        </Dialog>
      )}
    </div>
  );
}
