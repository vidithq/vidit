"use client";

import { useState } from "react";
import { Download } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { Popover } from "@/components/ui/Popover";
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
}: {
  onExport: (format: OsaExportFormat) => Promise<unknown>;
  iconOnly?: boolean;
  label?: string;
  variant?: "primary" | "secondary" | "ghost";
  disabled?: boolean;
  align?: "start" | "end";
}) {
  const [busy, setBusy] = useState<OsaExportFormat | null>(null);
  const [error, setError] = useState<ReadableError | null>(null);

  const run = async (format: OsaExportFormat, close: () => void) => {
    if (busy) return;
    setBusy(format);
    setError(null);
    try {
      await onExport(format);
      close();
    } catch (err: unknown) {
      setError(readError(err));
    } finally {
      setBusy(null);
    }
  };

  return (
    <Popover
      label={label}
      align={align}
      panelClassName="w-56 space-y-1 p-1.5"
      locked={busy !== null}
      onOpen={() => setError(null)}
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
        <>
          <Button
            action="export"
            variant="ghost"
            fullWidth
            disabled={busy !== null}
            onClick={() => void run("json", close)}
            className="justify-start"
          >
            {busy === "json" ? "Downloading…" : "OSA JSON (.osa.json)"}
          </Button>
          <Button
            action="export"
            variant="ghost"
            fullWidth
            disabled={busy !== null}
            onClick={() => void run("zip", close)}
            className="justify-start"
          >
            {busy === "zip" ? "Downloading…" : "OSA package (.osa.zip)"}
          </Button>
          {error && <ErrorNotice error={error} className="px-2.5 py-2 text-xs" />}
        </>
      )}
    </Popover>
  );
}
