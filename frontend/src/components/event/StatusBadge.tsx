import { MapPin, X } from "lucide-react";
import type { ReactNode } from "react";
import type { EventStatus } from "@/types";
import { DraftPill } from "@/components/records/RecordBadges";
import { Pill } from "@/components/ui/Pill";
import { EVENT_STATUS_META } from "@/lib/eventMeta";

/**
 * The event lifecycle status as a coloured pill: one badge for all three states on the shared
 * `Pill` shape.
 *
 * - `draft` (accent, pen): an imported draft awaiting its owner's review before being vouched
 *   as Geolocated. Uses `DraftPill`, shared with v0 draft sources.
 * - `geolocated` (neutral, pin): a point on the map that a person vouched for (via the form, or by
 *   publishing a reviewed draft). It does not claim independent verification. Neutral keeps
 *   the accent states attention-drawing.
 * - `closed` (neutral, cross): a terminal audit row covering a discarded draft and a retracted
 *   geolocation; the Reason beside it on detail surfaces says which, and the `status` concept's
 *   `?` names both.
 *
 * The badge is a label, never an explanation: what a status means is the `status` concept in
 * [`lib/fieldHelp.ts`](../../lib/fieldHelp.ts), read by the `?` on the Status row and the status
 * filter.
 */
const STATUS_ICON: Record<Exclude<EventStatus, "draft">, ReactNode> = {
  geolocated: <MapPin size={11} />,
  closed: <X size={11} />,
};

export function StatusBadge({ status }: { status: EventStatus }) {
  if (status === "draft") return <DraftPill />;
  const { label, tone } = EVENT_STATUS_META[status];
  return (
    <Pill tone={tone} icon={STATUS_ICON[status]}>
      {label}
    </Pill>
  );
}
