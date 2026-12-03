import Link from "next/link";

import { AuthorByline } from "@/components/ui/AuthorByline";
import { Callout } from "@/components/ui/Callout";
import { TEXT_LINK } from "@/components/ui/styles";
import { VersionNote } from "./VersionRow";
import { formatDate } from "@/lib/format";
import type { VersionedRecord, VersionEntry } from "@/lib/versions";

export function VersionBanner({
  record,
  version,
  verb,
  lead = `Version ${version.number} of ${record.latest}`,
  withNote = false,
}: {
  record: VersionedRecord;
  version: VersionEntry<unknown>;
  verb: string;
  lead?: string;
  /** Shows the version's note, for a record with no history page to show it on. */
  withNote?: boolean;
}) {
  return (
    <Callout className="rounded-md">
      {lead}
      {version.editor && (
        <>
          , {verb} by <AuthorByline author={version.editor} prefix={false} />
        </>
      )}
      {version.createdAt && <> on {formatDate(version.createdAt)}</>}.{" "}
      <Link href={record.href(record.latest)} className={TEXT_LINK}>
        View the current version
      </Link>
      .
      {withNote && version.note && <VersionNote note={version.note} />}
    </Callout>
  );
}
