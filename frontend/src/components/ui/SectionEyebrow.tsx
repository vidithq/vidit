import type { ElementType } from "react";
import { ChevronRight } from "lucide-react";
import { cn } from "@/lib/cn";
import { TAP_STEP } from "./Button";
import { FieldHelp } from "./FieldHelp";
import { FORM_INVALID_LABEL } from "./form-styles";
import type { Concept } from "@/lib/fieldHelp";

const MARGIN = { none: "", sm: "mb-1.5", md: "mb-3" } as const;

export function SectionEyebrow({
  title,
  concept,
  variant = "eyebrow",
  as: Tag = "h2",
  margin = variant === "heading" ? "none" : "md",
  besideScroller = false,
  invalid = false,
  toggle,
}: {
  title: string;
  concept?: Concept;
  /** `eyebrow`: uppercase detail/form label. `heading`: in-card `text-sm font-medium` title. */
  variant?: "eyebrow" | "heading";
  as?: ElementType;
  margin?: keyof typeof MARGIN;
  /** Heads a column beside a `<HorizontalScroller>`: takes a row as tall as the scroller's header. */
  besideScroller?: boolean;
  /** Red: a form section missing at submit. */
  invalid?: boolean;
  /** `controls` is the id of the section's body while it is shown. */
  toggle?: { open: boolean; onToggle: () => void; controls?: string };
}) {
  const heading = variant === "heading";
  return (
    <Tag
      className={cn(
        heading ? "text-sm font-medium text-neutral-200" : "text-xs text-neutral-500 uppercase tracking-wider",
        MARGIN[margin],
        concept && "inline-flex items-center gap-1.5",
        besideScroller && "flex h-8 items-center",
        invalid && FORM_INVALID_LABEL,
      )}
    >
      {toggle ? (
        <button
          type="button"
          aria-expanded={toggle.open}
          aria-controls={toggle.controls}
          onClick={toggle.onToggle}
          className={cn(
            "inline-flex items-center gap-1 transition-colors hover:text-neutral-300",
            !heading && "uppercase tracking-wider",
            TAP_STEP,
          )}
        >
          <ChevronRight
            size={12}
            aria-hidden
            className={cn("transition-transform", toggle.open && "rotate-90")}
          />
          {title}
        </button>
      ) : (
        title
      )}
      {concept && (
        <span className="relative z-20 inline-flex">
          <FieldHelp concept={concept} />
        </span>
      )}
    </Tag>
  );
}
