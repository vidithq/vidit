"use client";

import { useCallback, useRef, useState, type PointerEvent, type WheelEvent } from "react";
import Image from "next/image";
import { RotateCcw, ZoomIn, ZoomOut } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { MediaDownloadButton } from "@/components/ui/MediaDownloadButton";
import { Overlay } from "@/components/ui/Overlay";
import { VideoPlayer } from "@/components/ui/VideoPlayer";
import type { ClipRange } from "@/lib/clips";
import { displayUrlsFor } from "@/lib/mediaUrls";
import type { Media } from "@/types";

/**
 * The one media viewer, for every surface that enlarges a picture or plays a
 * clip.
 *
 *   `MediaLightboxBody` the media at viewer size, from a source.
 *   `MediaLightbox`     composes `Overlay` and `MediaLightboxBody`, plus zoom and download controls.
 *
 * A source is a persisted `Media` row or a plain `{src, kind}` shape (a staged
 * object URL, or a proof image from an allowlisted URL).
 */
type LightboxSource =
  | Media
  | { src: string; kind: "image" | "video"; filename?: string };

interface ResolvedSource {
  src: string;
  isVideo: boolean;
  media: Media | null;
  filename?: string;
}

const MIN_ZOOM = 1;
const MAX_ZOOM = 4;
const ZOOM_STEP = 0.6;
const CLICK_TOGGLE_ZOOM = 2.2;

function resolveSource(source: LightboxSource): ResolvedSource {
  if ("storage_url" in source) {
    const isVideo = source.kind !== "image";
    return {
      // `hero` (max-dim 1280) avoids the original's payload. Videos have no
      // derivatives.
      src: isVideo ? source.storage_url : displayUrlsFor(source).hero,
      isVideo,
      media: source,
      filename: source.original_filename ?? undefined,
    };
  }
  return {
    src: source.src,
    isVideo: source.kind === "video",
    media: null,
    filename: source.filename,
  };
}

// A plain image caps directly; a next/image `fill` and the player need a sized
// parent, so they take the box form.
const MEDIA_CAP = "max-h-[80dvh] max-w-[85vw]";
const MEDIA_FRAME = "relative h-[80dvh] w-[85vw] max-w-4xl";

/**
 * One media at viewer size. A clip plays in the shared `VideoPlayer` (which
 * carries its own download, so `MediaLightbox` adds a corner one for images
 * only).
 *
 * A persisted `Media` image goes through `next/image`. The plain `{src}` shape
 * does not: object-URL bytes cannot round-trip the optimiser, and a proof image
 * has unknown dimensions.
 */
