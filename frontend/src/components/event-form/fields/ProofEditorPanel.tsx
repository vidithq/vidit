"use client";

import dynamic from "next/dynamic";
import Link from "next/link";

import { Card } from "@/components/ui/Card";
import { FORM_INVALID_FIELD } from "@/components/ui/form-styles";
import { TEXT_LINK } from "@/components/ui/styles";
import { cn } from "@/lib/cn";

const RichTextEditor = dynamic(
  () => import("@/components/editor/RichTextEditor"),
  { ssr: false }
);

interface ProofEditorPanelProps {
  proof: string | null;
  onChange: (proof: string) => void;
  /** Fires while a proof image is staging through `POST /uploads`. */
  onUploadingChange?: (uploading: boolean) => void;
  invalid?: boolean;
}

/** Beside the form's Proof eyebrow: the methodology guide. */
export const PROOF_GUIDE_LINK = (
  <Link href="/methodology" className={`ml-1 text-[11px] ${TEXT_LINK}`}>
    Methodology guide
  </Link>
);

/** The form's proof card: the dense `<Card>` holding the dynamically loaded proof
 *  editor. The editor reads `proof` once: on a remount, the current `proof` restores the draft,
 *  staged proof images included. */
export function ProofEditorPanel({
  proof,
  onChange,
  onUploadingChange,
  invalid = false,
}: ProofEditorPanelProps) {
  return (
    <Card
      dense
      className={cn(
        "focus-within:border-orange-500",
        invalid && FORM_INVALID_FIELD,
      )}
    >
      <RichTextEditor
        bare
        initialContent={proof}
        onChange={onChange}
        onUploadingChange={onUploadingChange}
      />
    </Card>
  );
}
