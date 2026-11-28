"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { FieldError } from "@/components/ui/ErrorNotice";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { Input } from "@/components/ui/Input";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { Pill } from "@/components/ui/Pill";
import { TEXT_LINK, WARNING_CALLOUT } from "@/components/ui/styles";
import { cn } from "@/lib/cn";
import { formatDate, parseHttp } from "@/lib/format";
import {
  isOsaTopic,
  normalizeOsaTopic,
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

/** Editable Wikidata QID list shared by event and case forms. */
export function OsaTopicsField({
  topics,
  onChange,
  id = "osa_topics",
}: {
  topics: string[];
  onChange: (next: string[]) => void;
  id?: string;
}) {
  const [draft, setDraft] = useState("");
  const [error, setError] = useState<string | null>(null);

  const commit = () => {
    const tokens = draft
      .split(/[\s,]+/)
      .map(normalizeOsaTopic)
      .filter(Boolean);
    if (tokens.length === 0) return;
    const bad = tokens.find((t) => !isOsaTopic(t));
    if (bad) {
      setError(`Use Wikidata QIDs such as Q110999040 (invalid: ${bad}).`);
      return;
    }
    const merged = [...topics];
    for (const token of tokens) {
      if (!merged.includes(token)) merged.push(token);
    }
    onChange(merged);
    setDraft("");
    setError(null);
  };

  return (
    <div className="space-y-1.5">
      <FieldLabel label="Wikidata topics" htmlFor={id} />
      <div className="flex gap-2">
        <Input
          id={id}
          value={draft}
          onChange={(e) => {
            setDraft(e.target.value);
            if (error) setError(null);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              commit();
            }
          }}
          placeholder="Q110999040"
          invalid={error !== null}
        />
        <Button action="add" variant="secondary" onClick={commit} className="shrink-0">
          Add
        </Button>
      </div>
      <FieldError alert>{error}</FieldError>
      {topics.length > 0 && (
        <div className="flex flex-wrap gap-1.5 pt-0.5">
          {topics.map((qid) => (
            <Pill
              key={qid}
              tone="neutral"
              title={`Remove ${qid}`}
              onRemove={() => onChange(topics.filter((t) => t !== qid))}
            >
              {qid}
            </Pill>
          ))}
        </div>
      )}
    </div>
  );
}

/** Editable license input shared by event and case forms. */
export function OsaLicenseField({
  value,
  onChange,
  id = "osa_license",
  label = "License",
}: {
  value: string;
  onChange: (next: string) => void;
  id?: string;
  label?: string;
}) {
  return (
    <div className="space-y-1.5">
      <FieldLabel label={label} htmlFor={id} />
      <Input
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder="CC-BY-4.0 or https://..."
      />
    </div>
  );
}
