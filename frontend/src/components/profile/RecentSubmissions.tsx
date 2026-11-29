import Link from "next/link";

import { Card } from "@/components/ui/Card";
import { SeeAllLink } from "@/components/ui/LoadMoreRow";
import { EmptyState } from "@/components/ui/EmptyState";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { Item } from "@/components/ui/Item";
import { TEXT_LINK } from "@/components/ui/styles";
import { submitHref } from "@/lib/routes";
import { profileSearchHref } from "@/lib/search";
import type { PublicProfile } from "@/lib/users";
import type { EventListItem } from "@/types";
import { eventItem } from "@/components/items";

/** One row of the recent-submissions list: the analyst's published work (`geolocated`), newest
 *  event date first. */
export type RecentSubmission = EventListItem;

export function RecentSubmissions({
  profile,
  submissions,
  isOwn,
}: {
  profile: PublicProfile;
  submissions: RecentSubmission[];
  isOwn: boolean;
}) {
  return (
    <Card>
      {/* Same line-breaking rule as PageShell's header: the heading block asks for a basis, so a tight
          row drops the link to its own line. The 14rem basis is cosmetic, not a contract. */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="basis-56 grow min-w-0 space-y-1">
          <SectionEyebrow title="Recent submissions" margin="none" />
          {/* Gated on the rows this block renders, not a count from a different request, which could
              promise "latest geolocations" above an empty list (a failed feed read). The owner's
              empty block says it once, in the empty state below. */}
          {(submissions.length > 0 || !isOwn) && (
            <p className="text-xs text-neutral-500">
              {submissions.length > 0
                ? `${profile.username}'s latest geolocations, newest first.`
                : "No geolocations yet."}
            </p>
          )}
        </div>
        {submissions.length > 0 && (
          // Mirrors backend `event_filters.published_events()`: `status=geolocated` makes the expansion serve the
          // same work as the block above (search's located group otherwise widens to machine detections). In the
          // panel's own vocabulary, so it lands as a removable chip. Same builder as the Insights tiles.
          <SeeAllLink
            href={profileSearchHref(profile.username, { show: ["geolocated"] })}
            className="shrink-0"
          />
        )}
      </div>

      {submissions.length > 0 ? (
        <div className="space-y-2">
          {submissions.map((entry) => (
            <Item key={entry.id} variant="list" {...eventItem(entry)} />
          ))}
        </div>
      ) : (
        // Own profile, nothing submitted: the freshly-invited analyst gets a next action. A visitor gets
        // the heading alone, which reads "No geolocations yet."
        isOwn && (
          <EmptyState
            variant="plain"
            lead="No geolocations submitted yet."
            cta={
              <Link href={submitHref("single")} className={`text-xs ${TEXT_LINK}`}>
                Submit your first geolocation →
              </Link>
            }
          />
        )
      )}
    </Card>
  );
}
