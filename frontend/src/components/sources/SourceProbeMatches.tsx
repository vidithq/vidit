"use client";

import { useMemo, useState } from "react";
import { TriangleAlert } from "lucide-react";

import { sourceItem } from "@/components/items";
import { Button } from "@/components/ui/Button";
import { Callout } from "@/components/ui/Callout";
import { FieldError } from "@/components/ui/ErrorNotice";
import { Item } from "@/components/ui/Item";
import { useDebouncedEffect } from "@/hooks/useDebouncedEffect";
import {
  draftUrls,
  probeStandaloneSource,
  type SourceDraft,
  type SourceMatch,
} from "@/lib/sources";

const PROBE_DEBOUNCE_MS = 450;
const SHA256_RE = /^[0-9a-f]{64}$/i;

function isProbeableUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && Boolean(parsed.hostname);
  } catch {
    return false;
  }
}

/** Non-blocking debounced probe of `POST /sources/probe` for one source editor. */
export function useSourceProbe({
  enabled,
  draft,
  excludeIds,
}: {
  enabled: boolean;
  draft: SourceDraft;
  excludeIds?: ReadonlySet<string>;
}): SourceMatch[] {
  const probeUrls = useMemo(() => draftUrls(draft).filter(isProbeableUrl), [draft]);
  const stagedUploadId = draft.file?.state === "staged" ? draft.file.upload.id : null;
  const storedSha256 =
    draft.file?.state === "stored" && SHA256_RE.test(draft.file.media.sha256)
      ? draft.file.media.sha256
      : null;
  const excludeSourceId = draft.id ?? draft.sourceId ?? null;

  const probeKey = useMemo(() => {
    if (!enabled) return null;
    if (probeUrls.length === 0 && !stagedUploadId && !storedSha256) return null;
    return JSON.stringify({
      urls: probeUrls,
      upload_id: stagedUploadId,
      sha256: storedSha256,
      exclude_source_id: excludeSourceId,
    });
  }, [enabled, probeUrls, stagedUploadId, storedSha256, excludeSourceId]);

  const [probeResult, setProbeResult] = useState<{
    key: string | null;
    matches: SourceMatch[];
  }>({ key: null, matches: [] });

  useDebouncedEffect(
    () => {
      if (!probeKey) return;
      const controller = new AbortController();
      probeStandaloneSource(
        {
          urls: probeUrls,
          upload_id: stagedUploadId,
          sha256: storedSha256,
          exclude_source_id: excludeSourceId,
        },
        controller.signal,
      )
        .then((res) => {
          if (controller.signal.aborted) return;
          setProbeResult({ key: probeKey, matches: res.matches ?? [] });
        })
        .catch(() => {});
      return () => controller.abort();
    },
    [probeKey],
    PROBE_DEBOUNCE_MS,
  );

  return useMemo(() => {
    const raw = enabled && probeResult.key === probeKey ? probeResult.matches : [];
    return excludeIds ? raw.filter((match) => !excludeIds.has(match.id)) : raw;
  }, [enabled, probeResult, probeKey, excludeIds]);
}

function headingFor(ownCount: number, otherCount: number): string {
  const total = ownCount + otherCount;
  if (ownCount > 0 && otherCount === 0) {
    return ownCount === 1
      ? "You already have 1 matching source"
      : `You already have ${ownCount} matching sources`;
  }
  if (ownCount === 0 && otherCount > 0) {
    return otherCount === 1
      ? "1 matching source from another analyst"
      : `${otherCount} matching sources from other analysts`;
  }
  return `${total} matching sources on Vidit`;
}

/**
 * Grouped non-blocking probe callout listing matching public sources under **Your sources** and
 * **Other analysts**. When `onCite` is provided (event forms), each row carries a one-click
 * **Cite this source** button.
 */
export function SourceProbeMatches({
  matches,
  currentUsername,
  onCite,
  citingId = null,
  citeError = null,
  note,
}: {
  matches: SourceMatch[];
  currentUsername: string | null;
  onCite?: (match: SourceMatch) => void;
  citingId?: string | null;
  citeError?: string | null;
  note?: string;
}) {
  if (matches.length === 0) return null;

  const ownMatches = matches.filter(
    (match) => currentUsername !== null && match.owner.username === currentUsername,
  );
  const otherMatches = matches.filter(
    (match) => currentUsername === null || match.owner.username !== currentUsername,
  );
  const groups = [
    ...(ownMatches.length > 0 ? [{ label: "Your sources", items: ownMatches, own: true }] : []),
    ...(otherMatches.length > 0
      ? [{ label: "Other analysts", items: otherMatches, own: false }]
      : []),
  ];

  return (
    <Callout as="section" role="status" className="space-y-3 p-4">
      <header className="flex items-start gap-2 text-amber-200">
        <TriangleAlert size={16} className="mt-0.5 shrink-0" aria-hidden />
        <div className="space-y-1">
          <h2 className="text-sm font-medium">
            {headingFor(ownMatches.length, otherMatches.length)}
          </h2>
          {note && <p className="text-xs text-amber-200/80">{note}</p>}
        </div>
      </header>
      {citeError && <FieldError alert>{citeError}</FieldError>}
      <div className="space-y-3">
        {groups.map((group) => (
          <div key={group.label} className="space-y-1.5">
            <p className="text-[11px] font-medium uppercase tracking-wide text-amber-200/80">
              {group.label}
            </p>
            <ul className="space-y-1">
              {group.items.map((match) => (
                <li key={match.id}>
                  <Item
                    variant="compact"
                    {...sourceItem(match)}
                    analyst={group.own ? null : { author: match.owner }}
                    extra={[match.match_reason]}
                    newTab
                    actions={
                      onCite ? (
                        <Button
                          action="link"
                          variant="ghost"
                          disabled={citingId !== null}
                          onClick={() => onCite(match)}
                        >
                          {citingId === match.id ? "Loading…" : "Cite this source"}
                        </Button>
                      ) : undefined
                    }
                  />
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </Callout>
  );
}
