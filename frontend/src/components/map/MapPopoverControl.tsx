"use client";

import { useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useControl } from "react-map-gl/maplibre";

import { Dot } from "@/components/ui/Dot";
import { Popover } from "@/components/ui/Popover";
import { ACCENT_SURFACE } from "@/components/ui/styles";
import { cn } from "@/lib/cn";

/** A map control beside the zoom buttons that opens a `<Popover>` above it (basemap picker, go-to-coordinates). */
export function MapPopoverControl({
  label,
  icon,
  wide = false,
  busy,
  children,
}: {
  label: string;
  icon: ReactNode;
  wide?: boolean;
  /** While set, the filter panel's loading dot pulses above the button and a screen reader hears this text. */
  busy?: string;
  children: (close: () => void) => ReactNode;
}) {
  // MapLibre places a control's element in its corner; the button renders into it.
  const [container] = useState(() => {
    const element = document.createElement("div");
    element.className = "maplibregl-ctrl";
    return element;
  });
  useControl(
    () => ({ onAdd: () => container, onRemove: () => container.remove() }),
    { position: "bottom-left" },
  );

  return createPortal(
    <div className="relative">
      {busy && (
        <Dot className="pointer-events-none absolute bottom-full left-1/2 mb-1.5 -translate-x-1/2 animate-pulse" />
      )}
      <span role="status" className="sr-only">
        {busy}
      </span>
      <Popover
        label={label}
        wide={wide}
        renderTrigger={({ open, triggerProps }) => (
          <button
            type="button"
            aria-label={label}
            title={label}
            {...triggerProps}
            // Important: MapLibre's `.maplibregl-ctrl button:hover` rule would paint a see-through 5% black.
            className="size-[29px] rounded border border-neutral-700 !bg-neutral-900 text-neutral-300 shadow-[0_0_0_2px_rgba(0,0,0,0.1)] transition-colors hover:!bg-neutral-800 hover:text-neutral-100"
          >
            {/* The accent tint is translucent: on its own span it sits over the opaque panel paint, not over the map. */}
            <span
              className={cn(
                "flex size-full items-center justify-center rounded-[3px]",
                open && ACCENT_SURFACE,
              )}
            >
              {icon}
            </span>
          </button>
        )}
      >
        {children}
      </Popover>
    </div>,
    container,
  );
}
