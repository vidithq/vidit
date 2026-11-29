import { FilePen, MapPin, Megaphone, X } from "lucide-react";
import type { ReactNode } from "react";
import type { EventStatus } from "@/types";
import { Pill } from "@/components/ui/Pill";
import { EVENT_STATUS_META } from "@/lib/eventMeta";

/**
 * The event lifecycle status as a coloured pill: one badge for all four states on the shared
 * `Pill` shape.
 *
 * - `requested` (accent, megaphone): an open call to geolocate, the actionable state.
 * - `detected` (accent, pen): an imported draft awaiting its owner's review before being vouched
 *   as Geolocated. Accent-tinted, so it follows the user's palette.
 * - `geolocated` (neutral, pin): a point on the map that a person vouched for (via the form, or by
 *   publishing a reviewed draft). It does not claim independent verification. Neutral keeps
 *   the accent states attention-drawing.
 * - `closed` (neutral, cross): a terminal audit row covering a withdrawn request, a discarded
 *   draft and a retracted geolocation; the Reason beside it on detail surfaces says which, and
 *   the `status` concept's `?` names the three.
 *
 * The badge is a label, never an explanation: what a status means is the `status` concept in
 * [`lib/fieldHelp.ts`](../../lib/fieldHelp.ts), read by the `?` on the Status row and the status
 * filter.
 */
/** The glyph half, which the share card (text only) has no use for. */
const STATUS_ICON: Record<EventStatus, ReactNode> = {
  requested: <Megaphone size={11} />,
  detected: <FilePen size={11} />,
  geolocated: <MapPin size={11} />,
  closed: <X size={11} />,
};

export function StatusBadge({ status }: { status: EventStatus }) {
  const { label, tone } = EVENT_STATUS_META[status];
  return (
    <Pill tone={tone} icon={STATUS_ICON[status]}>
      {label}
    </Pill>
  );
}
