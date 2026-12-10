"use client";

import { useMemo, useState, type ReactNode } from "react";

import { sourceItem } from "@/components/items";
import { PUBLISHING_LABEL } from "@/components/records/PublishActions";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { FieldError } from "@/components/ui/ErrorNotice";
import { Item } from "@/components/ui/Item";
import { useDebouncedEffect } from "@/hooks/useDebouncedEffect";
import { useMutation } from "@/hooks/useMutation";
import type { ReadableError } from "@/lib/errors";
import {
  draftUrls,
  getStandaloneSource,
  probeStandaloneSource,
  readOnlySource,
  sourceName,
  type Source,
  type SourceDraft,
  type SourceMatch,
  type StandaloneSourceDetail,
} from "@/lib/sources";

const PROBE_DEBOUNCE_MS = 450;
const SHA256_RE = /^[0-9a-f]{64}$/i;
const EMPTY_BY_KEY: Record<string, SourceMatch[]> = {};

interface ProbePayload {
  urls: string[];
  upload_id: string | null;
  sha256: string | null;
  exclude_source_id: string | null;
}

interface SourceSlotMatches {
  draftKey: string;
  index: number;
  label: string;
  matches: SourceMatch[];
}

function isProbeableUrl(url: string): boolean {
  try {
    const parsed = new URL(url);
    return (parsed.protocol === "http:" || parsed.protocol === "https:") && Boolean(parsed.hostname);
  } catch {
    return false;
  }
}

function buildProbePayload(draft: SourceDraft): ProbePayload | null {
  const urls = draftUrls(draft).filter(isProbeableUrl);
  const upload_id = draft.file?.state === "staged" ? draft.file.upload.id : null;
  const sha256 =
    draft.file?.state === "stored" && SHA256_RE.test(draft.file.media.sha256)
      ? draft.file.media.sha256
      : null;
  if (urls.length === 0 && !upload_id && !sha256) return null;
  return {
    urls,
    upload_id,
    sha256,
    exclude_source_id: draft.id ?? draft.sourceId ?? null,
  };
}

function probeInputChanged(draft: SourceDraft, baseline: Source): boolean {
  if (draft.file?.state === "staged") return true;
  const baselineUrls = new Set(
    baseline.links.map((link) => link.url.trim()).filter(isProbeableUrl),
  );
  return draftUrls(draft).filter(isProbeableUrl).some((url) => !baselineUrls.has(url));
}

function shouldProbeEventSlot(draft: SourceDraft, currentUsername: string | null): boolean {
  if (readOnlySource(draft, currentUsername) !== null) return false;
  if (!draft.id && !draft.sourceId) return true;
  if (draft.sourceId) {
    return draft.attachedSnapshot ? probeInputChanged(draft, draft.attachedSnapshot) : false;
  }
  if (draft.stored?.is_draft) return true;
  return draft.stored ? probeInputChanged(draft, draft.stored) : true;
}

function slotLabelFor(draft: SourceDraft, index: number): string {
  const name = sourceName(index);
  const title = draft.title.trim();
  return title ? `${name}: ${title}` : name;
}

