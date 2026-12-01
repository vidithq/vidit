"use client";

import { useRef, useState } from "react";
import { Download } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { Popover } from "@/components/ui/Popover";
import { ACCENT_SURFACE } from "@/components/ui/styles";
import { cn } from "@/lib/cn";
import { readError, type ReadableError } from "@/lib/errors";
import type { OsaExportFormat } from "@/lib/osa";

/** One export at a time. The caller's popover stays dismissable while it runs: a failure that
 *  settles after a dismissal stays in `error` until the menu has been reopened and closed. */
export function useOsaExport(onExport?: (format: OsaExportFormat) => Promise<unknown>) {
  const [busy, setBusy] = useState<OsaExportFormat | null>(null);
  const [error, setError] = useState<ReadableError | null>(null);
  const pending = useRef(false);

  const run = async (format: OsaExportFormat, close: () => void) => {
    if (!onExport || pending.current) return;
    pending.current = true;
    setBusy(format);
    setError(null);
    try {
      await onExport(format);
      close();
    } catch (err: unknown) {
      setError(readError(err));
    } finally {
      pending.current = false;
      setBusy(null);
    }
  };

  return { busy, error, clearError: () => setError(null), run };
}

export function OsaExportOptions({
  busy,
  error,
  onSelect,
  jsonLabel = "OSA JSON (.osa.json)",
  zipLabel = "OSA package (.osa.zip)",
}: {
  busy: OsaExportFormat | null;
  error: ReadableError | null;
  onSelect: (format: OsaExportFormat) => void;
  jsonLabel?: string;
  zipLabel?: string;
}) {
  return (
    <>
      <Button
        action="export"
        variant="ghost"
        fullWidth
        disabled={busy !== null}
        onClick={() => onSelect("json")}
        className="justify-start"
      >
        {busy === "json" ? "Downloading…" : jsonLabel}
      </Button>
      <Button
        action="export"
        variant="ghost"
        fullWidth
        disabled={busy !== null}
        onClick={() => onSelect("zip")}
        className="justify-start"
      >
        {busy === "zip" ? "Downloading…" : zipLabel}
      </Button>
      {error && <ErrorNotice error={error} className="px-2.5 py-2 text-xs" />}
    </>
  );
}

export function OsaExportMenu({
  onExport,
  iconOnly = false,
  label = "Export",
  variant = "secondary",
  disabled = false,
  align = "end",
}: {
  onExport: (format: OsaExportFormat) => Promise<unknown>;
  iconOnly?: boolean;
  label?: string;
  variant?: "primary" | "secondary" | "ghost";
  disabled?: boolean;
  align?: "start" | "end";
}) {
  const { busy, error, clearError, run } = useOsaExport(onExport);

  return (
    <Popover
      label={label}
      align={align}
      panelClassName="w-56 space-y-1 p-1.5"
      onClose={clearError}
      renderTrigger={({ open, triggerProps }) =>
        iconOnly ? (
          <Button
            icon
            variant="ghost"
            disabled={disabled}
            aria-label={label}
            {...triggerProps}
            className={cn(open && ACCENT_SURFACE)}
          >
            <Download size={14} />
          </Button>
        ) : (
          <Button
            action="export"
            variant={variant}
            disabled={disabled}
            {...triggerProps}
            className={cn(open && ACCENT_SURFACE)}
          >
            {label}
          </Button>
        )
      }
    >
      {(close) => (
        <OsaExportOptions
          busy={busy}
          error={error}
          onSelect={(format) => void run(format, close)}
        />
      )}
    </Popover>
  );
}
