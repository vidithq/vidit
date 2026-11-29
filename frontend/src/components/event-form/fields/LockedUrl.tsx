import { LOCKED_FIELD } from "@/components/ui/Input";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { TEXT_LINK } from "@/components/ui/styles";
import { cn } from "@/lib/cn";

/**
 * A locked URL field's value, rendered as the link it is. The value is inherited
 * (a request's source URL, an imported detection's provenance post) and
 * non-editable, but a reviewer needs to open it and an `<input readOnly>` holds
 * text, so it renders as an anchor in `LOCKED_FIELD`, the locked input's box.
 *
 * It shows the full URL and truncates rather than wraps, keeping the field one
 * line. Accent orange since it is clickable; the focus ring is the border the
 * default field turns on.
 */
export function LockedUrl({ href }: { href: string }) {
  return (
    <OutboundLink
      href={href}
      className={cn(
        LOCKED_FIELD,
        TEXT_LINK,
        "block truncate outline-hidden focus-visible:border-orange-500",
      )}
    >
      {href}
    </OutboundLink>
  );
}
