import { OriginInline } from "@/components/event/OriginBadge";
import type { ItemData } from "@/components/ui/Item";
import { Pill } from "@/components/ui/Pill";
import { SourceLabel } from "@/components/ui/SourceLabel";
import type { DetectionReadiness } from "@/lib/eventMeta";
import { batchCompletionBlockers } from "@/lib/events";
import { formatDate } from "@/lib/format";
import { eventItem } from "@/components/items";
import { detectionsQueueHref } from "@/lib/routes";
import { firstSourceUrl } from "@/lib/sources";
import type { EventDetail } from "@/types";

/** The queue's one filter, answered by the server over the whole queue. */
export const DETECTION_FILTERS: { value: DetectionReadiness; label: string }[] = [
  { value: "all", label: "All" },
  { value: "ready", label: "Ready" },
  { value: "incomplete", label: "Incomplete" },
];

/** The empty line per filter, naming the set that came back empty. */
export const DETECTION_EMPTY: Record<DetectionReadiness, string> = {
  all: "Nothing left to review.",
  ready: "No ready drafts.",
  incomplete: "No incomplete drafts.",
};

/** The badge text for an incomplete draft, in the queue filter's word. One missing piece is
 * named (the common case, and it tells the analyst whether it is worth opening); several collapse
 * to a count, since joined names outgrew the row and the edit form names them in place. */
export function incompleteLabel(blockers: string[]): string {
  return blockers.length === 1
    ? `Incomplete: ${blockers[0]}`
    : `Incomplete: ${blockers.length} pieces`;
}

/**
 * One draft of the Drafts queue as an item: the event's anatomy, with the source host and
 * the origin after the place, and a badge that describes the *evidence*, not completeness. **Ready
 * to review** means the import found everything it could and the draft awaits the judgment a
 * review supplies (conflict, capture device), never that it is finished, so it takes the softer
 * outline tone. The queue filter's `?` explains the two states. The item opens the draft in
 * the edit form inside a review pass starting at it.
 */
export function detectionItem(detection: EventDetail): ItemData {
  const blockers = batchCompletionBlockers(detection);
  const ready = blockers.length === 0;
  const sourceUrl = firstSourceUrl(detection);
  return {
    ...eventItem({ ...detection, media: detection.thumbnail }),
    date: detection.occurred_date ? formatDate(detection.occurred_date) : "No event date",
    // No source link makes the draft incomplete, which its badge already says.
    extra: [
      sourceUrl !== null && <SourceLabel variant="inline" url={sourceUrl} />,
      detection.origin !== "manual" && <OriginInline origin={detection.origin} />,
    ],
    badge: (
      <Pill tone={ready ? "secondary" : "neutral"}>
        {ready ? "Ready to review" : incompleteLabel(blockers)}
      </Pill>
    ),
    href: detectionsQueueHref(detection.owner.username, detection.id),
  };
}
