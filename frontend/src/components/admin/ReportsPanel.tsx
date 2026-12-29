"use client";

import { useCallback, useState } from "react";
import Link from "next/link";

import {
  reportsPath,
  resolveReport,
  type ContentReportList,
  type ContentReportResolution,
} from "@/lib/admin";
import { caseHref } from "@/lib/cases";
import { siteHref } from "@/lib/sites";
import { assistRunDisplayTitle } from "@/lib/assist";
import {
  REPORT_REASON_LABELS,
  REPORT_RESOLUTION_NOTE_MAX_LEN,
  type ContentReport,
} from "@/lib/reports";
import { formatInstant } from "@/lib/format";
import { useCursorList } from "@/hooks/useCursorList";
import { useMutation } from "@/hooks/useMutation";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { Input } from "@/components/ui/Input";
import { LoadMoreRow } from "@/components/ui/LoadMoreRow";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { LIST_TILE } from "@/components/ui/form-styles";
import { TEXT_LINK } from "@/components/ui/styles";
import { assistRunHref, eventHref, sourceHref } from "@/lib/routes";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { PageLoading } from "@/components/ui/PageShell";

/**
 * The moderation queue: every content report, open first and newest first within each group (the
 * API owns the order). Resolved rows stay, so the queue doubles as the record of what was reported
 * and decided.
 *
 * A report names an event, a case, a site, a source or an assist run. Every row prints the title or name and the owner
 * it came back with, so two items with the same title stay apart.
 *
 * Each open row carries the verdicts its target can take. `hidden` withholds the target from every
 * public read, so it confirms in place, as on the event actions panel. `Mark graphic` is
 * event-only (the flag is an event column): a case, site or assist run row doesn't offer it and the API
 * answers 409 `report_verdict_not_applicable`. Each is recoverable: the event through the event
 * actions panel beside this one, the case through the admin takedown, and the site through
 * **Restore** on its page.
 *
 * A report whose target was since deleted survives the deletion: the row says the target is gone
 * instead of linking, and offers Dismiss alone (every other verdict gets 409
 * `report_target_gone`).
 *
 * A case its owner deleted while a report on it was open is still here in full: the row marks
 * it "Deleted by its owner" and takes the normal verdicts. Resolving its last open report, by any
 * verdict, erases it.
 */

const PER_PAGE = 20;

// Bucket labels are the reporter-facing ones (`REPORT_REASON_LABELS`). The verdicts are this
// surface's vocabulary, keyed by the generated union so a new backend value fails `tsc` here
// instead of rendering a raw enum string.
const RESOLUTION_LABELS: Record<ContentReportResolution, string> = {
  marked_graphic: "Marked graphic",
  hidden: "Withheld",
  dismissed: "Dismissed",
};

