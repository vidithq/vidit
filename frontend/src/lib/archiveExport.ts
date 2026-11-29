import { Clock, Download, Settings, type LucideIcon } from "lucide-react";

import { MAX_ARCHIVE_UPLOAD_BYTES } from "./api-constants";

/** `MAX_ARCHIVE_UPLOAD_BYTES` for user-facing copy. The presigned POST pins the cap as S3
 *  `content-length-range`, so an over-cap body gets an unretryable 400; checking client-side
 *  fails before a multi-GB upload starts. */
export const MAX_UPLOAD_LABEL = `${MAX_ARCHIVE_UPLOAD_BYTES / 1024 ** 3} GB`;

export interface ArchiveExportStep {
  icon: LucideIcon;
  title: string;
  body: string;
}

export const X_ARCHIVE_HELP =
  "https://help.x.com/en/managing-your-account/how-to-download-your-x-archive";

/** Getting the export out of X, shared by the `/submit` import panel and the public `/import`
 * guide. Each caller appends its own closing step. */
export const ARCHIVE_EXPORT_STEPS: ArchiveExportStep[] = [
  {
    icon: Settings,
    title: "Request your archive on X",
    body: 'On X: Settings → "Your account" → "Download an archive of your data".',
  },
  {
    icon: Clock,
    title: "Wait for X to build it",
    body: "Confirm your password. X prepares the file and notifies you when it's ready (often minutes, up to 24h).",
  },
  {
    icon: Download,
    title: "Download the .zip",
    body: "Open the link from X's email or in-app banner and save the zip to your device.",
  },
];
