"use client";

import { Fragment, useState, type ReactNode } from "react";
import Link from "next/link";
import { MoreHorizontal, SquarePen } from "lucide-react";

import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { allApprovalsPath, type ApprovalList } from "@/lib/approvals";
import { COLLECTABLE_STATUSES } from "@/lib/cases";
import { readError, type ReadableError } from "@/lib/errors";
import { eventVersioned, hasPublishedRecord } from "@/lib/events";
import type { Concept } from "@/lib/fieldHelp";
import { answerGeolocatorInvite, creditedAuthors, removeGeolocator } from "@/lib/geolocatorCredit";
import { downloadEventOsa, isEventOsaExportable, type OsaExportFormat } from "@/lib/osa";
import { eventEditHref, eventHref } from "@/lib/routes";
import { AddToCasePanel } from "@/components/cases/AddToCasePanel";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { IconLink } from "@/components/ui/IconLink";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { FieldHelp } from "@/components/ui/FieldHelp";
import { Popover } from "@/components/ui/Popover";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { WithheldBanner } from "@/components/WithheldBanner";
import { GeolocatorInviteCard } from "@/components/event/GeolocatorCredit";
import type { EventShellActions } from "@/components/event/EventShell";
import { useEventApprovals } from "@/components/event/EventApprovals";
import { InviteAnswerButtons } from "@/components/records/InviteAnswerButtons";
import { VersionSelector } from "@/components/records/VersionSelector";
import { useReportContent } from "@/components/report/useReportContent";
import { useEventSites } from "@/components/sites/useEventSites";
import { ShareControl } from "@/components/share/ShareControl";
import type { EventDetail } from "@/types";
import { ErrorNotice } from "@/components/ui/ErrorNotice";

/**
 * The controls of one event, assembled once so no surface hand-assembles a row and controls can't
 * drift between them. The order and the audience of each control are in `docs/design.md` (Event
 * actions and approvals).
 *
 * The hook returns nodes rather than rendering them because the actions and the report form land
 * in different zones. Called before a surface's early returns, with `event` null
 * while the row loads, so hook order is stable.
 */

/** Which detail page is asking, which is what selects the controls. */
export type ActionSurface = "event" | "request";

interface EventActionsOptions {
  /** The row to act on. Null while it loads: every node comes back null. */
  event: EventDetail | null;
  surface: ActionSurface;
  /** Runs after a write that changes the row (a credit change, an answered invitation). */
  onChanged?: () => void;
}

interface EventActions {
  /** The withheld banner, the geolocator invitation's card, the report form, a dialog, and the
   *  receipt a sent report leaves, for under the header. */
  panels: ReactNode;
  /** The actions block: the row, pinned; the approvals under it. */
  actions: EventShellActions | undefined;
  /** The event page's Sites block, for the side column. */
  sites: ReactNode;
}

