"use client";

import { useLayoutEffect, useState, type CSSProperties, type RefObject } from "react";
import { flushSync } from "react-dom";

const MARGIN = 8;
const GAP = 4;

type Placement = {
  top?: number;
  bottom?: number;
  left: number;
  width?: number;
  maxHeight?: number;
};
const KEYS = ["top", "bottom", "left", "width", "maxHeight"] as const;

interface AnchorOptions {
  align?: "start" | "end";
  matchWidth?: boolean;
  maxHeight?: number;
}

function place(
  anchor: DOMRect,
  floating: HTMLElement | null,
  { align = "start", matchWidth = false, maxHeight }: AnchorOptions,
): Placement {
  const { clientWidth, clientHeight } = document.documentElement;
  const width = matchWidth ? anchor.width : (floating?.offsetWidth ?? 0);
  const measured = floating?.offsetHeight ?? 0;
  const topEdge = Math.max(anchor.bottom + GAP, MARGIN);
  const bottomEdge = Math.min(anchor.top - GAP, clientHeight - MARGIN);
  const below = clientHeight - MARGIN - topEdge;
  const above = bottomEdge - MARGIN;
  const up = below < (maxHeight ?? measured) && above > below;
  const height =
    maxHeight === undefined ? measured : Math.max(0, Math.min(maxHeight, up ? above : below));
  const left = align === "end" ? anchor.right - width : anchor.left;
  return {
    left: Math.max(MARGIN, Math.min(left, clientWidth - MARGIN - width)),
    ...(up
      ? {
          bottom:
            clientHeight - Math.min(clientHeight - MARGIN, Math.max(bottomEdge, MARGIN + height)),
        }
      : { top: Math.max(MARGIN, Math.min(topEdge, clientHeight - MARGIN - height)) }),
    ...(matchWidth && { width }),
    ...(maxHeight !== undefined && { maxHeight: height }),
  };
}

/**
 * The fixed-position style of a floating element anchored to `anchorRef`, for a portal that an
 * `overflow` ancestor must not clip. It opens below the anchor, or above it when the room below is
 * short and the room above larger, starts at the anchor's left edge or with `align="end"` ends at
 * its right edge, and stays 8px inside the viewport. `matchWidth` spans the anchor's width;
 * `maxHeight` caps the height at the room on the chosen side, and the side is chosen against the
 * cap rather than the measured height, so a list that grows as it filters does not flip.
 *
 * Measured synchronously on open, then updated on scroll (capture phase across scrolling
 * ancestors), window resize, and ResizeObserver changes to the anchor or floating element,
 * coalesced to one animation frame per burst. Undefined until measured for each opening, which
 * also keeps a portal out of the server render. The object stays the same while the numbers do.
 */
export function useAnchoredPosition({
  open,
  anchorRef,
  floatingRef,
  align,
  matchWidth,
  maxHeight,
}: AnchorOptions & {
  open: boolean;
  anchorRef: RefObject<HTMLElement | null>;
  floatingRef?: RefObject<HTMLElement | null>;
}): CSSProperties | undefined {
  const [style, setStyle] = useState<CSSProperties>();

  useLayoutEffect(() => {
    if (!open) return;
    let last: Placement | undefined;
    let frame: number | null = null;
    const update = (commit: (apply: () => void) => void) => {
      const anchor = anchorRef.current;
      if (!anchor) return;
      const next = place(anchor.getBoundingClientRect(), floatingRef?.current ?? null, {
        align,
        matchWidth,
        maxHeight,
      });
      const prev = last;
      if (prev && KEYS.every((key) => prev[key] === next[key])) return;
      last = next;
      commit(() => setStyle({ position: "fixed", ...next }));
    };

    update((apply) => apply());

    const schedule = () => {
      if (frame !== null) return;
      frame = requestAnimationFrame(() => {
        frame = null;
        // Flushed at once, so a reposition paints in the frame it was measured in.
        update(flushSync);
      });
    };

    const scrollOptions: AddEventListenerOptions = { capture: true, passive: true };
    window.addEventListener("scroll", schedule, scrollOptions);
    window.addEventListener("resize", schedule, { passive: true });

    let observer: ResizeObserver | undefined;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(schedule);
      const anchor = anchorRef.current;
      const floating = floatingRef?.current;
      if (anchor) observer.observe(anchor);
      if (floating && floating !== anchor) observer.observe(floating);
    }

    return () => {
      if (frame !== null) cancelAnimationFrame(frame);
      window.removeEventListener("scroll", schedule, scrollOptions);
      window.removeEventListener("resize", schedule);
      observer?.disconnect();
      setStyle(undefined);
    };
  }, [open, anchorRef, floatingRef, align, matchWidth, maxHeight]);

  return style;
}
