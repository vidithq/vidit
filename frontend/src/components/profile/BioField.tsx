"use client";

import { Textarea } from "@/components/ui/Input";
import { Card } from "@/components/ui/Card";
import { CharCounter } from "@/components/ui/CharCounter";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { BIO_MAX_LEN, type ProfileEditState } from "./useProfileEdit";

const PLACEHOLDER =
  "A short blurb about you, your focus area, what to expect from your submissions.";

/** The bio as an editable field: textarea plus characters counter against `BIO_MAX_LEN`, nothing
 * in view mode (reading it is one line of the identity block, `ProfileIdentity`). */
export function BioField({ edit }: { edit: ProfileEditState }) {
  if (!edit.editing) return null;

  return (
    <Card as="section">
      <div className="flex items-center justify-between gap-2">
        <SectionEyebrow variant="heading" title="Bio" />
        <CharCounter length={edit.draftBio.length} max={BIO_MAX_LEN} />
      </div>
      <Textarea
        aria-label="Bio"
        value={edit.draftBio}
        invalid={edit.bioOver}
        onChange={(e) => edit.setDraftBio(e.target.value)}
        placeholder={PLACEHOLDER}
        className="min-h-[96px] resize-y"
      />
    </Card>
  );
}
