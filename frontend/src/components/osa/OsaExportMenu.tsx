"use client";

import { useId, useRef, useState } from "react";
import { Download } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { PopoverPanel } from "@/components/ui/Popover";
import { ACCENT_SURFACE } from "@/components/ui/styles";
import { cn } from "@/lib/cn";
import { readError, type ReadableError } from "@/lib/errors";
import type { OsaExportFormat } from "@/lib/osa";

export function OsaExportMenu({
  onExport,
  iconOnly = false,
  label = "Export",
  variant = "secondary",
  disabled = false,
  align = "end",
  panelClassName,
}: {
  onExport: (format: OsaExportFormat) => Promise<unknown>;
  iconOnly?: boolean;
  label?: string;
  variant?: "primary" | "secondary" | "ghost";
  disabled?: boolean;
  align?: "start" | "end";
  panelClassName?: string;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<OsaExportFormat | null>(null);
  const [error, setError] = useState<ReadableError | null>(null);
  const anchorRef = useRef<HTMLButtonElement>(null);
  const panelId = useId();

  const close = (restoreFocus: boolean) => {
    if (busy) return;
    setOpen(false);
    if (restoreFocus) anchorRef.current?.focus();
  };

  const run = async (format: OsaExportFormat) => {
    if (busy) return;
    setBusy(format);
    setError(null);
    try {
      await onExport(format);
      setOpen(false);
    } catch (err: unknown) {
      setError(readError(err));
    } finally {
      setBusy(null);
    }
  };

  const toggle = () => {
    if (open) {
      close(false);
    } else {
      setError(null);
      setOpen(true);
    }
  };

  return (
    <div className="inline-flex">
      {iconOnly ? (
        <Button
          ref={anchorRef}
          icon
          variant="ghost"
          disabled={disabled}
          aria-label={label}
          aria-haspopup="dialog"
          aria-expanded={open}
          aria-controls={open ? panelId : undefined}
          onClick={toggle}
          className={cn(open && ACCENT_SURFACE)}
        >
          <Download size={14} />
        </Button>
      ) : (
        <Button
          ref={anchorRef}
          action="export"
          variant={variant}
          disabled={disabled}
          aria-haspopup="dialog"
          aria-expanded={open}
          aria-controls={open ? panelId : undefined}
          onClick={toggle}
          className={cn(open && ACCENT_SURFACE)}
        >
          {label}
        </Button>
      )}
      {open && (
        <PopoverPanel
          id={panelId}
          label={label}
          anchorRef={anchorRef}
          onClose={close}
          align={align}
          className={cn("w-56 space-y-1 p-1.5", panelClassName)}
        >
          <Button
            action="export"
            variant="ghost"
            fullWidth
            disabled={busy !== null}
            onClick={() => void run("json")}
            className="justify-start"
          >
            {busy === "json" ? "Downloading…" : "OSA JSON (.osa.json)"}
          </Button>
          <Button
            action="export"
            variant="ghost"
            fullWidth
            disabled={busy !== null}
            onClick={() => void run("zip")}
            className="justify-start"
          >
            {busy === "zip" ? "Downloading…" : "OSA package (.osa.zip)"}
          </Button>
          {error && <ErrorNotice error={error} className="px-2.5 py-2 text-xs" />}
        </PopoverPanel>
      )}
    </div>
  );
}
