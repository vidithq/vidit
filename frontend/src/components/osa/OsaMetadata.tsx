"use client";

import { OutboundLink } from "@/components/ui/OutboundLink";
import { TEXT_LINK, WARNING_CALLOUT } from "@/components/ui/styles";
import { cn } from "@/lib/cn";
import { formatDate, parseHttp } from "@/lib/format";
import {
  wikidataTopicUrl,
  type OsaOrigin,
  type OsaWithdrawn,
} from "@/lib/osaFields";

/** Top banner for an event or case whose authors withdrew it (OSA withdrawn). */
export function OsaWithdrawnBanner({
  withdrawn,
  compact = false,
}: {
  withdrawn: OsaWithdrawn;
  compact?: boolean;
}) {
  return (
    <p
      role="status"
      className={cn(
        "rounded-lg",
        compact ? "px-3 py-2 text-xs" : "px-4 py-3 text-sm",
        WARNING_CALLOUT,
      )}
    >
      Withdrawn on {formatDate(withdrawn.at)}: {withdrawn.reason}
    </p>
  );
}

/** Wikidata topic QID links, wrapped flush right inside a DetailRow. */
export function OsaTopicsValue({
  topics,
  compact = false,
}: {
  topics: readonly string[];
  compact?: boolean;
}) {
  return (
    <div className={cn("flex flex-wrap justify-end", compact ? "gap-1.5" : "gap-2")}>
      {topics.map((qid) => (
        <OutboundLink
          key={qid}
          href={wikidataTopicUrl(qid)}
          className={cn(TEXT_LINK, compact ? "text-xs" : "text-sm")}
        >
          {qid}
        </OutboundLink>
      ))}
    </div>
  );
}

/** SPDX license identifier or clickable http(s) license URL. */
export function OsaLicenseValue({
  license,
  compact = false,
}: {
  license: string;
  compact?: boolean;
}) {
  const cls = compact ? "text-xs" : "text-sm";
  if (parseHttp(license)) {
    return (
      <OutboundLink href={license} className={cn(TEXT_LINK, cls, "text-right [overflow-wrap:anywhere]")}>
        {license}
      </OutboundLink>
    );
  }
  return <span className={cn(cls, "text-right text-neutral-200 [overflow-wrap:anywhere]")}>{license}</span>;
}

/** OSA origin tool name, linked when `url` is present. */
export function OsaOriginValue({
  origin,
  compact = false,
}: {
  origin: OsaOrigin;
  compact?: boolean;
}) {
  const cls = compact ? "text-xs" : "text-sm";
  if (origin.url && parseHttp(origin.url)) {
    return (
      <OutboundLink href={origin.url} className={cn(TEXT_LINK, cls, "text-right [overflow-wrap:anywhere]")}>
        {origin.tool}
      </OutboundLink>
    );
  }
  return <span className={cn(cls, "text-right text-neutral-200 [overflow-wrap:anywhere]")}>{origin.tool}</span>;
}
