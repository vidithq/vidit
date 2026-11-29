import { parseHttp } from "@/lib/format";
import { cn } from "@/lib/cn";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { TEXT_LINK } from "@/components/ui/styles";

type SourceLabelProps = {
  /** Null on an event that declares no source link. */
  url: string | null;
  /** The atom sets palette and affordance; the caller owns size, margin, layout. */
  className?: string;
  /** `"link"`: a clickable anchor for detail surfaces. `"inline"`: plain text for
   *  list cards, where an inner `<a>` would nest links. */
  variant: "link" | "inline";
};

/**
 * Source-URL display that reduces a stored http(s) URL to its host (no leading `www.`), the full URL
 * in the link's `title`, with one italic fallback, "no source", for a null `url`, malformed URL, or
 * non-http(s) scheme.
 */
export function SourceLabel(props: SourceLabelProps) {
  const { url, className } = props;
  const parsed = url === null ? null : parseHttp(url);
  const hostname = parsed ? parsed.hostname.replace(/^www\./, "") : null;
  if (url === null || !hostname) {
    return <span className={cn("italic text-neutral-500", className)}>no source</span>;
  }
  if (props.variant === "inline") {
    return <span className={className}>{hostname}</span>;
  }
  return (
    <OutboundLink
      href={url}
      title={url}
      // `min-w-0`: a flex item's automatic floor is the whole hostname, which
      // pushes a row past its card; with it lifted, `truncate` fits the row.
      className={cn(`${TEXT_LINK} truncate min-w-0`, className)}
    >
      {hostname}
    </OutboundLink>
  );
}
