"use client";

import { useState, type CSSProperties } from "react";
import {
  MediaController,
  MediaControlBar,
  MediaPlayButton,
  MediaTimeRange,
  MediaTimeDisplay,
  MediaMuteButton,
  MediaVolumeRange,
  MediaFullscreenButton,
} from "media-chrome/react";
import { Camera, Expand } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { MediaDownloadButton, type DownloadSource } from "@/components/ui/MediaDownloadButton";
import { FILE_UNAVAILABLE, TileNotice } from "@/components/ui/TileNotice";
import { cn } from "@/lib/cn";
import { clipTrackGradient, type ClipRange } from "@/lib/clips";
import { posterFrameUrl } from "@/lib/mediaUrls";

export interface VideoPlayerProps {
  src: string;
  /** What the download control saves: a persisted row, or a plain URL. */
  source: DownloadSource;
  /** Accessible name for the player. */
  title?: string;
  /** Optional poster image URL shown before playback starts. */
  poster?: string;
  /** Tighter type on the failure notice. */
  compact?: boolean;
  className?: string;
  /** Tile context: replaces the fullscreen button with an expand control that
   *  opens the shared lightbox. Omit in the lightbox. */
  onExpand?: () => void;
  muted?: boolean;
  clips?: readonly ClipRange[] | null;
  onCaptureFrame?: () => void;
  /** The clip's width over height, once its metadata loads, for a frame sized to the clip. */
  onAspectRatio?: (ratio: number) => void;
}

/**
 * The player's skin. media-chrome renders each control in its own shadow root
 * and exposes the paint as custom properties, so the theme is variables on the
 * host (no specificity fight with Tailwind). Controls are flat so the bar
 * carries the plate. Tooltips are off: a tile is 160 px tall and the controller
 * clips its overflow.
 */
const PLAYER_THEME = {
  "--media-primary-color": "#f5f5f5",
  "--media-background-color": "transparent",
  "--media-control-background": "transparent",
  "--media-control-hover-background": "rgb(255 255 255 / 0.1)",
  "--media-range-track-background": "rgb(255 255 255 / 0.25)",
  "--media-font-family": "inherit",
  "--media-font-weight": "500",
  "--media-font-size": "12px",
  "--media-tooltip-display": "none",
} as CSSProperties;

// Our controls take media-chrome's box: a 24 px icon in 10 px of padding, 44 px
// square, flat. The floating plate of `FLOATING_CONTROL` flattens away here.
const BAR_BUTTON =
  "size-11 shrink-0 rounded-none bg-transparent text-neutral-100 backdrop-blur-none hover:bg-white/10 hover:text-white [&_svg]:size-6";

// Hands the 10 px back to media-chrome's own controls: Tailwind's preflight zeroes
// `padding`, and a document rule outranks a shadow-root `:host` rule. The sliders
// pad inside their shadow root and are unaffected.
const BAR_CONTROL = "px-2.5";

export default function VideoPlayerCore({
  src,
  source,
  title,
  poster,
  compact = false,
  className,
  onExpand,
  muted,
  clips,
  onCaptureFrame,
  onAspectRatio,
}: VideoPlayerProps) {
  // The failed URL, not a flag: comparing to `src` resets the verdict on a swap.
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const [duration, setDuration] = useState(0);

  // A media host can allow playback without allowing canvas frame capture.
  const [playOnlySrc, setPlayOnlySrc] = useState<string | null>(null);
  const capture = playOnlySrc === src ? undefined : onCaptureFrame;
  const clipStart = clips && clips.length > 0 ? clips[0].start_s : null;
  const resolvedSrc =
    clipStart !== null && !src.includes("#")
      ? `${src}#t=${clipStart}`
      : poster
        ? src
        : posterFrameUrl(src);
  const trackGradient =
    clips && clips.length > 0 && duration > 0 ? clipTrackGradient(clips, duration) : undefined;
  const controllerStyle: CSSProperties = trackGradient
    ? ({
        ...PLAYER_THEME,
        "--media-range-track-background": trackGradient,
        "--media-range-track-height": "5px",
        "--media-range-bar-color": "transparent",
      } as CSSProperties)
    : PLAYER_THEME;

  if (failedSrc === src) {
    return (
      <div className={cn("relative block h-full w-full", className)}>
        <TileNotice compact={compact}>{FILE_UNAVAILABLE}</TileNotice>
        {/* No bar, so the download moves to the corner. */}
        <div className="absolute right-2 top-2 z-10">
          <MediaDownloadButton source={source} />
        </div>
      </div>
    );
  }

  return (
    <MediaController
      className={cn("@container block h-full w-full", className)}
      style={controllerStyle}
      autohide="2"
    >
      <video
        slot="media"
        key={`${playOnlySrc === src ? "playback" : "default"}-${clipStart ?? "full"}`}
        crossOrigin={capture ? "anonymous" : undefined}
        src={resolvedSrc}
        poster={poster}
        aria-label={title}
        muted={muted}
        playsInline
        preload="metadata"
        className="h-full w-full object-contain"
        onError={() => (capture ? setPlayOnlySrc(src) : setFailedSrc(src))}
        onLoadedMetadata={(e) => {
          const { videoWidth, videoHeight, duration: mediaDuration } = e.currentTarget;
          if (videoWidth > 0 && videoHeight > 0) onAspectRatio?.(videoWidth / videoHeight);
          if (Number.isFinite(mediaDuration) && mediaDuration > 0) setDuration(mediaDuration);
        }}
        // media-chrome stamps tabindex="-1" on upgrade, which can beat hydration.
        suppressHydrationWarning
      />
      <MediaControlBar className="w-full bg-black/60 backdrop-blur-sm">
        <MediaPlayButton className={BAR_CONTROL} />
        <MediaTimeRange />
        <MediaTimeDisplay showDuration className={BAR_CONTROL} />
        <MediaMuteButton className={BAR_CONTROL} />
        <MediaVolumeRange className="@max-md:hidden" />
        {capture && (
          <Button icon variant="ghost" className={BAR_BUTTON} aria-label="Capture frame" onClick={capture}>
            <Camera size={16} />
          </Button>
        )}
        <MediaDownloadButton source={source} className={cn(BAR_BUTTON, capture && "@max-[360px]:hidden")} />
        {/* One big-view control per context. */}
        {onExpand ? (
          <Button
            icon
            variant="ghost"
            className={BAR_BUTTON}
            aria-label="Expand video"
            title="Expand video"
            onClick={onExpand}
          >
            <Expand size={16} />
          </Button>
        ) : (
          <MediaFullscreenButton className={BAR_CONTROL} />
        )}
      </MediaControlBar>
    </MediaController>
  );
}
