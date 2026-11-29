import type { ReactNode } from "react";

import { Card } from "@/components/ui/Card";

/** Stacked file summary card shared by `ImportArchivePanel` and `OsaImportCard` inside `<FileManager layout="stack">`. */
export function FilePreviewCard({
  icon,
  filename,
  detail,
}: {
  icon: ReactNode;
  filename: string;
  detail: string;
}) {
  return (
    <Card className="w-60 max-w-full space-y-0 overflow-hidden p-0">
      <div className="flex aspect-video items-center justify-center bg-neutral-950">{icon}</div>
      <div className="border-t border-neutral-800 px-3 py-2">
        <p className="truncate text-sm text-neutral-100">{filename}</p>
        <p className="text-xs text-neutral-500">{detail}</p>
      </div>
    </Card>
  );
}
