"use client";

import type { ReactNode } from "react";
import { Eye } from "lucide-react";

import { useAdmin } from "@/contexts/AuthContext";
import { useMutation } from "@/hooks/useMutation";
import { setTakedown, type TakedownKind } from "@/lib/admin";
import { kindNoun } from "@/lib/reports";
import { Button } from "@/components/ui/Button";
import { ConfirmButton } from "@/components/ui/ConfirmButton";

/**
 * The admin's Withhold or Restore icon for one record read page, in the moderate slot of the
 * header order: Withhold confirms in place, Restore acts at once. `control` is null for a reader
 * who is not an admin; `error` holds a refusal for the page's panels.
 */
export function useTakedown({
  kind,
  id,
  withheld,
  onChanged,
}: {
  kind: TakedownKind;
  id: string;
  withheld: boolean;
  onChanged: () => void;
}): { control: ReactNode; error: string | null } {
  const { isAdmin } = useAdmin();
  const moderate = useMutation((hidden: boolean) => setTakedown(kind, id, hidden), {
    fallback: "The moderation failed. Try again.",
    onSuccess: onChanged,
  });

  if (!isAdmin) return { control: null, error: null };
  const control = withheld ? (
    <Button
      icon
      variant="ghost"
      aria-label={`Restore the ${kindNoun(kind)}`}
      disabled={moderate.loading}
      onClick={() => void moderate.run(false)}
    >
      <Eye size={14} />
    </Button>
  ) : (
    <ConfirmButton
      icon
      action="hide"
      label={`Withhold the ${kindNoun(kind)}`}
      disabled={moderate.loading}
      onConfirm={() => moderate.run(true)}
    />
  );
  return { control, error: moderate.error };
}
