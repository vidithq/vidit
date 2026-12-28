"use client";

import { useCallback, useState } from "react";
import Link from "next/link";

import { Card } from "@/components/ui/Card";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { Input, Select } from "@/components/ui/Input";
import { LoadMoreRow } from "@/components/ui/LoadMoreRow";
import { PageLoading } from "@/components/ui/PageShell";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { LABEL_TEXT } from "@/components/ui/form-styles";
import { TEXT_LINK } from "@/components/ui/styles";
import { useCursorList } from "@/hooks/useCursorList";
import {
  adminAssistRunsPath,
  type AdminAssistRunsFilter,
  type AssistRunSummary,
} from "@/lib/admin";
import {
  ASSIST_MODE_LABELS,
  ASSIST_SOURCE_KIND_LABELS,
  assistStatusBadge,
  formatAssistDuration,
} from "@/lib/assist";
import { formatDate, formatInstant, formatUsd } from "@/lib/format";
import { assistRunHref, eventHref, profileHref } from "@/lib/routes";

type StatusFilter = NonNullable<AdminAssistRunsFilter["status"]>;
type ModeFilter = NonNullable<AdminAssistRunsFilter["mode"]>;
type OutcomeFilter = NonNullable<AdminAssistRunsFilter["outcome"]>;

