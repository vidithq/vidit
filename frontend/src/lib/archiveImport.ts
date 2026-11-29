import { apiFetch } from "./api";
import { archiveTooLarge } from "./archive";
import { readResponse } from "./errors";
import type { ArchiveImportJob, ArchiveImportPresign } from "@/types";

/** Step 1: `POST /events/import-archive/presign` mints the staging key and a presigned upload target. */
export function presignArchiveUpload(): Promise<ArchiveImportPresign> {
  return apiFetch<ArchiveImportPresign>("/events/import-archive/presign", {
    method: "POST",
  });
}

/** The upload leg failed in transit; nothing is staged, so a retry is safe. Distinct from `archive_too_large`. */
export class ArchiveUploadError extends Error {
  constructor() {
    super("The upload didn't complete. Check your connection and try again.");
    this.name = "ArchiveUploadError";
  }
}

/** Whether a 413 came from the dev upload endpoint rather than an intermediary. */
function isDevUploadTooLarge(body: string): boolean {
  let parsed: unknown;
  try {
    parsed = JSON.parse(body);
  } catch {
    return false;
  }
  return readResponse(413, parsed, null).code === "upload_too_large";
}

/** Classify a non-2xx from the storage POST (`EntityTooLarge` or dev `upload_too_large` vs transient). */
function uploadFailure(status: number, body: string): Error {
  const tooLarge =
    body.includes("<Code>EntityTooLarge</Code>") ||
    (status === 413 && isDevUploadTooLarge(body));
  return tooLarge ? archiveTooLarge() : new ArchiveUploadError();
}

/** Step 2: POST the stripped zip straight to storage. XHR for progress events; `fields` precede the file part. */
export function uploadArchive(
  upload: ArchiveImportPresign["upload"],
  file: File,
  onProgress?: (loadedBytes: number, totalBytes: number) => void,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const fd = new FormData();
    for (const [name, value] of Object.entries(upload.fields)) {
      fd.append(name, value);
    }
    fd.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", upload.url);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total > 0) onProgress?.(e.loaded, e.total);
    };
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(uploadFailure(xhr.status, xhr.responseText ?? ""));
    xhr.onerror = () => reject(new ArchiveUploadError());
    xhr.send(fd);
  });
}

/** Step 3: `POST /events/import-archive` verifies the staged object and enqueues the backfill. */
export function enqueueArchiveImport(
  uploadKey: string,
  postEstimate: number,
): Promise<ArchiveImportJob> {
  return apiFetch<ArchiveImportJob>("/events/import-archive", {
    method: "POST",
    body: JSON.stringify({ upload_key: uploadKey, estimated_post_count: postEstimate }),
  });
}

function getImportJob(jobId: string): Promise<ArchiveImportJob> {
  return apiFetch<ArchiveImportJob>(`/events/import-archive/${jobId}`);
}

/** The poll gave up while the job may still land: lost sight, not failure. */
export class ImportPollLost extends Error {}

const IMPORT_POLL_INTERVAL_MS = 2500;
const IMPORT_POLL_MAX_ERRORS = 8;
const IMPORT_POLL_TIMEOUT_MS = 15 * 60_000;

/** Poll until the job is `done` or `failed`. Throws `ImportPollLost` after consecutive misses or timeout. */
export async function awaitImportJob(
  jobId: string,
  onUpdate?: (job: ArchiveImportJob) => void,
): Promise<ArchiveImportJob> {
  const deadline = Date.now() + IMPORT_POLL_TIMEOUT_MS;
  let consecutiveErrors = 0;
  for (;;) {
    try {
      const job = await getImportJob(jobId);
      consecutiveErrors = 0;
      onUpdate?.(job);
      if (job.status === "done" || job.status === "failed") return job;
    } catch {
      consecutiveErrors += 1;
      if (consecutiveErrors >= IMPORT_POLL_MAX_ERRORS) {
        throw new ImportPollLost("import job polling lost after repeated errors");
      }
    }
    if (Date.now() >= deadline) {
      throw new ImportPollLost("import job polling timed out");
    }
    await new Promise((resolve) => setTimeout(resolve, IMPORT_POLL_INTERVAL_MS));
  }
}
