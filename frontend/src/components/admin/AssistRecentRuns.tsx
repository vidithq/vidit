"use client";

import Link from "next/link";

import { Card } from "@/components/ui/Card";
import { PageLoading } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { LIST_TILE } from "@/components/ui/form-styles";
import { TEXT_LINK } from "@/components/ui/styles";
import type { AssistStats } from "@/lib/admin";
import {
  ASSIST_MODE_LABELS,
  assistStatusBadge,
  formatAssistDuration,
} from "@/lib/assist";
import { formatDate, formatUsd } from "@/lib/format";
import { assistRunHref, profileHref } from "@/lib/routes";

/** The admin page's right rail: the latest assist runs of every account. `null` while they load. */
export function AssistRecentRuns({ runs }: { runs: AssistStats["recent_runs"] | null }) {
  return (
    <Card as="section" dense>
      <SectionEyebrow title="Recent assist runs" margin="none" />
      {runs === null ? (
        <PageLoading variant="compact" />
      ) : runs.length === 0 ? (
        <p className="text-sm text-neutral-500">No runs yet.</p>
      ) : (
        <div className="space-y-1.5">
          {runs.map((run) => {
            const badge = assistStatusBadge(run.status, run.outcome, run.mode);
            const dur = formatAssistDuration(run.duration_s);
            return (
              <div key={run.id} className={`${LIST_TILE} space-y-1.5`}>
                <div className="min-w-0">
                  <Link
                    href={assistRunHref(run.id)}
                    className={`block truncate text-sm font-medium ${TEXT_LINK}`}
                  >
                    {run.title?.trim() || `${ASSIST_MODE_LABELS[run.mode]} run`}
                  </Link>
                  <p className="truncate text-xs text-neutral-500">
                    <Link
                      href={profileHref(run.author_username)}
                      className="hover:text-neutral-300 hover:underline"
                    >
                      {run.author_username}
                    </Link>
                    {" · "}
                    {ASSIST_MODE_LABELS[run.mode]}
                    {" · "}
                    {formatDate(run.created_at)}
                  </p>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Pill tone={badge.tone}>{badge.label}</Pill>
                  <div className="flex items-center gap-2">
                    {dur && (
                      <span className="font-mono text-xs text-neutral-500 tabular-nums">{dur}</span>
                    )}
                    {run.cost_usd !== null && run.cost_usd !== undefined && (
                      <span className="font-mono text-xs text-neutral-300 tabular-nums">
                        {formatUsd(run.cost_usd)}
                      </span>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </Card>
  );
}
