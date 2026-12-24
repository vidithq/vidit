"use client";

import { useEffect, useState } from "react";

import { ClipEditor } from "@/components/assist/ClipEditor";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { FieldError } from "@/components/ui/ErrorNotice";
import { Pill } from "@/components/ui/Pill";
import {
  clipRangesToTuples,
  formatClip,
  tuplesToClipRanges,
  type ClipRange,
} from "@/lib/clips";

function ClipEditorLoader({
  src,
  clips,
  onApply,
}: {
  src: string;
  clips: ClipRange[] | null;
  onApply: (next: ClipRange[] | null) => void;
}) {
  const [duration, setDuration] = useState<number>(0);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const video = document.createElement("video");
    video.preload = "metadata";
    video.muted = true;
    const onLoaded = () => {
      if (Number.isFinite(video.duration) && video.duration > 0) {
        setDuration(Math.round(video.duration * 1000) / 1000);
      } else {
        setFailed(true);
      }
    };
    const onError = () => setFailed(true);
    video.addEventListener("loadedmetadata", onLoaded);
    video.addEventListener("error", onError);
    video.src = src;
    return () => {
      video.removeEventListener("loadedmetadata", onLoaded);
      video.removeEventListener("error", onError);
      video.removeAttribute("src");
      video.load();
    };
  }, [src]);

  if (failed) {
    return <FieldError alert>Cannot read this video to edit clips.</FieldError>;
  }
  if (duration <= 0) {
    return (
      <p className="py-8 text-center text-sm text-neutral-400" role="status">
        Loading video metadata…
      </p>
    );
  }
  const initial = clips && clips.length > 0 ? clipRangesToTuples(clips) : [[0, duration] as [number, number]];
  return (
    <ClipEditor
      src={src}
      duration={duration}
      initial={initial}
      at={clips?.[0]?.start_s ?? 0}
      onApply={(ranges) => onApply(tuplesToClipRanges(ranges, duration))}
    />
  );
}

/** Displays and edits optional cited clips for one video source on an event form. */
export function SourceClipsControl({
  clips,
  videoSrc,
  onChange,
  compact = false,
}: {
  clips: ClipRange[] | null;
  videoSrc: string | null;
  onChange: (clips: ClipRange[] | null) => void;
  compact?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const hasClips = Boolean(clips && clips.length > 0);
  if (!videoSrc && !hasClips) return null;

  return (
    <div className={compact ? "flex flex-wrap items-center justify-end gap-1.5" : "flex flex-wrap items-center gap-1.5"}>
      {hasClips ? (
        clips!.map((clip, i) => (
          <Pill key={`${clip.start_s}-${clip.end_s}-${i}`} tone="neutral" className="tabular-nums">
            {formatClip(clip)}
          </Pill>
        ))
      ) : (
        <span className="text-xs text-neutral-400">Full video</span>
      )}
      {videoSrc && (
        <Button
          variant={compact ? "ghost" : "secondary"}
          action="filter"
          onClick={() => setOpen(true)}
        >
          Edit clips
        </Button>
      )}
      {hasClips && (
        <Button variant="ghost" action="remove" onClick={() => onChange(null)}>
          Clear
        </Button>
      )}
      {open && videoSrc && (
        <Dialog
          title="Edit clips"
          className="w-[min(46rem,calc(100vw-3rem))]"
          onClose={() => setOpen(false)}
        >
          <ClipEditorLoader
            src={videoSrc}
            clips={clips}
            onApply={(next) => {
              onChange(next);
              setOpen(false);
            }}
          />
        </Dialog>
      )}
    </div>
  );
}
