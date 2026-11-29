"use client";

import type { Dispatch, SetStateAction } from "react";

import { TagsField } from "@/components/records/TagsField";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { OptionSearch } from "@/components/ui/OptionSearch";
import { CONFLICT_OTHER_NAME, conflictOption, sortConflicts } from "@/lib/conflicts";
import { EVENT_FIELDS } from "@/lib/eventMeta";
import type { Conflict, Tag } from "@/types";

interface TagPickerProps {
  tags: Tag[];
  setTags: Dispatch<SetStateAction<Tag[]>>;
  suggestedTags?: Tag[];
  selectedTagIds: string[];
  setSelectedTagIds: Dispatch<SetStateAction<string[]>>;
  conflicts: Conflict[];
  suggestedConflicts?: Conflict[];
  selectedConflictIds: string[];
  setSelectedConflictIds: Dispatch<SetStateAction<string[]>>;
  conflictInvalid?: boolean;
}

/** Classification fields for the event Details card: conflicts, then tags. */
export function TagPicker({
  tags,
  setTags,
  suggestedTags,
  selectedTagIds,
  setSelectedTagIds,
  conflicts,
  suggestedConflicts,
  selectedConflictIds,
  setSelectedConflictIds,
  conflictInvalid = false,
}: TagPickerProps) {
  return (
    <>
      {conflicts.length > 0 && (
        <ConflictsField
          conflicts={conflicts}
          suggested={suggestedConflicts}
          selected={selectedConflictIds}
          setSelected={setSelectedConflictIds}
          invalid={conflictInvalid}
        />
      )}

      <TagsField
        tags={tags}
        setTags={setTags}
        suggested={suggestedTags}
        selected={selectedTagIds}
        setSelected={setSelectedTagIds}
      />
    </>
  );
}

function ConflictsField({
  conflicts,
  suggested = [],
  selected,
  setSelected,
  invalid,
}: {
  conflicts: Conflict[];
  suggested?: Conflict[];
  selected: string[];
  setSelected: (next: string[]) => void;
  invalid: boolean;
}) {
  const ended = new Set(
    conflicts.filter((c) => !c.is_ongoing && c.name !== CONFLICT_OTHER_NAME).map((c) => c.id),
  );
  return (
    <div className="space-y-1.5">
      <FieldLabel {...EVENT_FIELDS.conflicts} invalid={invalid} />
      <OptionSearch
        aria-label={EVENT_FIELDS.conflicts.label}
        placeholder="Search conflicts"
        options={sortConflicts(conflicts).map(conflictOption)}
        selected={selected}
        onChange={setSelected}
        suggestions={suggested.map(conflictOption)}
        includeEnded={{ isEnded: (id) => ended.has(id), label: "Include ended conflicts" }}
        invalid={invalid}
      />
    </div>
  );
}
