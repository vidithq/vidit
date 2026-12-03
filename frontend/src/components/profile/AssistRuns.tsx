import { assistRunItem } from "@/components/items";
import { Card } from "@/components/ui/Card";
import { Item } from "@/components/ui/Item";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import type { AssistRunListItem } from "@/lib/assist";
import type { PublicProfile } from "@/lib/users";

/**
 * The analyst's public geolocation assist runs, newest first. Rendered on `/profile/[username]`
 * only when the analyst has at least one run, matching the structure of `OpenRequests`.
 */
export function AssistRuns({
  profile,
  runs,
}: {
  profile: PublicProfile;
  runs: AssistRunListItem[];
}) {
  return (
    <Card>
      <div className="space-y-1">
        <SectionEyebrow title="Assist runs" margin="none" />
        <p className="text-xs text-neutral-500">
          {profile.username}&apos;s public geolocation and proof runs, newest first.
        </p>
      </div>

      <div className="space-y-2">
        {runs.map((entry) => (
          <Item key={entry.id} variant="list" {...assistRunItem(entry)} />
        ))}
      </div>
    </Card>
  );
}
