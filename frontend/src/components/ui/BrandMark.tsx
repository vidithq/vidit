import type { SVGProps } from "react";

import { cn } from "@/lib/cn";

export type BrandMarkTone = "accent" | "monochrome";

const LEFT_ARM_PATH = "M3.5 3 H8 L14.25 21 H9.75 Z";
const RIGHT_ARM_PATH = "M16 3 H20.5 L15.2 18.26 L12.95 11.78 Z";

interface BrandMarkProps
  extends Omit<SVGProps<SVGSVGElement>, "width" | "height"> {
  size?: number;
  tone?: BrandMarkTone;
}

export function BrandMark({
  size = 20,
  tone = "accent",
  className,
  ...props
}: BrandMarkProps) {
  const isMono = tone === "monochrome";

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      className={cn(className)}
      {...props}
    >
      <path
        d={LEFT_ARM_PATH}
        className={isMono ? "fill-current" : "fill-orange-500"}
      />
      <path
        d={RIGHT_ARM_PATH}
        className="fill-current"
        fillOpacity={isMono ? 0.65 : 1}
      />
    </svg>
  );
}

interface BrandWordmarkProps {
  tone?: BrandMarkTone;
  className?: string;
}

/** Canonical [V]idit lockup where the Split Cut V replaces the capital V. */
export function BrandWordmark({
  tone = "accent",
  className,
}: BrandWordmarkProps) {
  const isMono = tone === "monochrome";

  return (
    <span
      aria-label="Vidit"
      className={cn(
        "inline-flex items-baseline font-bold tracking-tight leading-none text-neutral-100",
        className,
      )}
    >
      <svg
        viewBox="3.5 3 17 18"
        fill="none"
        aria-hidden="true"
        className="h-[0.72em] w-[0.68em] shrink-0 -mr-[0.04em]"
      >
        <path
          d={LEFT_ARM_PATH}
          className={isMono ? "fill-current" : "fill-orange-500"}
        />
        <path
          d={RIGHT_ARM_PATH}
          className="fill-current"
          fillOpacity={isMono ? 0.65 : 1}
        />
      </svg>
      <span aria-hidden="true">idit</span>
    </span>
  );
}