export function MediaLightboxBody({
  source,
  alt = "",
  clips,
  zoom = 1,
  offset = { x: 0, y: 0 },
  onZoomChange,
  onOffsetChange,
}: {
  source: LightboxSource;
  alt?: string;
  clips?: readonly ClipRange[] | null;
  zoom?: number;
  offset?: { x: number; y: number };
  onZoomChange?: (next: number) => void;
  onOffsetChange?: (next: { x: number; y: number }) => void;
}) {
  const { src, isVideo, media, filename } = resolveSource(source);
  const dragRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    origX: number;
    origY: number;
    moved: boolean;
  } | null>(null);
  const [dragging, setDragging] = useState(false);

  const interactiveZoom = onZoomChange !== undefined && onOffsetChange !== undefined;

  const handleWheel = useCallback(
    (e: WheelEvent<HTMLDivElement>) => {
      if (!interactiveZoom) return;
      e.preventDefault();
      const delta = e.deltaY < 0 ? 0.35 : -0.35;
      const next = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Number((zoom + delta).toFixed(2))));
      onZoomChange(next);
      if (next <= MIN_ZOOM) onOffsetChange({ x: 0, y: 0 });
    },
    [interactiveZoom, zoom, onZoomChange, onOffsetChange],
  );

  const handlePointerDown = useCallback(
    (e: PointerEvent<HTMLDivElement>) => {
      if (!interactiveZoom || e.button !== 0) return;
      dragRef.current = {
        pointerId: e.pointerId,
        startX: e.clientX,
        startY: e.clientY,
        origX: offset.x,
        origY: offset.y,
        moved: false,
      };
      if (zoom > MIN_ZOOM) {
        e.currentTarget.setPointerCapture(e.pointerId);
        setDragging(true);
      }
    },
    [interactiveZoom, offset.x, offset.y, zoom],
  );

  const handlePointerMove = useCallback(
    (e: PointerEvent<HTMLDivElement>) => {
      const drag = dragRef.current;
      if (!interactiveZoom || !drag || drag.pointerId !== e.pointerId || zoom <= MIN_ZOOM) return;
      const dx = e.clientX - drag.startX;
      const dy = e.clientY - drag.startY;
      if (Math.hypot(dx, dy) > 4) drag.moved = true;
      onOffsetChange({ x: drag.origX + dx, y: drag.origY + dy });
    },
    [interactiveZoom, zoom, onOffsetChange],
  );

  const handlePointerUp = useCallback(
    (e: PointerEvent<HTMLDivElement>) => {
      const drag = dragRef.current;
      dragRef.current = null;
      setDragging(false);
      if (!interactiveZoom || !drag || drag.pointerId !== e.pointerId) return;
      if (!drag.moved) {
        if (zoom > MIN_ZOOM) {
          onZoomChange(MIN_ZOOM);
          onOffsetChange({ x: 0, y: 0 });
        } else {
          onZoomChange(CLICK_TOGGLE_ZOOM);
        }
      }
    },
    [interactiveZoom, zoom, onZoomChange, onOffsetChange],
  );

  if (isVideo) {
    return (
      <VideoPlayer
        src={src}
        source={media ?? { src, filename }}
        title={alt || filename}
        clips={clips}
        className={MEDIA_FRAME}
      />
    );
  }

  const transformStyle =
    zoom > MIN_ZOOM || offset.x !== 0 || offset.y !== 0
      ? {
          transform: `translate3d(${offset.x}px, ${offset.y}px, 0) scale(${zoom})`,
          transition: dragging ? "none" : "transform 140ms ease-out",
        }
      : { transition: "transform 140ms ease-out" };

  const cursorClass = interactiveZoom
    ? zoom > MIN_ZOOM
      ? dragging
        ? "cursor-grabbing"
        : "cursor-grab"
      : "cursor-zoom-in"
    : "";

  const content = media ? (
    <div className={MEDIA_FRAME}>
      <Image src={src} alt={alt} fill sizes="90vw" className="object-contain select-none" draggable={false} />
    </div>
  ) : (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={src}
      alt={alt}
      draggable={false}
      className={`${MEDIA_CAP} object-contain select-none`}
    />
  );

  if (!interactiveZoom) return content;

  return (
    <div
      onWheel={handleWheel}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerUp}
      onPointerCancel={() => {
        dragRef.current = null;
        setDragging(false);
      }}
      className={`overflow-hidden touch-none ${cursorClass}`}
    >
      <div style={transformStyle}>{content}</div>
    </div>
  );
}

/** The full viewer: overlay, one media, zoom/pan controls for images, and a download (a persisted
 *  row downloads its original, a plain source its `src`). The corner download is for images only;
 *  a clip's lives in the player's bar. Mount it conditionally; the caller owns the open state. */
export function MediaLightbox({
  source,
  alt = "",
  clips,
  onClose,
}: {
  source: LightboxSource;
  /** Alt text for an image, and the dialog's name. */
  alt?: string;
  clips?: readonly ClipRange[] | null;
  onClose: () => void;
}) {
  const { src, isVideo, media, filename } = resolveSource(source);
  const label = alt || filename || (isVideo ? "Video" : "Image");
  const [zoom, setZoom] = useState(MIN_ZOOM);
  const [offset, setOffset] = useState({ x: 0, y: 0 });

  const zoomIn = () =>
    setZoom((z) => Math.min(MAX_ZOOM, Number((z + ZOOM_STEP).toFixed(2))));
  const zoomOut = () =>
    setZoom((z) => {
      const next = Math.max(MIN_ZOOM, Number((z - ZOOM_STEP).toFixed(2)));
      if (next <= MIN_ZOOM) setOffset({ x: 0, y: 0 });
      return next;
    });
  const resetZoom = () => {
    setZoom(MIN_ZOOM);
    setOffset({ x: 0, y: 0 });
  };

  return (
    <Overlay
      label={label}
      onClose={onClose}
      actions={
        isVideo ? undefined : (
          <div className="flex items-center gap-1">
            {zoom > MIN_ZOOM && (
              <>
                <Button
                  icon
                  variant="ghost"
                  aria-label="Zoom out"
                  onClick={zoomOut}
                >
                  <ZoomOut size={16} />
                </Button>
                <Button icon variant="ghost" aria-label="Reset zoom" onClick={resetZoom}>
                  <RotateCcw size={15} />
                </Button>
              </>
            )}
            <Button
              icon
              variant="ghost"
              aria-label="Zoom in"
              disabled={zoom >= MAX_ZOOM}
              onClick={zoomIn}
            >
              <ZoomIn size={16} />
            </Button>
            <MediaDownloadButton source={media ?? { src, filename }} />
          </div>
        )
      }
    >
      <MediaLightboxBody
        source={source}
        alt={alt}
        clips={clips}
        zoom={zoom}
        offset={offset}
        onZoomChange={isVideo ? undefined : setZoom}
        onOffsetChange={isVideo ? undefined : setOffset}
      />
    </Overlay>
  );
}
