"use client";

import {
  useEffect,
  useId,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEventHandler,
  type ReactNode,
  type Ref,
  type RefObject,
} from "react";
import { createPortal } from "react-dom";

import { useAnchoredPosition } from "@/hooks/useAnchoredPosition";
import { useDismiss } from "@/hooks/useDismiss";
import { cn } from "@/lib/cn";
import { Button } from "./Button";
import { ACCENT_SURFACE, PORTAL_Z, TOOLTIP_SURFACE } from "./styles";

/** Shared fixed portal container for anchored popovers and action menus. */
export function AnchoredPortal({
  ref,
  id,
  role,
  label,
  tabIndex,
  position,
  onKeyDown,
  className,
  children,
}: {
  ref: Ref<HTMLDivElement>;
  id?: string;
  role: "dialog" | "menu";
  label?: string;
  tabIndex?: number;
  position?: CSSProperties;
  onKeyDown?: KeyboardEventHandler<HTMLDivElement>;
  className?: string;
  children: ReactNode;
}) {
  return createPortal(
    <div
      ref={ref}
      id={id}
      role={role}
      aria-label={label}
      tabIndex={tabIndex}
      onKeyDown={onKeyDown}
      style={position}
      className={cn("fixed rounded-md", PORTAL_Z.floating, TOOLTIP_SURFACE, className)}
    >
      {children}
    </div>,
    document.body,
  );
}

export interface PopoverTriggerProps {
  open: boolean;
  triggerProps: {
    id: string;
    "aria-haspopup": "dialog";
    "aria-expanded": boolean;
    "aria-controls": string | undefined;
    onClick: () => void;
  };
}

/**
 * A button that opens a small panel anchored under it. The panel floats over the page in a
 * portal, shifts to stay inside the viewport, follows the trigger on scroll, and closes on
 * Escape or outside click.
 */
export function Popover({
  label,
  icon,
  compact = false,
  align = "start",
  wide = false,
  panelClassName,
  locked = false,
  onOpen,
  onClose,
  renderTrigger,
  children,
}: {
  /** The trigger's accessible name (when using default trigger) and the panel's name. */
  label: string;
  icon?: ReactNode;
  compact?: boolean;
  align?: "start" | "end";
  wide?: boolean;
  panelClassName?: string;
  /** Keeps user dismissal (Escape, outside click, trigger toggle) blocked while a write runs. */
  locked?: boolean;
  onOpen?: () => void;
  onClose?: () => void;
  renderTrigger?: (props: PopoverTriggerProps) => ReactNode;
  /** The panel's content, handed the close. */
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const triggerId = useId();
  const anchorRef = useRef<HTMLDivElement>(null);

  // By id rather than a ref: the content calls it, and passing a trigger ref trips the compiler.
  const finishClose = (restoreFocus: boolean) => {
    setOpen(false);
    onClose?.();
    if (restoreFocus) document.getElementById(triggerId)?.focus();
  };

  const dismiss = (restoreFocus: boolean) => {
    if (locked) return;
    finishClose(restoreFocus);
  };

  const close = () => finishClose(true);

  const toggle = () => {
    if (open) {
      dismiss(false);
    } else {
      onOpen?.();
      setOpen(true);
    }
  };

  const triggerProps: PopoverTriggerProps["triggerProps"] = {
    id: triggerId,
    "aria-haspopup": "dialog",
    "aria-expanded": open,
    "aria-controls": open ? panelId : undefined,
    onClick: toggle,
  };

  return (
    <div ref={anchorRef} className="inline-flex">
      {renderTrigger ? (
        renderTrigger({ open, triggerProps })
      ) : (
        <Button
          icon
          variant="ghost"
          aria-label={label}
          {...triggerProps}
          className={cn(compact && "-my-2 sm:-my-0.5 sm:size-6", open && ACCENT_SURFACE)}
        >
          {icon}
        </Button>
      )}
      {open && (
        <PopoverPanel
          id={panelId}
          label={label}
          anchorRef={anchorRef}
          onClose={dismiss}
          align={align}
          wide={wide}
          className={panelClassName}
        >
          {children(close)}
        </PopoverPanel>
      )}
    </div>
  );
}

/**
 * The panel of a `<Popover>`, for a caller that mounts it conditionally around a non-trigger open
 * state. Places itself under or above `anchorRef`, shifts to stay inside the viewport, and takes
 * focus when no field inside it took focus.
 */
export function PopoverPanel({
  id,
  label,
  anchorRef,
  onClose,
  align = "start",
  wide = false,
  className,
  children,
}: {
  id?: string;
  /** The panel's accessible name. */
  label: string;
  anchorRef: RefObject<HTMLElement | null>;
  onClose: (restoreFocus: boolean) => void;
  align?: "start" | "end";
  /** 24rem instead of 18rem, for a row of choices that needs the room. */
  wide?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  const position = useAnchoredPosition({ open: true, anchorRef, floatingRef: panelRef, align });
  useDismiss({ open: true, anchorRef, floatingRef: panelRef, onDismiss: onClose });

  // After `autoFocus`, which React applies during commit: a panel without a focused field takes
  // focus itself, so a keyboard or screen reader user lands in it and its Escape is its own.
  useEffect(() => {
    const panel = panelRef.current;
    if (panel && !panel.contains(document.activeElement)) panel.focus({ preventScroll: true });
  }, []);

  return (
    <AnchoredPortal
      ref={panelRef}
      id={id}
      role="dialog"
      label={label}
      tabIndex={-1}
      position={position}
      className={cn(
        "outline-none max-w-[calc(100vw-1rem)] space-y-2 p-2",
        wide ? "w-96" : "w-72",
        className,
      )}
    >
      {children}
    </AnchoredPortal>
  );
}