export function useEventActions({ event, surface, onChanged }: EventActionsOptions): EventActions {
  const { user } = useAuth();
  // The report control is its own state machine (works signed out, outlives other actions).
  const report = useReportContent("event", event?.id ?? "");

  // The event page serves the published record: the version selector, credit, approvals, sites
  // and Add to case belong to it. The request page carries Geolocate instead.
  const onEventPage = surface === "event";
  const isAuthor = !!event && user?.id === event.owner.id;
  const isGeolocator = !!event && event.geolocators.some((g) => g.id === user?.id);
  // Mirrors backend geolocator_credit._require_published; change both.
  const sharesCredit = onEventPage && event?.status === "geolocated";
  // The event read says whether the reader holds an invitation; an answer hides the card at
  // once, before the caller's refetch lands.
  const [answeredFor, setAnsweredFor] = useState<string | null>(null);
  const showsApprovals = !!event && onEventPage && hasPublishedRecord(event);
  const approvals = useApiResource<ApprovalList>(
    showsApprovals ? allApprovalsPath(event.id) : null,
  );
  const eventApprovals = useEventApprovals(showsApprovals ? event : null, approvals);
  const sites = useEventSites(onEventPage ? event : null);

  if (!event) {
    return { panels: null, actions: undefined, sites: null };
  }

  const isOpenRequest = event.status === "requested";
  // The owner edits an open request (overwriting it), a detection, or a published geolocation
  // (adding a version). A closed row has no owner edit.
  const canEdit = isAuthor && event.status !== "closed";
  // The two worked statuses only, the set a case may hold
  // (`services/event_filters.collectable_events`).
  const canCollect =
    (isAuthor || isGeolocator) && onEventPage && COLLECTABLE_STATUSES.includes(event.status);
  // The owner manages credit on the edit page; a co-geolocator reads it and leaves here.
  const canSeeCredit = !isAuthor && isGeolocator && sharesCredit;
  const invited =
    sharesCredit && !isAuthor && !isGeolocator && event.viewer_invite_pending === true &&
    answeredFor !== event.id;
  // Reporting your own event says nothing an edit or a close could not.
  const canReport = !isAuthor;
  // Mirrors backend `services/osa/export._can_export_event` plus exportability checks.
  const canSeePrivateExport = isAuthor || isGeolocator || Boolean(user?.is_admin);
  const canExport =
    onEventPage &&
    isEventOsaExportable(event) &&
    (event.status === "geolocated" || canSeePrivateExport);
  // The asker's Edit opens the same form, so the asker gets Edit alone.
  const canGeolocate = !onEventPage && isOpenRequest && !canEdit;

  const reportAction = canReport ? report.open : null;
  const hasSecondaryActions =
    canCollect ||
    sites.linkPanel !== null ||
    canSeeCredit ||
    eventApprovals.requestPanel !== null ||
    canExport ||
    reportAction !== null;

  const controls = [
    onEventPage && hasPublishedRecord(event) && (
      <VersionSelector key="versions" record={eventVersioned(event)} selected={event.version_no} />
    ),
    canEdit && (
      // A published record is corrected by adding a version, a request is overwritten: the
      // tooltip says which, so "Edit" never reads as an in-place rewrite of a published record.
      <IconLink
        key="edit"
        href={eventEditHref(event.id)}
        label="Edit"
        title={event.status === "geolocated" ? "Edit (saves a new version)" : undefined}
        icon={<SquarePen size={14} />}
      />
    ),
    // A `detected` row is still editable by its owner, so a shared link's content may change.
    <ShareControl
      key="share"
      path={eventHref(event.id)}
      title={event.title}
      caveat={event.status === "detected" ? "Draft and may still change." : undefined}
    />,
    // Keyed by the row: this hook survives a client navigation between rows, and the next row
    // must not open with the previous one's popover or sub-panel open.
    hasSecondaryActions && (
      <EventMoreActions
        key={`more-${event.id}`}
        event={event}
        canCollect={canCollect}
        linkSitePanel={sites.linkPanel}
        canSeeCredit={canSeeCredit}
        requestApprovalPanel={eventApprovals.requestPanel}
        canExport={canExport}
        onReport={reportAction}
        onChanged={onChanged}
      />
    ),
    eventApprovals.answer && <Fragment key="approve">{eventApprovals.answer}</Fragment>,
    invited && (
      <InviteAnswerButtons
        key="invite"
        answer={(choice) => answerGeolocatorInvite(event.id, choice)}
        onAnswered={() => {
          setAnsweredFor(event.id);
          onChanged?.();
        }}
      />
    ),
    // `max-sm:pr-2`: the `?` grows its tap area 8px past its glyph on a phone, which stays inside
    // the row's right edge.
    canGeolocate && (
      <span key="geolocate" className="inline-flex items-center gap-1.5 max-sm:pr-2">
        <Link href={eventEditHref(event.id)} className={buttonClasses("primary")}>
          <ActionIcon action="geolocate" />
          Geolocate
        </Link>
        <FieldHelp concept="geolocate_request" />
      </span>
    ),
  ].filter(Boolean);

  return {
    panels: (event.hidden_at || invited || canReport) && (
      <>
        {event.hidden_at && <WithheldBanner since={event.hidden_at} noun="event" />}
        {invited && <GeolocatorInviteCard event={event} />}
        {canReport && report.panel}
      </>
    ),
    actions: {
      pinned: controls.length > 0 && (
        <div
          role="group"
          aria-label="Event actions"
          className="flex flex-wrap items-center justify-end gap-1.5"
        >
          {controls}
        </div>
      ),
      below: eventApprovals.summary,
    },
    sites: sites.block,
  };
}

type MoreActionsView = "menu" | "case" | "site" | "credit" | "approval";

const PANEL_CLASSES: Record<MoreActionsView, string> = {
  menu: "w-56 space-y-1 p-1.5",
  case: "w-72 space-y-2 p-2",
  credit: "w-72 space-y-2 p-2",
  site: "w-96 max-h-[min(36rem,calc(100dvh-2rem))] overflow-y-auto space-y-3 p-3",
  approval: "w-96 max-h-[min(36rem,calc(100dvh-2rem))] overflow-y-auto space-y-3 p-3",
};

function SubPanelHeader({
  title,
  concept,
  onBack,
}: {
  title: string;
  concept?: Concept;
  onBack: () => void;
}) {
  return (
    <div className="space-y-2">
      <Button action="previous" variant="ghost" onClick={onBack} className="-ml-2 px-2 py-1">
        More actions
      </Button>
      <SectionEyebrow title={title} concept={concept} margin="none" />
    </div>
  );
}

