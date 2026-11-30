"use client";

import { useSyncExternalStore } from "react";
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

const subscribeNever = () => () => {};
const hasWebShare = () => typeof navigator.share === "function";
// The server render has no navigator; hydration reads the browser's answer.
const noWebShare = () => false;

/**
 * Passing a record on. Without `onExport`, one click opens the Web Share sheet or copies the
 * address (`CopyButton`). With `onExport`, the same `Share` icon opens a popover offering the
 * link action alongside `.osa.json` and `.osa.zip` exports. `caveat` marks a record that may
 * still change: sharing the link then takes a confirming second click.
 */
export function ShareControl({
  path,
  title,
  caveat,
  onExport,
}: {
  /** The record's own page on this origin, such as `/events/{id}`. */
  path: string;
  title: string;
  caveat?: string;
  /** When set, opens a popover combining link sharing with OSA exports. */
  onExport?: (format: OsaExportFormat) => Promise<unknown>;
}) {
  const webShare = useSyncExternalStore(subscribeNever, hasWebShare, noWebShare);
  const { copied, copy } = useCopyToClipboard();
  const share = () => {
    const url = `${window.location.origin}${path}`;
    if (webShare) {
      // The reader dismissing the sheet rejects the promise; there is nothing to report.
      navigator.share({ title, url }).catch(() => {});
    } else {
      void copy(url);
    }
  };
  const { armed, trigger, cancel } = useConfirmAction(share, { timeoutMs: ARM_MS });
  const exporter = useOsaExport(onExport);

  if (!onExport) {
    return (
      <div className="flex items-center gap-1.5">
        {/* Always mounted, so the armed nudge is announced; the button keeps its name. */}
        <span role="status" className="text-[10px] text-neutral-400 empty:hidden">
          {armed ? `${caveat} Click again to share.` : ""}
        </span>
        <CopyButton
          label="Share"
          announce="Link copied"
          icon={<Share2 size={14} />}
          copied={copied}
          onClick={caveat ? trigger : share}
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
              action={webShare ? "share" : copied ? "accept" : "copy"}
              variant="ghost"
              fullWidth
              disabled={exporter.busy !== null}
              onClick={caveat ? trigger : share}
              className={cn("justify-start", armed && ARMED_RING)}
            >
              {webShare ? "Share link" : copied ? "Link copied" : "Copy link"}
            </Button>
            {caveat && (
              <p role="status" className="px-2.5 py-1 text-[11px] text-neutral-400 empty:hidden">
                {armed ? `${caveat} Click again to share.` : ""}
              </p>
            )}
            <div className="my-1 border-t border-neutral-800" />
            <OsaExportOptions
              busy={exporter.busy}
              error={exporter.error}
              onSelect={(format) => void exporter.run(format, close)}
              jsonLabel="Export OSA JSON (.osa.json)"
              zipLabel="Export OSA package (.osa.zip)"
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
