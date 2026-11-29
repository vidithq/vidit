"use client";

import {
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";

import { useAnchoredPosition } from "@/hooks/useAnchoredPosition";
import { cn } from "@/lib/cn";
import { FieldAdornment, Input, TRAILING_ROOM } from "./Input";
import { Pill } from "./Pill";
import { PORTAL_Z, TOOLTIP_SURFACE } from "./styles";

const ROW =
  "flex w-full min-h-9 cursor-pointer items-center gap-2 rounded px-2.5 py-1.5 text-sm text-neutral-200";
const STATUS_ROW = "px-2.5 py-1.5 text-xs text-neutral-500";

const LIST_MAX_HEIGHT = 240;

interface ComboboxProps<T> {
  /** The rows on show, already filtered by the caller. */
  options: T[];
  optionKey: (option: T) => string;
  renderOption: (option: T) => ReactNode;
  /** Shows the row inside a neutral `<Pill>`, the chip a pick becomes. */
  pillOption?: (option: T) => boolean;
  onPick: (option: T) => void;
  query: string;
  onQueryChange: (query: string) => void;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** A muted row under the options: loading, a failure, an empty list, a note. */
  status?: string | null;
  /** A muted row over the options, naming what they are, so a list that opens over other
   *  suggestions never reads as theirs. */
  heading?: string;
  /** Pinned at the bottom of the open list, outside the scrolling options. */
  footer?: ReactNode;
  /** Overlaid at the right edge of the input. */
  trailing?: ReactNode;
  /** Takes the trimmed text when Enter finds no highlighted row. */
  onSubmitText?: (text: string) => void;
  inputRef?: RefObject<HTMLInputElement | null>;
  id?: string;
  "aria-label"?: string;
  placeholder?: string;
  maxLength?: number;
  autoFocus?: boolean;
  /** The red outline of a field a submit flagged. */
  invalid?: boolean;
  className?: string;
}

/**
 * A `role="combobox"` field over a `role="listbox"` list: the keyboard and the list of every
 * typeahead. The caller owns the query, the open state and the options. ArrowUp and ArrowDown
 * move and wrap, Enter picks the highlighted row or hands the text to `onSubmitText`, Escape or a
 * blur closes, and a click on the field opens the list again.
 */
export function Combobox<T>({
  options,
  optionKey,
  renderOption,
  pillOption,
  onPick,
  query,
  onQueryChange,
  open,
  onOpenChange,
  status,
  heading,
  footer,
  trailing,
  onSubmitText,
  inputRef,
  id,
  "aria-label": ariaLabel,
  placeholder,
  maxLength,
  autoFocus,
  invalid = false,
  className,
}: ComboboxProps<T>) {
  const listId = useId();
  const ownRef = useRef<HTMLInputElement>(null);
  const fieldRef = inputRef ?? ownRef;
  // Keyed by its query, so a new query starts on the first row.
  const [active, setActive] = useState({ query, index: 0 });
  const activeIndex = Math.min(active.query === query ? active.index : 0, options.length - 1);
  const optionId = (index: number) => `${listId}-${index}`;

  // In a portal, so an `overflow` ancestor (a card, a scrolling rail) cannot clip the list.
  const placement = useAnchoredPosition({
    open,
    anchorRef: fieldRef,
    matchWidth: true,
    maxHeight: LIST_MAX_HEIGHT,
  });

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    switch (e.key) {
      case "ArrowDown":
      case "ArrowUp": {
        e.preventDefault();
        if (!open) return onOpenChange(true);
        if (options.length === 0) return;
        const step = e.key === "ArrowDown" ? 1 : -1;
        return setActive({ query, index: (activeIndex + step + options.length) % options.length });
      }
      case "Enter": {
        e.preventDefault();
        if (open && options[activeIndex]) return onPick(options[activeIndex]);
        const text = query.trim();
        if (onSubmitText && text) onSubmitText(text);
        return;
      }
      case "Escape":
        if (open) {
          e.preventDefault();
          onOpenChange(false);
        }
    }
  };

  return (
    <div className="relative w-full">
      <Input
        ref={fieldRef}
        id={id}
        aria-label={ariaLabel}
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={open}
        aria-controls={listId}
        aria-activedescendant={open && options[activeIndex] ? optionId(activeIndex) : undefined}
        value={query}
        onChange={(e) => {
          onQueryChange(e.target.value);
          onOpenChange(true);
        }}
        onFocus={() => onOpenChange(true)}
        onClick={() => onOpenChange(true)}
        onBlur={() => onOpenChange(false)}
        onKeyDown={onKeyDown}
        placeholder={placeholder}
        maxLength={maxLength}
        autoComplete="off"
        autoFocus={autoFocus}
        invalid={invalid}
        className={cn(trailing && TRAILING_ROOM, className)}
      />
      {trailing && <FieldAdornment>{trailing}</FieldAdornment>}
      {open &&
        placement &&
        createPortal(
          <div
            // Keeps focus in the field, so a click on a row lands before the blur closes the list.
            onMouseDown={(e) => e.preventDefault()}
            style={placement}
            className={cn(
              PORTAL_Z.floating,
              "flex flex-col overflow-hidden rounded-md p-1",
              TOOLTIP_SURFACE,
            )}
          >
            {heading && options.length > 0 && (
              <p className={cn(STATUS_ROW, "shrink-0")}>{heading}</p>
            )}
            <ul
              id={listId}
              role="listbox"
              aria-label={ariaLabel}
              className="min-h-0 space-y-0.5 overflow-y-auto"
            >
              {options.map((option, index) => (
                <li
                  key={optionKey(option)}
                  id={optionId(index)}
                  role="option"
                  aria-selected={index === activeIndex}
                  onClick={() => onPick(option)}
                  onMouseEnter={() => setActive({ query, index })}
                  className={cn(ROW, index === activeIndex && "bg-neutral-700")}
                >
                  {pillOption?.(option) ? (
                    <Pill className="min-w-0">{renderOption(option)}</Pill>
                  ) : (
                    renderOption(option)
                  )}
                </li>
              ))}
            </ul>
            {status && (
              <p role="status" className={cn(STATUS_ROW, "shrink-0")}>
                {status}
              </p>
            )}
            {footer && (
              <div className="shrink-0 border-t border-neutral-700 px-1.5 pt-1.5 pb-1">
                {footer}
              </div>
            )}
          </div>,
          document.body,
        )}
    </div>
  );
}
