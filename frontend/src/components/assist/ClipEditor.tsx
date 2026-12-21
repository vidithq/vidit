"use client";
import { useEffect, useRef, useState, useId } from "react";
import { ChevronLeft, ChevronRight, ZoomIn, ZoomOut } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { FieldError } from "@/components/ui/ErrorNotice";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { Input } from "@/components/ui/Input";
import { RemoveButton } from "@/components/ui/RemoveButton";
import { VideoPlayer } from "@/components/ui/VideoPlayer";
import { ASSIST_MAX_CLIP_RANGES } from "@/lib/api-constants";
import { formatShotTimecode } from "@/lib/assist";
import { cn } from "@/lib/cn";

export type Range = [number, number];
function clock(value: number) {
  const ms = Math.round(value * 1000);
  const fraction = String(ms % 1000)
    .padStart(3, "0")
    .replace(/0{1,2}$/, "");
  return formatShotTimecode(Math.floor(ms / 1000)) + "." + fraction;
}

function seconds(text: string) {
  const match = /^(?:(\d+):)?(\d{1,3}(?:[.,]\d{1,3})?)$/.exec(text.trim());
  if (!match) return NaN;
  const sec = Number(match[2].replace(",", "."));
  return match[1] && sec >= 60 ? NaN : Number(match[1] ?? 0) * 60 + sec;
}

export function describeClip([a, b]: Range) {
  return clock(a) + " – " + clock(b);
}

function focusRange([a, b]: Range, duration: number): Range {
  const width = Math.min(duration, Math.max(4, (b - a) * 2));
  const left = Math.max(0, Math.min(duration - width, (a + b - width) / 2));
  return [left, left + width];
}

// Shot boundaries are rounded to milliseconds. Seek just inside the selected shot.
export const INSIDE = 0.001;

// Decode the visible timeline lazily, without seeking the analyst's player.
function Timeline({ src, lo, hi }: { src: string; lo: number; hi: number }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    const video = document.createElement("video");
    video.muted = true;
    video.preload = "metadata";
    let i = 0;
    const count = canvas.clientWidth < 450 ? 5 : 10;
    const width = canvas.width / count;
    function seek() {
      video.currentTime = lo + ((hi - lo) * (i + 0.5)) / count;
    }
    video.onloadedmetadata = seek;
    video.onseeked = () => {
      ctx.drawImage(video, i * width, 0, width, canvas.height);
      if (++i < count) seek();
    };
    video.src = src;
    return () => {
      video.onloadedmetadata = video.onseeked = null;
      video.removeAttribute("src");
      video.load();
    };
  }, [src, lo, hi]);
  return <canvas aria-hidden ref={ref} width={1200} height={100} className="h-full w-full" />;
}