function ReportRow({
  report,
  onResolved,
}: {
  report: ContentReport;
  onResolved: () => void;
}) {
  const [resolutionNote, setResolutionNote] = useState("");
  const resolveMutation = useMutation(
    (resolution: ContentReportResolution) =>
      resolveReport(report.id, resolution, resolutionNote),
    { fallback: "Resolve failed", onSuccess: onResolved },
  );

  const open = report.resolved_at === null;
  const busy = resolveMutation.loading;
  // Which kind of row this is. A report names one target, so at most one is set; none once the target was deleted.
  const event = report.event ?? null;
  const reportedCase = report.case ?? null;
  const site = report.site ?? null;
  const reportedSource = report.source ?? null;
  const run = report.assist_run ?? null;
  const isEvent = report.event_id !== null;
  const targetGone =
    !isEvent && reportedCase === null && site === null && reportedSource === null && run === null;
  const ownerDeleted = Boolean(reportedCase?.deleted_at);
  const noun = isEvent
    ? "event"
    : site
      ? "site"
      : reportedSource
        ? "source"
        : run
          ? "assist run"
          : "case";

  return (
    <li className={`${LIST_TILE} space-y-2`}>
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <Pill tone={open ? "accent" : "neutral"}>
          {open ? "Open" : (report.resolution && RESOLUTION_LABELS[report.resolution])}
        </Pill>
        <span className="text-neutral-300 font-medium">
          {REPORT_REASON_LABELS[report.reason]}
        </span>
        <span className="text-neutral-500">{formatInstant(report.created_at)}</span>
        <span className="text-neutral-500">
          {report.reporter_id ? "signed in" : "anonymous"}
        </span>
        {event && (
          <>
            <Link href={eventHref(event.id)} className={TEXT_LINK}>
              {event.title}
            </Link>
            <AuthorByline author={event.owner} size="xs" />
          </>
        )}
        {reportedCase && (
          <>
            <Link href={caseHref(reportedCase.id)} className={TEXT_LINK}>
              {reportedCase.title}
            </Link>
            <AuthorByline author={reportedCase.owner} size="xs" />
          </>
        )}
        {site && (
          <>
            <Link href={siteHref(site.id)} className={TEXT_LINK}>
              {site.name}
            </Link>
            <AuthorByline author={site.owner} size="xs" />
          </>
        )}
        {reportedSource && (
          <>
            <Link href={sourceHref(reportedSource.id)} className={TEXT_LINK}>
              {reportedSource.title.trim() || "Source"}
            </Link>
            {reportedSource.owner && <AuthorByline author={reportedSource.owner} size="xs" />}
          </>
        )}
        {run && (
          <>
            <Link href={assistRunHref(run.id)} className={TEXT_LINK}>
              {assistRunDisplayTitle(run)}
            </Link>
            <AuthorByline author={run.author} size="xs" />
          </>
        )}
        {ownerDeleted && (
          <Pill title="Erased once no open report names it">Deleted by its owner</Pill>
        )}
        {targetGone && (
          <span className="text-neutral-500">Reported item deleted</span>
        )}
      </div>

      {(report.reporter_name || report.reporter_email) && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-neutral-400">
          {report.reporter_name && (
            <span className="text-neutral-200">{report.reporter_name}</span>
          )}
          {report.reporter_email && (
            <span className="font-mono text-neutral-400">{report.reporter_email}</span>
          )}
          {report.good_faith_confirmed && (
            <Pill tone="neutral">Good faith</Pill>
          )}
        </div>
      )}

      {report.details && (
        <p className="text-xs text-neutral-400 whitespace-pre-wrap [overflow-wrap:anywhere]">
          {report.details}
        </p>
      )}

      {report.resolution_note && (
        <p className="text-xs text-neutral-500 whitespace-pre-wrap [overflow-wrap:anywhere]">
          Moderator note: {report.resolution_note}
        </p>
      )}

      {resolveMutation.error && <ErrorNotice error={resolveMutation.error} />}

      {open && (
        <div className="space-y-2">
          <Input
            variant="compact"
            aria-label="Resolution note"
            maxLength={REPORT_RESOLUTION_NOTE_MAX_LEN}
            value={resolutionNote}
            onChange={(e) => setResolutionNote(e.target.value)}
            placeholder={
              report.reporter_email
                ? "Optional note included in the decision email"
                : "Optional resolution note"
            }
          />
          <div className="flex flex-wrap items-center gap-2">
            {(report.event_id !== null || reportedSource !== null) && (
              <Button
                action="graphic"
                variant="secondary"
                disabled={busy}
                onClick={() => void resolveMutation.run("marked_graphic")}
              >
                Mark graphic
              </Button>
            )}
            {!targetGone && (
              <ConfirmButton
                action="hide"
                label={`Withhold the ${noun}`}
                disabled={busy}
                onConfirm={() => resolveMutation.run("hidden")}
              />
            )}
            <Button
              action="dismiss"
              variant="ghost"
              disabled={busy}
              onClick={() => void resolveMutation.run("dismissed")}
            >
              Dismiss
            </Button>
          </div>
        </div>
      )}
    </li>
  );
}

// `/admin/reports` is offset-paged, so the walk's cursor is the next page number.
const reportRows = (list: ContentReportList) => list.items;
const nextReportsPage = ({ items: list }: { items: ContentReportList }) =>
  list.page * list.per_page < list.total ? String(list.page + 1) : null;

export function ReportsPanel() {
  const [filter, setFilter] = useState<"all" | "open">("all");
  const reportsPage = useCallback(
    (cursor: string | null) =>
      reportsPath(cursor === null ? 1 : Number(cursor), PER_PAGE, {
        openOnly: filter === "open",
      }),
    [filter],
  );
  const walk = useCursorList<ContentReport, ContentReportList>(
    reportsPage,
    reportRows,
    nextReportsPage
  );
  const { items: reports, loading, reload } = walk;
  // A failed later page shows in the load-more row; only a failed first page leaves no rows.
  const error = reports.length === 0 ? walk.error : null;

  return (
    <Card as="section">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <SectionEyebrow title="Content reports" margin="none" />
          <p className="text-xs text-neutral-500 mt-0.5">
            Open reports first. Mark an event or source graphic, withhold the item, or dismiss.
          </p>
        </div>
        <SegmentedControl<"all" | "open">
          aria-label="Filter reports"
          value={filter}
          onChange={setFilter}
          options={[
            { value: "all", label: "All" },
            { value: "open", label: "Open only" },
          ]}
        />
      </header>

      {error && <ErrorNotice error={error} />}
      {loading && <PageLoading variant="compact" className="py-2" />}

      {!loading && !error && reports.length === 0 && (
        <p className="text-xs text-neutral-500 py-2">
          {filter === "open" ? "No open reports." : "No reports yet."}
        </p>
      )}

      {reports.length > 0 && (
        <ul className="space-y-2">
          {reports.map((report) => (
            // A verdict moves its row out of the open group and shifts every offset after it, so
            // the walk restarts.
            <ReportRow key={report.id} report={report} onResolved={reload} />
          ))}
        </ul>
      )}

      <LoadMoreRow walk={walk} />
    </Card>
  );
}
