/**
 * Read `file` as a `data:` URL, the preview mechanism for a staged file. Not
 * `URL.createObjectURL`: a `blob:` URL must be revoked, which ties its lifetime to an effect
 * cleanup, and Strict Mode's mount/cleanup/remount revokes a URL the painted `<img>` still
 * uses. A `data:` URL is a plain string with nothing to dispose; ignoring stale async
 * results is all a caller needs.
 */
export function fileToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result as string);
    reader.onerror = () => reject(reader.error ?? new Error("FileReader failed"));
    reader.readAsDataURL(file);
  });
}

/** Hand `href` to the browser's download manager. Cross-origin, the browser ignores `download`
 * and names the file from the response's `Content-Disposition: attachment`. */
export function triggerDownload(href: string, filename: string): void {
  const anchor = document.createElement("a");
  anchor.href = href;
  anchor.download = filename;
  // Firefox ignores a click on a detached anchor.
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const blobUrl = URL.createObjectURL(blob);
  triggerDownload(blobUrl, filename);
  // Revoking is deferred to a macrotask so a slow save does not lose its target before starting.
  setTimeout(() => URL.revokeObjectURL(blobUrl), 0);
}

export function createTrackedObjectUrl(blob: Blob, bucket: string[]): string | null {
  if (typeof URL === "undefined" || typeof URL.createObjectURL !== "function") return null;
  const url = URL.createObjectURL(blob);
  bucket.push(url);
  return url;
}

export function revokeTrackedObjectUrls(bucket: string[]): void {
  if (typeof URL === "undefined" || typeof URL.revokeObjectURL !== "function") return;
  for (const url of bucket) {
    URL.revokeObjectURL(url);
  }
  bucket.length = 0;
}
