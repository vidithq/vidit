"use client";

import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { FLOATING_CONTROL, PORTAL_Z } from "@/components/ui/styles";
import { cn } from "@/lib/cn";

// `[tabindex]` carries the media-chrome controls: each custom element puts the
// tabstop on its own host.
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * The shared modal overlay shell: backdrop closing on click or Escape, content
 * clicks stopped, and optional corner controls in one row at the top-right.
 *
 * Escape belongs to fullscreen first: the browser exits fullscreen on Escape
 * itself, and closing here too would dismiss both layers at once.
 *
 * Focus moves to `[data-overlay-close]` on mount (falling back to the dialog
 * container itself when none is marked), stays trapped inside while open, and
 * returns to the previous element on unmount.
 */
export function Overlay({
  label,
  actions,
  onClose,
  variant = "media",
  children,
}: {
  /** Accessible name for the dialog. */
  label: string;
  variant?: "media" | "dialog" | "sheet";
  /** Extra corner controls, rendered left of the close button. */
  actions?: ReactNode;
  onClose: () => void;
  children: ReactNode;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        // Fullscreen owns this press; the browser is already exiting it.
        if (document.fullscreenElement) return;
        // A control inside took this press: an open combobox list closes alone.
        if (e.defaultPrevented) return;
        onCloseRef.current();
        return;
      }
      if (e.key !== "Tab") return;
      const stops = Array.from(
        dialogRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [],
      );
      if (stops.length === 0) {
        e.preventDefault();
        dialogRef.current?.focus();
        return;
      }
      const first = stops[0];
      const last = stops[stops.length - 1];
      // Focus inside a shadow root reports as its host, which is in the list.
      const active = document.activeElement;
      const outside = !dialogRef.current?.contains(active) || active === dialogRef.current;
      if (e.shiftKey && (outside || active === first)) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (outside || active === last)) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    const restoreTo = document.activeElement as HTMLElement | null;
    const initial =
      dialogRef.current?.querySelector<HTMLElement>("[data-overlay-close]") ??
      dialogRef.current;
    initial?.focus();
    // The opener can be gone by then: best-effort.
    return () => restoreTo?.focus?.();
  }, []);

  return createPortal(
    <div
      ref={dialogRef}
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      aria-label={label}
      className={cn(
        "fixed inset-0 outline-none safe-pt safe-pr safe-pb safe-pl",
        PORTAL_Z.overlay,
        variant === "media" ? "bg-black/85" : "bg-neutral-950/60 backdrop-blur-sm",
      )}
      onClick={onClose}
    >
      {/* The backdrop fills the screen with the safe-area insets as padding, so a
          tap in the cutout or home-indicator band closes the viewer. The centring
          frame is a child because its `p-6` and the inset padding set the same
          property. */}
      {/* `items-start` plus `my-auto`, not `items-center`: auto margins collapse
          to 0 when the content overflows, while a centred overflowing item
          leaves a band above scroll origin that no gesture reaches (where the
          close cluster hangs). The child is sized by its content, so a tall
          frame scrolls instead of being cut. */}
      <div
        className={cn(
          "flex h-full w-full justify-center",
          variant === "sheet" ? "items-end" : "items-start overflow-y-auto p-6",
        )}
      >
        <div
          className={cn(
            "relative",
            variant === "sheet"
              ? "max-h-[85dvh] w-full overflow-y-auto rounded-t-xl border-t border-neutral-700 bg-neutral-900 px-4 pt-3 pb-4"
              : "my-auto max-w-full",
          )}
          onClick={(e) => e.stopPropagation()}
        >
          {children}
          {variant === "media" && (
            <div className="absolute -top-3 -right-3 z-10 flex items-center gap-1">
              {actions}
              <Button
                icon
                variant="ghost"
                className={FLOATING_CONTROL}
                aria-label="Close"
                title="Close"
                data-overlay-close=""
                onClick={onClose}
              >
                <X size={16} />
              </Button>
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
