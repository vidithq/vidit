"use client";

import dynamic from "next/dynamic";

import { cn } from "@/lib/cn";
import type { VideoPlayerProps } from "./video/VideoPlayerCore";

// Load media-chrome on demand so image-only surfaces never bundle the video controller.
const VideoPlayerCore = dynamic(() => import("./video/VideoPlayerCore"), {
  ssr: false,
  loading: () => (
    <div className="block h-full w-full bg-neutral-900" aria-hidden="true" />
  ),
});

/**
 * The one video player, for every surface that plays a clip.
 *
 * Dynamically loads the media-chrome player on the client while keeping the
 * container box sized to its frame so layout does not shift on hydration.
 */
export function VideoPlayer({ className, ...props }: VideoPlayerProps) {
  return (
    <div className={cn("relative block h-full w-full", className)}>
      <VideoPlayerCore {...props} />
    </div>
  );
}
