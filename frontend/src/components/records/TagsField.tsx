"use client";

import { useEffect, useRef, type Dispatch, type SetStateAction } from "react";

import { FieldError } from "@/components/ui/ErrorNotice";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { OptionSearch } from "@/components/ui/OptionSearch";
import { useMutation } from "@/hooks/useMutation";
import { ApiError, apiFetch } from "@/lib/api";
import { TAG_NAME_MAX_LEN } from "@/lib/api-constants";
import { EVENT_FIELDS } from "@/lib/eventMeta";
import type { Tag } from "@/types";

const tagOption = (t: Tag) => ({ value: t.id, label: t.name });

export function TagsField({
  tags,
  setTags,
  suggested = [],
  selected,
  setSelected,
  owner,
}: {
  tags: Tag[];
  setTags: Dispatch<SetStateAction<Tag[]>>;
  suggested?: Tag[];
  selected: string[];
  setSelected: (next: string[]) => void;
  owner?: string;
}) {
  const selectedRef = useRef(selected);
  useEffect(() => {
    selectedRef.current = selected;
  }, [selected]);

  // A suggestion may not be in the catalogue yet: `/tags` and `/tags/suggested` load independently.
  const pick = (next: string[]) => {
    const added = suggested.filter((t) => next.includes(t.id) && !tags.some((x) => x.id === t.id));
    if (added.length > 0) setTags((prev) => [...prev, ...added]);
    selectedRef.current = next;
    setSelected(next);
  };

  const create = useMutation(
    (tagName: string) =>
      apiFetch<Tag>("/tags", { method: "POST", body: JSON.stringify({ name: tagName }) }),
    {
      fallback: "Could not create tag.",
      onError: (e) =>
        e instanceof ApiError && e.status === 409 ? "That tag already exists." : undefined,
      onSuccess: (tag) => {
        setTags((prev) => (prev.some((t) => t.id === tag.id) ? prev : [...prev, tag]));
        const current = selectedRef.current;
        const next = current.includes(tag.id) ? current : [...current, tag.id];
        selectedRef.current = next;
        setSelected(next);
      },
    },
  );

  return (
    <div className="space-y-1.5">
      <FieldLabel {...EVENT_FIELDS.tags} />
      <OptionSearch
        aria-label={owner ? `${owner} tags` : "Tags"}
        placeholder="Search tags"
        options={tags.map(tagOption)}
        selected={selected}
        onChange={pick}
        creatable={{
          maxLength: TAG_NAME_MAX_LEN,
          onCreate: (name) => {
            if (!create.loading) void create.run(name);
          },
        }}
        suggestions={suggested.map(tagOption)}
        onQueryChange={() => {
          if (create.error) create.setError(null);
        }}
      />
      <FieldError alert>{create.error}</FieldError>
    </div>
  );
}
