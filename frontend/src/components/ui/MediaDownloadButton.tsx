"use client";

import { useState } from "react";
import { Download } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { FLOATING_CONTROL } from "@/components/ui/styles";
import { cn } from "@/lib/cn";
import { triggerBlobDownload } from "@/lib/files";
import type { Media } from "@/types";

// A persisted `Media` row (named by `original_filename`) or a plain URL (a proof
// image, named by `filename` when given). Both fall back to the URL's basename.
export type DownloadSource = Media | { src: string; filename?: string };

function resolveDownload(source: DownloadSource): {
  url: string;
  filename: string;
} {
  const isMedia = "storage_url" in source;
  const url = isMedia ? source.storage_url : source.src;
  // Each rung falls through on missing or empty ("" from an empty
  // `original_filename` or a trailing slash), which `??` would accept.
  const named = (isMedia ? source.original_filename : source.filename) ?? "";
  const basename =
    new URL(url, window.location.href).pathname.split("/").pop() ?? "";
  return { url, filename: named || basename || "media" };
}

// The download control on a media tile or lightbox corner: fetches the object as
// a blob and saves it under its resolved filename. The blob hop is required:
// media lives on a separate origin in production, where `<a download>` is
// ignored. Needs the media origin to answer CORS on GET/HEAD (local storage
// inherits the backend's CORS allowlist). The fetch skips the HTTP cache: an
// `<img>` loads the same URL without an `Origin` header, an S3-style store
// answers that request with neither CORS headers nor `Vary: Origin`, and the
// browser would reuse that cached copy and fail the CORS check.
// Composes `<Button icon variant="ghost">` with the `FLOATING_CONTROL` backdrop.
export function MediaDownloadButton({
  source,
  className = "",
}: {
  source: DownloadSource;
  className?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function download() {
    setBusy(true);
    setFailed(false);
    try {
      const { url, filename } = resolveDownload(source);
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) throw new Error(`download failed: ${res.status}`);
      const blob = await res.blob();
      triggerBlobDownload(blob, filename);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  }

  const label = failed ? "Download failed, retry" : "Download";
  return (
    <Button
      icon
      variant="ghost"
      className={cn(
        FLOATING_CONTROL,
        failed && "text-red-400",
        className,
      )}
      aria-label={label}
      title={label}
      disabled={busy}
      onClick={download}
    >
      <Download size={16} />
    </Button>
  );
}