/** Background debounced probe of `POST /sources/probe` for one source editor. */
export function useSourceProbe({
  enabled,
  draft,
  excludeIds,
}: {
  enabled: boolean;
  draft: SourceDraft;
  excludeIds?: ReadonlySet<string>;
}): SourceMatch[] {
  const payload = useMemo(() => (enabled ? buildProbePayload(draft) : null), [enabled, draft]);
  const probeKey = useMemo(() => (payload ? JSON.stringify(payload) : null), [payload]);

  const [probeResult, setProbeResult] = useState<{
    key: string | null;
    matches: SourceMatch[];
  }>({ key: null, matches: [] });

  useDebouncedEffect(
    () => {
      if (!probeKey || !payload) return;
      const controller = new AbortController();
      probeStandaloneSource(payload, controller.signal)
        .then((res) => {
          if (controller.signal.aborted) return;
          setProbeResult({ key: probeKey, matches: res?.matches ?? [] });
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

/** Background debounced probe across every eligible source slot of an event form. */
export function useEventSourcesProbe({
  enabled,
  sources,
  currentUsername,
  scopeKey,
}: {
  enabled: boolean;
  sources: SourceDraft[];
  currentUsername: string | null;
  scopeKey?: string;
}): SourceSlotMatches[] {
  const [cache, setCache] = useState<{
    scope: string | undefined;
    byKey: Record<string, SourceMatch[]>;
  }>({ scope: scopeKey, byKey: EMPTY_BY_KEY });

  if (cache.scope !== scopeKey) {
    setCache({ scope: scopeKey, byKey: EMPTY_BY_KEY });
  }
  const byKey = cache.scope === scopeKey ? cache.byKey : EMPTY_BY_KEY;

  const attachedIds = useMemo(
    () =>
      new Set(
        sources.flatMap((d) =>
          [d.id, d.sourceId, d.duplicatedFromSourceId, d.replacesDraftSourceId].filter(
            (v): v is string => Boolean(v),
          ),
        ),
      ),
    [sources],
  );

  const slotPlans = useMemo(
    () =>
      sources.map((draft, index) => {
        const payload =
          enabled && shouldProbeEventSlot(draft, currentUsername)
            ? buildProbePayload(draft)
            : null;
        return {
          draftKey: draft.key,
          index,
          label: slotLabelFor(draft, index),
          payload,
          probeKey: payload ? JSON.stringify(payload) : null,
        };
      }),
    [enabled, sources, currentUsername],
  );

  const activeProbes = useMemo(() => {
    const seen = new Set<string>();
    const list: { key: string; payload: ProbePayload }[] = [];
    for (const plan of slotPlans) {
      if (plan.probeKey && plan.payload && !seen.has(plan.probeKey)) {
        seen.add(plan.probeKey);
        list.push({ key: plan.probeKey, payload: plan.payload });
      }
    }
    return list;
  }, [slotPlans]);

  const activeSignature = activeProbes.map((entry) => entry.key).join("\n");

  useDebouncedEffect(
    () => {
      const toFetch = activeProbes.filter((entry) => !(entry.key in byKey));
      if (toFetch.length === 0) return;
      const controller = new AbortController();
      for (const entry of toFetch) {
        probeStandaloneSource(entry.payload, controller.signal)
          .then((res) => {
            if (controller.signal.aborted) return;
            setCache((prev) =>
              prev.scope === scopeKey
                ? {
                    scope: scopeKey,
                    byKey: { ...prev.byKey, [entry.key]: res?.matches ?? [] },
                  }
                : prev,
            );
          })
          .catch(() => {});
      }
      return () => controller.abort();
    },
    [activeSignature, scopeKey],
    PROBE_DEBOUNCE_MS,
  );

  return useMemo(() => {
    if (!enabled) return [];
    const results: SourceSlotMatches[] = [];
    for (const plan of slotPlans) {
      if (!plan.probeKey) continue;
      const raw = byKey[plan.probeKey] ?? [];
      const filtered = raw.filter((match) => !attachedIds.has(match.id));
      if (filtered.length > 0) {
        results.push({
          draftKey: plan.draftKey,
          index: plan.index,
          label: plan.label,
          matches: filtered,
        });
      }
    }
    return results;
  }, [enabled, slotPlans, byKey, attachedIds]);
}

/** Dialog title summarizing unique matching sources by ownership. */
export function sourceProbeHeading(
  matches: readonly SourceMatch[],
  currentUsername: string | null,
): string {
  const unique = new Map<string, SourceMatch>();
  for (const match of matches) unique.set(match.id, match);
  let ownCount = 0;
  let otherCount = 0;
  for (const match of unique.values()) {
    if (currentUsername !== null && match.owner.username === currentUsername) ownCount += 1;
    else otherCount += 1;
  }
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
 * Grouped list of matching public sources for click-time confirmation dialogs, organized under
 * **Your sources** and **Other analysts**. When `onCite` is provided (event forms), each row
 * carries a one-click **Cite this source** button.
 */
export function SourceProbeMatches({
  matches,
  currentUsername,
  onCite,
  citingId = null,
  citeDisabled = false,
}: {
  matches: SourceMatch[];
  currentUsername: string | null;
  onCite?: (match: SourceMatch) => void;
  citingId?: string | null;
  citeDisabled?: boolean;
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
    <div className="space-y-2.5">
      {groups.map((group) => (
        <div key={group.label} className="space-y-1">
          <p className="text-xs font-medium text-neutral-300">{group.label}</p>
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
                        disabled={citeDisabled || citingId !== null}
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
  );
}

/**
 * Click-time confirmation dialog shown on event forms when one or more editable source slots match
 * existing public sources, offering one-click **Cite this source** or **Publish anyway**.
 */
export function EventSourceMatchesDialog({
  slotMatches,
  totalSources,
  currentUsername,
  confirmLabel = "Publish anyway",
  busy = false,
  error = null,
  onCiteSlot,
  onConfirm,
  onCancel,
  children,
}: {
  slotMatches: SourceSlotMatches[];
  totalSources: number;
  currentUsername: string | null;
  confirmLabel?: string;
  busy?: boolean;
  error?: ReadableError | string | null;
  onCiteSlot: (draftKey: string, detail: StandaloneSourceDetail) => void;
  onConfirm: () => void;
  onCancel: () => void;
  children?: ReactNode;
}) {
  const [citingTarget, setCitingTarget] = useState<{ draftKey: string; matchId: string } | null>(
    null,
  );
  const cite = useMutation(
    ({ draftKey, match }: { draftKey: string; match: SourceMatch }) => {
      setCitingTarget({ draftKey, matchId: match.id });
      return getStandaloneSource(match.id).then((detail) => ({ draftKey, detail }));
    },
    {
      fallback: "Failed to load the source.",
      onSuccess: ({ draftKey, detail }) => {
        setCitingTarget(null);
        onCiteSlot(draftKey, detail);
      },
      onError: () => {
        setCitingTarget(null);
        return undefined;
      },
    },
  );

  const allMatches = useMemo(
    () => slotMatches.flatMap((slot) => slot.matches),
    [slotMatches],
  );
  const title = sourceProbeHeading(allMatches, currentUsername);

  return (
    <ConfirmDialog
      title={title}
      confirmLabel={confirmLabel}
      confirmAction="publish"
      busyLabel={PUBLISHING_LABEL}
      busy={busy}
      confirmDisabled={cite.loading}
      error={error}
      className="w-[min(34rem,calc(100vw-3rem))]"
      onConfirm={onConfirm}
      onCancel={onCancel}
    >
      <p>Cite an existing source to reuse it, or publish anyway.</p>
      {cite.error && <FieldError alert>{cite.error}</FieldError>}
      <div className="space-y-3">
        {slotMatches.map((slot) => {
          const content = (
            <SourceProbeMatches
              matches={slot.matches}
              currentUsername={currentUsername}
              onCite={(match) => void cite.run({ draftKey: slot.draftKey, match })}
              citingId={
                cite.loading && citingTarget?.draftKey === slot.draftKey
                  ? citingTarget.matchId
                  : null
              }
              citeDisabled={cite.loading || busy}
            />
          );
          if (totalSources <= 1) {
            return <div key={slot.draftKey}>{content}</div>;
          }
          return (
            <section key={slot.draftKey} aria-label={slot.label} className="space-y-1.5">
              <p className="text-xs font-medium text-neutral-200">{slot.label}</p>
              {content}
            </section>
          );
        })}
      </div>
      {children}
    </ConfirmDialog>
  );
}
