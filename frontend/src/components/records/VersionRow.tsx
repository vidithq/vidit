import Link from "next/link";

import { AuthorByline } from "@/components/ui/AuthorByline";
import { Pill } from "@/components/ui/Pill";
import { TAPPABLE_HOVER } from "@/components/ui/styles";
import { formatDate } from "@/lib/format";
import { versionChangeSummary, type VersionedRecord, type VersionEntry } from "@/lib/versions";

/** The editor's note on the write that produced a version. */
export function VersionNote({ note }: { note: string }) {
  return <p className="text-xs text-neutral-400 [overflow-wrap:anywhere]">{note}</p>;
}

export function VersionRow({
  record,
  version,
  summary = versionChangeSummary(version),
}: {
  record: VersionedRecord;
  version: VersionEntry<unknown>;
  summary?: string | null;
}) {
  const name = record.label(version.number);
  return (
    <div
      className={`group relative flex flex-col gap-1 rounded-md border border-neutral-800 bg-neutral-900 p-2.5 sm:col-span-2 sm:grid sm:grid-cols-subgrid sm:items-center sm:gap-x-3 ${TAPPABLE_HOVER}`}
    >
      <Link
        href={record.href(version.number)}
        aria-label={name === `v${version.number}` ? `Version ${version.number}` : name}
        className="absolute inset-0 z-10 rounded-[inherit]"
      />
      <span className="flex shrink-0">
        <Pill tone="neutral">{name}</Pill>
      </span>
      <div className="min-w-0 flex-1 space-y-0.5">
        {(summary || version.current || version.redacted) && (
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-neutral-100">
            {summary && <span className="group-hover:text-orange-400">{summary}</span>}
            {version.current && <Pill tone="accent">Current</Pill>}
            {version.redacted && <Pill tone="danger">Redacted</Pill>}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-x-3 text-[11px] text-neutral-500">
          {version.editor && (
            // Unlinked: an anchor under the stretched link would create a duplicate tab stop.
            <AuthorByline author={version.editor} prefix={false} link={false} />
          )}
          {version.createdAt && <span>{formatDate(version.createdAt)}</span>}
        </div>
        {version.note && <VersionNote note={version.note} />}
      </div>
    </div>
  );
}
