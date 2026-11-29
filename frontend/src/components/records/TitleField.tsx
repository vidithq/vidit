"use client";

import { Textarea } from "@/components/ui/Input";
import { FieldHelp } from "@/components/ui/FieldHelp";
import type { Concept } from "@/lib/fieldHelp";
import { PAGE_TITLE_TEXT } from "@/components/ui/PageShell";
import { cn } from "@/lib/cn";
import { EVENT_TITLE_MAX_LEN } from "@/lib/api-constants";

interface TitleFieldProps {
  value: string;
  onChange: (v: string) => void;
  invalid?: boolean;
  /** The id of the `<form>` the field joins from outside it. */
  form?: string;
  label?: string;
  placeholder?: string;
  concept?: Concept | null;
  required?: boolean;
  maxLength?: number;
}

/**
 * Editable record heading matching `PageShell` title alignment; Enter triggers `requestSubmit()` on
 * the owning form without inserting a newline.
 */
export function TitleField({
  value,
  onChange,
  invalid = false,
  form,
  label = "Title",
  placeholder = "Title, e.g. Strike on ammunition depot, Donetsk",
  concept = "title",
  required = true,
  maxLength = EVENT_TITLE_MAX_LEN,
}: TitleFieldProps) {
  return (
    <div className="flex items-center gap-2">
      <label htmlFor="title" className="sr-only">
        {label}
      </label>
      <Textarea
        id="title"
        rows={1}
        required={required}
        form={form}
        maxLength={maxLength}
        value={value}
        onChange={(e) => onChange(e.target.value.replace(/\s*[\r\n]+\s*/g, " "))}
        onKeyDown={(e) => {
          if (e.key !== "Enter" || e.nativeEvent.isComposing) return;
          e.preventDefault();
          const owner = form ? document.getElementById(form) : null;
          if (owner instanceof HTMLFormElement) owner.requestSubmit();
        }}
        placeholder={placeholder}
        invalid={invalid}
        // Negative bleed mirrors Input.tsx `VARIANT.default` (`px-3 py-1`) so text aligns with `PageShell` title.
        className={cn(
          PAGE_TITLE_TEXT,
          "-my-[5px] -ml-[13px] min-w-0 flex-1 resize-none py-1 field-sizing-content sm:text-xl",
        )}
      />
      {concept !== null && <FieldHelp concept={concept} />}
    </div>
  );
}