export function AdminAssistRunsTable() {
  const [status, setStatus] = useState<StatusFilter>("");
  const [mode, setMode] = useState<ModeFilter>("");
  const [outcome, setOutcome] = useState<OutcomeFilter>("");
  const [author, setAuthor] = useState("");

  const buildPath = useCallback(
    (cursor: string | null) =>
      adminAssistRunsPath(cursor, {
        status,
        mode,
        outcome: status === "" || status === "succeeded" ? outcome : "",
        author,
      }),
    [status, mode, outcome, author],
  );
  const walk = useCursorList<AssistRunSummary>(buildPath);
  const { items: runs, loading } = walk;
  const loadError = runs.length === 0 ? walk.error : null;

  return (
    <Card as="section">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <SectionEyebrow title="Assist runs" margin="none" />
        <SegmentedControl<StatusFilter>
          aria-label="Filter runs by status"
          value={status}
          onChange={(next) => {
            setStatus(next);
            if (next !== "" && next !== "succeeded") setOutcome("");
          }}
          options={[
            { value: "", label: "All" },
            { value: "active", label: "Active" },
            { value: "succeeded", label: "Done" },
            { value: "failed", label: "Failed", tone: "danger" },
            { value: "cancelled", label: "Cancelled" },
          ]}
        />
      </header>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        <Select
          variant="compact"
          aria-label="Filter by mode"
          value={mode}
          onChange={(e) => setMode(e.target.value as ModeFilter)}
        >
          <option value="">All modes</option>
          <option value="geolocate">Geolocate</option>
          <option value="prove">Build proof</option>
        </Select>
        <Select
          variant="compact"
          aria-label="Filter by outcome"
          value={outcome}
          disabled={status !== "" && status !== "succeeded"}
          onChange={(e) => setOutcome(e.target.value as OutcomeFilter)}
        >
          <option value="">All outcomes</option>
          <option value="place">Place found / Proof built</option>
          <option value="area">Search lead</option>
          <option value="multiple_locations">Multiple locations</option>
          <option value="none">Not found / No match</option>
        </Select>
        <Input
          variant="compact"
          type="text"
          aria-label="Filter by analyst username"
          placeholder="Filter by analyst"
          value={author}
          onChange={(e) => setAuthor(e.target.value)}
        />
      </div>

      {loadError && <ErrorNotice error={loadError} />}

      <div className="relative overflow-x-auto">
        <table className="w-full text-left">
          <thead>
            <tr className={LABEL_TEXT}>
              <th className="py-2 pr-3 font-medium">Run</th>
              <th className="py-2 pr-3 font-medium">Analyst</th>
              <th className="py-2 pr-3 font-medium">Mode</th>
              <th className="py-2 pr-3 font-medium">Result</th>
              <th className="py-2 pr-3 font-medium">Event</th>
              <th className="py-2 pr-3 font-medium text-right">Duration</th>
              <th className="py-2 pr-3 font-medium text-right">Cost</th>
              <th className="py-2 font-medium text-right">Created</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td colSpan={8} className="py-4 text-center">
                  <PageLoading variant="compact" />
                </td>
              </tr>
            ) : runs.length === 0 ? (
              <tr>
                <td colSpan={8} className="py-4 text-center text-xs text-neutral-500">
                  No runs match these filters.
                </td>
              </tr>
            ) : (
              runs.map((run) => {
                const badge = assistStatusBadge(run.status, run.outcome, run.mode);
                const dur = formatAssistDuration(run.duration_s);
                return (
                  <tr
                    key={run.id}
                    className="border-b border-neutral-800 last:border-0 align-top"
                  >
                    <td className="py-2 pr-3 max-w-xs">
                      <Link
                        href={assistRunHref(run.id)}
                        className={`block truncate text-sm font-medium ${TEXT_LINK}`}
                      >
                        {run.title?.trim() || `${ASSIST_MODE_LABELS[run.mode]} run`}
                      </Link>
                      {run.status === "failed" && run.error_message && (
                        <p className="mt-0.5 truncate text-[11px] text-red-400" title={run.error_message}>
                          {run.error_message}
                        </p>
                      )}
                    </td>
                    <td className="py-2 pr-3 text-xs text-neutral-300 whitespace-nowrap">
                      <Link
                        href={profileHref(run.author_username)}
                        className="hover:text-neutral-100 hover:underline"
                      >
                        {run.author_username}
                      </Link>
                    </td>
                    <td className="py-2 pr-3 text-xs text-neutral-400 whitespace-nowrap">
                      {ASSIST_MODE_LABELS[run.mode]}
                      <span className="text-neutral-600">
                        {" · "}
                        {ASSIST_SOURCE_KIND_LABELS[run.source_kind]}
                      </span>
                    </td>
                    <td className="py-2 pr-3 whitespace-nowrap">
                      <Pill tone={badge.tone}>{badge.label}</Pill>
                    </td>
                    <td className="py-2 pr-3 text-xs whitespace-nowrap">
                      {run.published_event_id && run.published_event_status === "geolocated" ? (
                        <Link href={eventHref(run.published_event_id)} className={TEXT_LINK}>
                          Published
                        </Link>
                      ) : run.published_event_id && run.published_event_status === "draft" ? (
                        <Link
                          href={eventHref(run.published_event_id)}
                          className="text-neutral-300 hover:text-neutral-100 hover:underline"
                        >
                          Draft
                        </Link>
                      ) : run.published_event_id && run.published_event_status === "closed" ? (
                        <Link
                          href={eventHref(run.published_event_id)}
                          className="text-neutral-500 hover:text-neutral-300 hover:underline"
                        >
                          Closed
                        </Link>
                      ) : (
                        <span className="text-neutral-600">None</span>
                      )}
                    </td>
                    <td className="py-2 pr-3 font-mono text-xs text-neutral-400 text-right tabular-nums whitespace-nowrap">
                      {dur ?? "N/A"}
                    </td>
                    <td className="py-2 pr-3 font-mono text-xs text-neutral-200 text-right tabular-nums whitespace-nowrap">
                      {run.cost_usd !== null && run.cost_usd !== undefined
                        ? formatUsd(run.cost_usd)
                        : "N/A"}
                    </td>
                    <td
                      className="py-2 text-xs text-neutral-500 text-right tabular-nums whitespace-nowrap"
                      title={formatInstant(run.created_at)}
                    >
                      {formatDate(run.created_at)}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      <LoadMoreRow walk={walk} />
    </Card>
  );
}
