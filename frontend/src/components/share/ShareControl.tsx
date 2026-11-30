"use client";

import { Share2 } from "lucide-react";

import { ARM_MS, useConfirmAction } from "@/hooks/useConfirmAction";
import { useCopyToClipboard } from "@/hooks/useCopyToClipboard";
import { OsaExportOptions, useOsaExport } from "@/components/osa/OsaExportMenu";
import { Button } from "@/components/ui/Button";
import { CopyButton } from "@/components/ui/CopyButton";
import { Popover } from "@/components/ui/Popover";
import { ARMED_RING } from "@/components/ui/styles";
import { cn } from "@/lib/cn";
import type { OsaExportFormat } from "@/lib/osa";

/**
 * Passing a record on. Without `onExport`, one click copies the address
 * (`CopyButton`). With `onExport`, the `Share` icon opens a popover offering the copy action
 * alongside `.osa.json` and `.osa.zip` exports. `caveat` marks a record that may still change:
 * copying the link then takes a confirming second click.
 */
export function ShareControl({
  path,
  caveat,
  onExport,
}: {
  /** The record's own page on this origin, such as `/events/{id}`. */
  path: string;
  caveat?: string;
  /** When set, opens a popover combining link copying with OSA exports. */
  onExport?: (format: OsaExportFormat) => Promise<unknown>;
}) {
  const { copied, copy } = useCopyToClipboard();
  const copyLink = () => void copy(`${window.location.origin}${path}`);
  const { armed, trigger, cancel } = useConfirmAction(copyLink, { timeoutMs: ARM_MS });
  const exporter = useOsaExport(onExport);

  if (!onExport) {
    return (
      <div className="flex items-center gap-1.5">
        {/* Always mounted, so the armed nudge is announced; the button keeps its name. */}
        <span role="status" className="text-[10px] text-neutral-400 empty:hidden">
          {armed ? `${caveat} Click again to copy.` : ""}
        </span>
        <CopyButton
          label="Copy link"
          announce="Link copied"
          icon={<Share2 size={14} />}
          copied={copied}
          onClick={caveat ? trigger : copyLink}
          className={armed ? ARMED_RING : ""}
        />
      </div>
    );
  }

  const reset = () => {
    cancel();
    exporter.clearError();
  };

  return (
    <>
      <Popover
        align="end"
        label="Share"
        icon={<Share2 size={14} />}
        panelClassName="w-56 space-y-1 p-1.5"
        locked={exporter.busy !== null}
        onOpen={reset}
        onClose={reset}
      >
        {(close) => (
          <>
            <Button
              action={copied ? "accept" : "copy"}
              variant="ghost"
              fullWidth
              disabled={exporter.busy !== null}
              onClick={caveat ? trigger : copyLink}
              className={cn("justify-start", armed && ARMED_RING)}
            >
              {copied ? "Link copied" : "Copy link"}
            </Button>
            {caveat && (
              <p role="status" className="px-2.5 py-1 text-[11px] text-neutral-400 empty:hidden">
                {armed ? `${caveat} Click again to copy.` : ""}
              </p>
            )}
            <div className="my-1 border-t border-neutral-800" />
            <OsaExportOptions
              busy={exporter.busy}
              error={exporter.error}
              onSelect={(format) => void exporter.run(format, close)}
              jsonLabel="Export OSA JSON"
              zipLabel="Export OSA package"
            />
          </>
        )}
      </Popover>
      <span className="sr-only" role="status" aria-live="polite">
        {copied ? "Link copied" : ""}
      </span>
    </>
  );
}
