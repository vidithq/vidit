import { sourceItem } from "@/components/items";
import { Item } from "@/components/ui/Item";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import type { Source } from "@/lib/sources";

/**
 * Collected sources attached directly to a case (`case_sources`), rendered read-only on
 * `/cases/[id]`. Hidden when empty; attaching and detaching sources live on
 * `/cases/[id]/edit`.
 */
export function CaseSources({ sources }: { sources: Source[] }) {
  if (sources.length === 0) return null;

  return (
    <section className="space-y-3">
      <SectionEyebrow title={`Sources (${sources.length})`} margin="none" />
      <div className="space-y-2">
        {sources.map((source) => (
          <Item key={source.id} variant="list" {...sourceItem(source)} analyst={null} />
        ))}
      </div>
    </section>
  );
}
