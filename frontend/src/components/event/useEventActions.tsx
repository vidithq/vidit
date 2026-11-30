"use client";

import { Fragment, useState, type ReactNode } from "react";
import Link from "next/link";
import { SquarePen } from "lucide-react";

import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { allApprovalsPath, type ApprovalList } from "@/lib/approvals";
import { COLLECTABLE_STATUSES } from "@/lib/cases";
import { eventVersioned, hasPublishedRecord } from "@/lib/events";
import { answerGeolocatorInvite } from "@/lib/geolocatorCredit";
import { downloadEventOsa, isEventOsaExportable } from "@/lib/osa";
import { eventEditHref, eventHref } from "@/lib/routes";
import { AddToCasePanel } from "@/components/cases/AddToCasePanel";
import { ACTION_ICONS, ActionIcon, buttonClasses } from "@/components/ui/Button";
import { IconLink } from "@/components/ui/IconLink";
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
  /** Runs after a write that changes the row (an answered invitation). */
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

  // The event page serves the published record: the version selector, approvals, sites,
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

  const controls = [
    onEventPage && hasPublishedRecord(event) && (
      <VersionSelector key="versions" record={eventVersioned(event)} selected={event.version_no} />
    ),
    // Keyed by the row: this hook survives a client navigation between rows, and the next row
    // must not open with the previous one's popover open.
    canCollect && (
      <Popover
        key={`collect-${event.id}`}
        label="Add to case"
        icon={<ACTION_ICONS.collect size={14} />}
        align="end"
      >
        {() => (
          <>
            <SectionEyebrow title="Add to case" margin="none" />
            <AddToCasePanel eventId={event.id} />
          </>
        )}
      </Popover>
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
    canGeolocate && (
      <span key="geolocate" className="inline-flex items-center gap-1.5">
        <Link href={eventEditHref(event.id)} className={buttonClasses("primary")}>
          <ActionIcon action="geolocate" />
          Geolocate
        </Link>
        <FieldHelp concept="geolocate_request" />
      </span>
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
      key={`share-${event.id}`}
      path={eventHref(event.id)}
      title={event.title}
      caveat={event.status === "detected" ? "Draft and may still change." : undefined}
      onExport={canExport ? (format) => downloadEventOsa(event.id, format) : undefined}
    />,
    canReport && <Fragment key="report">{report.trigger}</Fragment>,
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