export function ClipEditor({
  src,
  duration,
  initial,
  onApply,
  at,
}: {
  src: string;
  duration: number;
  initial: Range[];
  at: number;
  onApply: (ranges: Range[], index: number) => void;
}) {
  const id = useId();
  const player = useRef<HTMLDivElement>(null);
  const track = useRef<HTMLDivElement>(null);
  const drag = useRef<{ index: number; x: number; time: number } | null>(null);
  const first = Math.max(
    0,
    initial.findIndex(([a, b]) => a <= at && at < b),
  );
  const from = Math.max(initial[first][0] + INSIDE, at < initial[first][1] ? at : 0);
  const [videoSrc] = useState(() => src + "#t=" + from);
  const [clips, setClips] = useState(() => initial.map((pair) => pair.map(clock)));
  const [active, setActive] = useState(first);
  const values = clips[active];
  const [bounds, setBounds] = useState(() => focusRange(initial[first], duration));
  const [playing, setPlaying] = useState(false);
  const [position, setPosition] = useState(from);
  const [start, end] = values.map(seconds);
  const previous = active === 0 ? 0 : seconds(clips[active - 1][1]);
  const next = active === clips.length - 1 ? duration : seconds(clips[active + 1][0]);
  const valid = start >= previous && end <= next && Math.round((end - start) * 1000) >= 50;
  const [lo, hi] = bounds;
  const span = hi - lo;
  const pct = (t: number) => Math.min(100, Math.max(0, ((t - lo) * 100) / span)) + "%";
  const video = () => player.current?.querySelector("video");

  function seek(t: number, index?: number) {
    const el = video();
    if (el) {
      el.pause();
      const offset = index === 0 ? INSIDE : index === 1 ? -INSIDE : 0;
      el.currentTime = Math.min(duration, Math.max(0, t + offset));
    }
    setPlaying(false);
    setPosition(t);
  }

  function update(index: number, value: string) {
    const t = seconds(value);
    setClips((old) =>
      old.map((clip, n) => (n === active ? clip.map((v, i) => (i === index ? value : v)) : clip)),
    );
    if (t >= 0 && t <= duration) {
      if (t < lo - 0.001 || t > hi + 0.001) setBounds([0, duration]);
      seek(t, index);
    } else {
      video()?.pause();
    }
  }

  function move(index: number, t: number) {
    const min = index === 0 ? Math.max(lo, previous) : start + 0.05;
    const max = index === 0 ? end - 0.05 : Math.min(hi, next);
    if (t <= min) return update(index, clock(min));
    if (t >= max) return update(index, clock(max));
    const time = Math.min(max, Math.max(min, Math.round(t * 10) / 10));
    update(index, clock(time));
  }

  function visit(index: number) {
    const [a, b] = clips[index].map(seconds);
    setActive(index);
    setBounds(focusRange([a, b], duration));
    seek(a, 0);
  }

  useEffect(() => {
    const el = player.current?.querySelector("video");
    if (!playing || !el) return;
    let frame = 0;
    const tick = () => {
      if (el.currentTime >= end - INSIDE) {
        if (active + 1 < clips.length) {
          const [a, b] = clips[active + 1].map(seconds);
          setActive(active + 1);
          setBounds(focusRange([a, b], duration));
          el.currentTime = a + INSIDE;
        } else {
          el.pause();
          el.currentTime = end - INSIDE;
          setPlaying(false);
        }
      } else {
        frame = requestAnimationFrame(tick);
      }
      setPosition(el.currentTime);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, end, active, clips, duration]);

  function changeClips(list: string[][], index: number) {
    const a = seconds(list[index][0]);
    setClips(list);
    setActive(index);
    setBounds([0, duration]);
    seek(a, 0);
  }
  const slots = Array.from({ length: clips.length + 1 }, (_, i) => ({
    index: i,
    left: i ? seconds(clips[i - 1][1]) : 0,
    right: i === clips.length ? duration : seconds(clips[i][0]),
  })).filter((slot) => slot.right - slot.left > 0.15);
  const gap =
    slots.find((s) => s.left < position && position < s.right) ??
    slots.find((s) => s.index === active + 1) ??
    slots.at(-1);
  function addClip() {
    const nextClips = [...clips];
    if (gap) {
      const left = gap.left;
      const right = gap.right;
      const start = position > left && position < right - 0.1 ? position : left + (right - left) * 0.1;
      nextClips.splice(gap.index, 0, [clock(start), clock(Math.min(right, start + 5))]);
      changeClips(nextClips, gap.index);
    } else {
      const split = position > start + 0.05 && position < end - 0.05 ? position : (start + end) / 2;
      nextClips.splice(active, 1, [clock(start), clock(split)], [clock(split), clock(end)]);
      changeClips(nextClips, active + 1);
    }
  }

  const focused = focusRange([start, end], duration);
  const zoomed = lo > 0 || hi < duration;
  return (
    <div className="space-y-3">
      <div
        ref={player}
        className="aspect-video max-h-[42dvh] w-full overflow-hidden rounded-md bg-black [&_media-controller:not(:fullscreen)_media-time-range]:hidden [&_media-time-display]:mr-auto"
        onPlayCapture={(event) => {
          const el = event.target;
          if (!(el instanceof HTMLVideoElement)) return;
          if (!valid) return el.pause();
          if (el.currentTime >= end - INSIDE && active === clips.length - 1) {
            const [a, b] = clips[0].map(seconds);
            setActive(0);
            setBounds(focusRange([a, b], duration));
            el.currentTime = a + INSIDE;
          } else if (el.currentTime < start || el.currentTime >= end - INSIDE) {
            el.currentTime = start + INSIDE;
          }
          setPlaying(true);
        }}
        onPauseCapture={() => setPlaying(false)}
      >
        <VideoPlayer muted src={videoSrc} source={{ src }} title="Source video" />
      </div>
      <div className="space-y-1">
        <div className="flex items-center gap-1">
          {clips.length > 1 && (
            <div className="flex items-center gap-1">
              <Button
                icon
                variant="ghost"
                aria-label="Previous clip"
                disabled={!valid || active === 0}
                onClick={() => visit(active - 1)}
              >
                <ChevronLeft size={16} />
              </Button>
              <span className="whitespace-nowrap text-xs tabular-nums text-neutral-300">
                Clip {active + 1} of {clips.length}
              </span>
              <Button
                icon
                variant="ghost"
                aria-label="Next clip"
                disabled={!valid || active + 1 === clips.length}
                onClick={() => visit(active + 1)}
              >
                <ChevronRight size={16} />
              </Button>
            </div>
          )}
          <div className="ml-auto flex items-center gap-1">
            <Button
              icon
              variant="ghost"
              aria-label="Show full timeline"
              disabled={!zoomed}
              onClick={() => setBounds([0, duration])}
            >
              <ZoomOut size={16} />
            </Button>
            <Button
              icon
              variant="ghost"
              aria-label="Zoom to clip"
              disabled={!valid || focused[1] - focused[0] >= span - 0.01}
              onClick={() => setBounds(focused)}
            >
              <ZoomIn size={16} />
            </Button>
          </div>
        </div>
        <div className="px-6 sm:px-5">
          <div
            ref={track}
            role="group"
            aria-label="Clip timeline"
            className="relative h-14 touch-none select-none"
            onPointerMove={(event) => {
              const d = drag.current;
              if (!d || !event.currentTarget.hasPointerCapture(event.pointerId)) return;
              move(
                d.index,
                d.time + ((event.clientX - d.x) * span) / event.currentTarget.getBoundingClientRect().width,
              );
            }}
            onPointerUp={() => {
              drag.current = null;
            }}
            onPointerCancel={() => {
              drag.current = null;
            }}
            onLostPointerCapture={() => {
              drag.current = null;
            }}
            onPointerDown={(event) => {
              if (drag.current || !valid) return;
              const box = event.currentTarget.getBoundingClientRect();
              seek(lo + ((event.clientX - box.left) * span) / box.width);
            }}
          >
            <div className="absolute inset-y-0 -inset-x-5 overflow-hidden rounded-md bg-neutral-800">
              <div className="absolute inset-y-0 inset-x-5 flex bg-neutral-600">
                <Timeline src={src} lo={lo} hi={hi} />
              </div>
            </div>
            {valid && (
              <>
                <div className="absolute inset-y-0 left-0 bg-black/65" style={{ width: pct(start) }} />
                <div className="absolute inset-y-0 right-0 bg-black/65" style={{ left: pct(end) }} />
                <div
                  className="absolute inset-y-0 border-y-[3px] border-orange-400"
                  style={{ left: pct(start), width: ((end - start) / span) * 100 + "%" }}
                />
                {clips.map((pair, n) => {
                  const [a, b] = pair.map(seconds);
                  if (n === active || b <= lo || a >= hi) return null;
                  return (
                    <button
                      key={n}
                      type="button"
                      aria-label={"Edit clip " + (n + 1)}
                      className="absolute inset-y-0 cursor-pointer border-y-2 border-orange-400/80 bg-orange-400/25"
                      onPointerDown={(e) => e.stopPropagation()}
                      onClick={() => visit(n)}
                      style={{
                        left: pct(a),
                        width: (100 * (Math.min(hi, b) - Math.max(lo, a))) / span + "%",
                      }}
                    />
                  );
                })}
                {position >= lo && position <= hi && (
                  <span
                    className="pointer-events-none absolute -inset-y-0.5 w-0.5 bg-white shadow-sm shadow-black"
                    style={{ left: pct(position) }}
                  />
                )}
                {[start, end].map((time, index) => (
                  <div
                    key={index}
                    role="slider"
                    tabIndex={0}
                    aria-label={index === 0 ? "Clip start" : "Clip end"}
                    aria-valuetext={clock(time)}
                    aria-valuenow={time}
                    aria-valuemin={index === 0 ? Math.max(lo, previous) : start}
                    aria-valuemax={index === 0 ? end : Math.min(hi, next)}
                    className={cn(
                      "absolute inset-y-0 flex w-6 cursor-ew-resize items-center justify-center bg-orange-400 text-neutral-950 hover:bg-orange-300 focus-visible:outline-2 focus-visible:outline-white sm:w-5",
                      index === 0 ? "-translate-x-full rounded-l-md" : "rounded-r-md",
                    )}
                    style={{ left: pct(time) }}
                    onPointerDown={(event) => {
                      event.stopPropagation();
                      if (drag.current) return;
                      event.currentTarget.focus({ preventScroll: true });
                      drag.current = { index, x: event.clientX, time };
                      track.current?.setPointerCapture(event.pointerId);
                      seek(time, index);
                    }}
                    onKeyDown={(event) => {
                      const step = event.shiftKey ? 1 : 0.1;
                      const times: Record<string, number> = {
                        ArrowLeft: time - step,
                        ArrowDown: time - step,
                        ArrowRight: time + step,
                        ArrowUp: time + step,
                        Home: lo,
                        End: hi,
                      };
                      if (times[event.key] === undefined) return;
                      event.preventDefault();
                      move(index, times[event.key]);
                    }}
                  >
                    {index === 0 ? (
                      <ChevronLeft size={17} strokeWidth={3} />
                    ) : (
                      <ChevronRight size={17} strokeWidth={3} />
                    )}
                  </div>
                ))}
              </>
            )}
          </div>
          <div className="relative mt-1 h-4 text-[11px] tabular-nums text-neutral-400" aria-hidden>
            {[0, 1, 2, 3, 4].map((i) => (
              <span
                key={i}
                className={cn("absolute -translate-x-1/2", i % 2 && "max-sm:hidden")}
                style={{ left: i * 25 + "%" }}
              >
                {formatShotTimecode(lo + (i * span) / 4)}
              </span>
            ))}
          </div>
        </div>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <div className="grid min-w-0 grid-cols-2 gap-3 max-sm:w-full sm:w-60">
          {["Start", "End"].map((label, index) => (
            <div key={label} className="min-w-0 space-y-1">
              <FieldLabel label={label} htmlFor={id + index} />
              <Input
                id={id + index}
                value={values[index]}
                className="min-w-0 px-2 py-1.5 tabular-nums"
                onFocus={(event) => event.target.select()}
                onChange={(event) => update(index, event.target.value)}
                onBlur={() => {
                  const t = seconds(values[index]);
                  if (t >= 0 && t <= duration) update(index, clock(t));
                }}
              />
            </div>
          ))}
        </div>
        <div className="flex min-h-9 flex-1 flex-wrap items-center justify-between gap-1">
          <span className="text-sm tabular-nums text-neutral-300">
            {valid ? (end - start).toFixed(1) + " s" : "—"}
          </span>
          {clips.length > 1 && (
            <RemoveButton
              label="Remove clip"
              onClick={() =>
                changeClips(
                  clips.filter((_, n) => n !== active),
                  Math.max(0, active - 1),
                )
              }
            />
          )}
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-neutral-800 pt-3">
        <Button
          action="add"
          variant="ghost"
          className="px-1"
          disabled={!valid || clips.length >= ASSIST_MAX_CLIP_RANGES || (!gap && end - start < 0.15)}
          onClick={addClip}
        >
          {gap ? "Add clip" : "Split clip"}
        </Button>
        <Button
          action="accept"
          disabled={!valid}
          onClick={() =>
            onApply(
              clips.map(([a, b]) => [seconds(a), seconds(b)]),
              active,
            )
          }
        >
          Save clips
        </Button>
      </div>
      {!valid && (
        <FieldError alert>
          Choose at least 0.05 s between {clock(previous)} and {clock(next)}.
        </FieldError>
      )}
    </div>
  );
}
