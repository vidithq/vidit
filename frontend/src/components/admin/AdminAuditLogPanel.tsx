"use client";

import { useCallback, useState } from "react";

import { Card } from "@/components/ui/Card";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { LoadMoreRow } from "@/components/ui/LoadMoreRow";
import { PageLoading } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { LIST_TILE } from "@/components/ui/form-styles";
import { useCursorList } from "@/hooks/useCursorList";
import { adminAuditLogPath, type AdminAuditLogEntry } from "@/lib/admin";
import { formatInstant } from "@/lib/format";

function formatAuditAction(action: string): string {
  return action.replaceAll("_", " ");
}

function summarizeTarget(target: Record<string, unknown> | null | undefined): string | null {
  if (!target) return null;
  const parts: string[] = [];
  if (typeof target.username === "string") parts.push(target.username);
  if (typeof target.title === "string" && target.title.trim()) parts.push(target.title.trim());
  if (typeof target.x_handle === "string") parts.push(`@${target.x_handle}`);
  if (typeof target.bluesky_handle === "string") parts.push(`@${target.bluesky_handle}`);
  if (typeof target.resolution === "string") parts.push(`verdict: ${target.resolution}`);
  if (typeof target.deleted_events === "number") parts.push(`${target.deleted_events} drafts`);
  if (
    typeof target.geolocate_cleared === "number" ||
    typeof target.prove_cleared === "number"
  ) {
    const geo = typeof target.geolocate_cleared === "number" ? target.geolocate_cleared : 0;
    const prove = typeof target.prove_cleared === "number" ? target.prove_cleared : 0;
    parts.push(`${geo} geolocate, ${prove} prove cleared`);
  }
  if (typeof target.analysts_notified === "number") {
    parts.push(`${target.analysts_notified} notified`);
  }
  if (parts.length > 0) return parts.join(" · ");
  const fallbackId =
    target.event_id ??
    target.case_id ??
    target.site_id ??
    target.source_id ??
    target.assist_run_id ??
    target.user_id ??
    target.invite_code_id;
  return typeof fallbackId === "string" ? fallbackId.slice(0, 8) : null;
}

export function AdminAuditLogPanel() {
  const [scope, setScope] = useState<"admin" | "all">("admin");
  const buildPath = useCallback(
    (cursor: string | null) => adminAuditLogPath(cursor, scope),
    [scope],
  );
  const walk = useCursorList<AdminAuditLogEntry>(buildPath);
  const { items, loading } = walk;
  const loadError = items.length === 0 ? walk.error : null;

  return (
    <Card as="section">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <SectionEyebrow title="Audit log" margin="none" />
        <SegmentedControl
          aria-label="Audit log scope"
          value={scope}
          onChange={setScope}
          options={[
            { value: "admin", label: "Admin" },
            { value: "all", label: "All events" },
          ]}
        />
      </header>

      {loadError && <ErrorNotice error={loadError} />}
      {loading && <PageLoading variant="compact" className="py-2" />}

      {!loading && !loadError && items.length === 0 && (
        <p className="text-xs text-neutral-500 py-2">No audit entries yet.</p>
      )}

      {items.length > 0 && (
        <ul className="space-y-1.5 list-none">
          {items.map((entry) => {
            const detail = summarizeTarget(entry.target);
            return (
              <li
                key={entry.id}
                className={`${LIST_TILE} flex flex-wrap items-center justify-between gap-2 text-xs`}
              >
                <div className="flex flex-wrap items-center gap-2 min-w-0">
                  <Pill tone="neutral">{formatAuditAction(entry.action)}</Pill>
                  <span className="text-neutral-200 font-medium">
                    {entry.actor_username ?? "system"}
                  </span>
                  {detail && (
                    <span className="text-neutral-400 truncate max-w-md">{detail}</span>
                  )}
                </div>
                <span className="text-neutral-500 tabular-nums shrink-0">
                  {formatInstant(entry.created_at)}
                </span>
              </li>
            );
          })}
        </ul>
      )}

      <LoadMoreRow walk={walk} />
    </Card>
  );
}
