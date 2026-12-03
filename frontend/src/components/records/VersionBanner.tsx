import Link from "next/link";

import { AuthorByline } from "@/components/ui/AuthorByline";
import { Callout } from "@/components/ui/Callout";
import { TEXT_LINK } from "@/components/ui/styles";
import { formatDate } from "@/lib/format";
import type { VersionedRecord, VersionEntry } from "@/lib/versions";

export function VersionBanner({
  record,
  version,
  verb,
  lead = `Version ${version.number} of ${record.latest}`,
}: {
  record: VersionedRecord;
  version: VersionEntry<unknown>;
  verb: string;
  lead?: string;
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
    </Callout>
  );
}
