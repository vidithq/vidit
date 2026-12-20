import { Callout } from "@/components/ui/Callout";
import { formatInstant } from "@/lib/format";

/** The banner under the header of an item a moderator withheld (`hidden_at`). Only an admin reads a
 *  withheld item, so only an admin meets it. */
export function WithheldBanner({
  since,
  noun,
}: {
  since: string;
  noun: "event" | "case" | "site" | "source" | "assist run";
}) {
  return (
    <Callout as="p" role="status">
      Withheld since {formatInstant(since)}. Only admins read this {noun} until it is restored.
    </Callout>
  );
}