function EventMoreActions({
  event,
  canCollect,
  linkSitePanel,
  canSeeCredit,
  requestApprovalPanel,
  canExport,
  onReport,
  onChanged,
}: {
  event: EventDetail;
  canCollect: boolean;
  linkSitePanel: ((onDone: () => void) => ReactNode) | null;
  canSeeCredit: boolean;
  requestApprovalPanel: ((onDone: () => void) => ReactNode) | null;
  canExport: boolean;
  onReport: (() => void) | null;
  onChanged?: () => void;
}) {
  const [view, setView] = useState<MoreActionsView>("menu");
  const [exportBusy, setExportBusy] = useState<OsaExportFormat | null>(null);
  const [exportError, setExportError] = useState<ReadableError | null>(null);

  const reset = () => {
    setView("menu");
    setExportError(null);
  };

  const runExport = async (format: OsaExportFormat, close: () => void) => {
    if (exportBusy) return;
    setExportBusy(format);
    setExportError(null);
    try {
      await downloadEventOsa(event.id, format);
      close();
    } catch (err: unknown) {
      setExportError(readError(err));
    } finally {
      setExportBusy(null);
    }
  };

  return (
    <Popover
      label="More actions"
      icon={<MoreHorizontal size={14} />}
      align="end"
      panelClassName={PANEL_CLASSES[view]}
      locked={exportBusy !== null}
      onOpen={reset}
      onClose={reset}
    >
      {(close) => {
        if (view === "case") {
          return (
            <>
              <SubPanelHeader title="Add to case" onBack={() => setView("menu")} />
              <AddToCasePanel eventId={event.id} />
            </>
          );
        }
        if (view === "site" && linkSitePanel) {
          return (
            <>
              <SubPanelHeader title="Link site" onBack={() => setView("menu")} />
              {linkSitePanel(close)}
            </>
          );
        }
        if (view === "credit") {
          return (
            <>
              <SubPanelHeader
                title="Geolocators"
                concept="geolocators"
                onBack={() => setView("menu")}
              />
              <GeolocatorsPanel event={event} onChanged={() => onChanged?.()} />
            </>
          );
        }
        if (view === "approval" && requestApprovalPanel) {
          return (
            <>
              <SubPanelHeader title="Request approval" onBack={() => setView("menu")} />
              {requestApprovalPanel(close)}
            </>
          );
        }
        return (
          <>
            {canCollect && (
              <Button
                action="collect"
                variant="ghost"
                fullWidth
                onClick={() => setView("case")}
                className="justify-start"
              >
                Add to case
              </Button>
            )}
            {linkSitePanel && (
              <Button
                action="link"
                variant="ghost"
                fullWidth
                onClick={() => setView("site")}
                className="justify-start"
              >
                Link site
              </Button>
            )}
            {canSeeCredit && (
              <Button
                action="geolocators"
                variant="ghost"
                fullWidth
                onClick={() => setView("credit")}
                className="justify-start"
              >
                Geolocators
              </Button>
            )}
            {requestApprovalPanel && (
              <Button
                action="askApproval"
                variant="ghost"
                fullWidth
                onClick={() => setView("approval")}
                className="justify-start"
              >
                Request approval
              </Button>
            )}
            {canExport && (
              <>
                <Button
                  action="export"
                  variant="ghost"
                  fullWidth
                  disabled={exportBusy !== null}
                  onClick={() => void runExport("json", close)}
                  className="justify-start"
                >
                  {exportBusy === "json" ? "Downloading…" : "Export OSA (.osa.json)"}
                </Button>
                <Button
                  action="export"
                  variant="ghost"
                  fullWidth
                  disabled={exportBusy !== null}
                  onClick={() => void runExport("zip", close)}
                  className="justify-start"
                >
                  {exportBusy === "zip" ? "Downloading…" : "Export OSA (.osa.zip)"}
                </Button>
              </>
            )}
            {onReport && (
              <Button
                action="report"
                variant="dangerGhost"
                fullWidth
                onClick={() => {
                  close();
                  onReport();
                }}
                className="justify-start"
              >
                Report
              </Button>
            )}
            {exportError && <ErrorNotice error={exportError} className="px-2.5 py-2 text-xs" />}
          </>
        );
      }}
    </Popover>
  );
}

/** One credited analyst. The reader's own row carries **Leave**, which takes their credit away,
 * so it confirms in place. */
function CreditRow({
  author,
  leave,
}: {
  author: { username: string; avatar_url?: string | null };
  leave?: { run: () => void; disabled: boolean };
}) {
  return (
    <div className="flex items-center justify-between gap-2 py-2">
      <AuthorByline author={author} avatar className="text-sm min-w-0" />
      {leave && (
        <ConfirmButton
          action="leave"
          label="Leave"
          onConfirm={leave.run}
          disabled={leave.disabled}
        />
      )}
    </div>
  );
}

/**
 * The geolocators of a published event, owner first, as a co-geolocator reads them, with
 * **Leave** on their own row. Credit grants no edit right, so nothing else here acts on the
 * event.
 */
function GeolocatorsPanel({ event, onChanged }: { event: EventDetail; onChanged: () => void }) {
  const { user } = useAuth();
  const leave = useMutation((name: string) => removeGeolocator(event.id, name), {
    fallback: "Failed to update the geolocators",
    onSuccess: onChanged,
  });
  return (
    <div className="space-y-4">
      <div className="divide-y divide-neutral-800">
        {creditedAuthors(event).map((author) => (
          <CreditRow
            key={author.id}
            author={author}
            leave={
              author.username === user?.username
                ? { run: () => void leave.run(author.username), disabled: leave.loading }
                : undefined
            }
          />
        ))}
      </div>
      {leave.error && (
        <ErrorNotice error={leave.error} />
      )}
    </div>
  );
}
