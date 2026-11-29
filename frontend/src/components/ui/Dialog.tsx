"use client";

import type { ReactNode } from "react";
import { X } from "lucide-react";

import { cn } from "@/lib/cn";
import { Button } from "./Button";
import { Card } from "./Card";
import { MediaOverlay } from "./MediaLightbox";

type DialogTone = "neutral" | "accent" | "danger";

const TONE_BORDER: Record<DialogTone, string> = {
  neutral: "",
  accent: "border-orange-500/40",
  danger: "border-red-500/40",
};

/**
 * The shared modal dialog shell: centred `<Card dense>` over the blurred `MediaOverlay` backdrop,
 * neutral border by default (`tone="accent"` or `"danger"` for confirmation steps), with a
 * standard header row carrying the title and an icon-only close button.
 */
export function Dialog({
  title,
  label = title,
  onClose,
  tone = "neutral",
  showClose = true,
  widthClass = "w-[min(28rem,calc(100vw-3rem))]",
  className,
  children,
}: {
  title: string;
  /** Accessible name for the dialog; defaults to `title`. */
  label?: string;
  onClose: () => void;
  tone?: DialogTone;
  /** Renders the top-right icon close button. Set false when a footer Cancel button owns dismissal. */
  showClose?: boolean;
  widthClass?: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <MediaOverlay variant="dialog" label={label} onClose={onClose}>
      <Card dense className={cn(widthClass, "text-sm", TONE_BORDER[tone], className)}>
        <div className="flex items-center justify-between gap-3">
          <h2 className="min-w-0 truncate text-base font-semibold text-neutral-100">{title}</h2>
          {showClose && (
            <Button
              icon
              variant="ghost"
              aria-label="Close"
              data-overlay-close=""
              onClick={onClose}
              className="shrink-0"
            >
              <X size={16} />
            </Button>
          )}
        </div>
        {children}
      </Card>
    </MediaOverlay>
  );
}
