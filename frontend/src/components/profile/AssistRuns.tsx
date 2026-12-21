import { assistRunItem } from "@/components/items";
import { Card } from "@/components/ui/Card";
import { Item } from "@/components/ui/Item";
import { SeeAllLink } from "@/components/ui/LoadMoreRow";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { useApiResource } from "@/hooks/useApiResource";
import { hitsOf, profileSearchHref } from "@/lib/search";
import type { SearchResponse } from "@/types";

/** The same public results as See all, including for readers without a session. */
export function AssistRuns({ username }: { username: string }) {
  const href = profileSearchHref(username, {}, "assist");
  const { data } = useApiResource<SearchResponse>(`${href}&limit=5`);
  const runs = hitsOf(data?.hits ?? [], "assist");
  if (runs.length === 0) return null;

  return (
    <Card as="section" aria-label="Assist runs">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="basis-56 grow min-w-0 space-y-1">
          <SectionEyebrow title="Assist runs" margin="none" />
          <p className="text-xs text-neutral-500">
            {username}&apos;s public geolocation and proof runs, newest first.
          </p>
        </div>
        <SeeAllLink href={href} className="shrink-0" />
      </div>

      <div className="space-y-2">
        {runs.map((entry) => (
          <Item
            key={entry.id}
            variant="list"
            {...assistRunItem(entry, { isGraphic: entry.is_graphic })}
          />
        ))}
      </div>
    </Card>
  );
}
