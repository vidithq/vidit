"use client";

import Link from "next/link";

import { ACTION_ICONS, ActionIcon, buttonClasses } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { SeeAllLink } from "@/components/ui/LoadMoreRow";
import { EmptyState } from "@/components/ui/EmptyState";
import { Item } from "@/components/ui/Item";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { useApiResource } from "@/hooks/useApiResource";
import { caseItem } from "@/components/items";
import { profileSearchHref } from "@/lib/search";
import {
  newCaseHref,
  userCasesPath,
  type Case,
} from "@/lib/cases";

/** How many cases the section previews. */
const PREVIEW_SIZE = 4;

/**
 * The profile's Cases section: the analyst's named sets of their own
 * events, as list `<Item>` rows, between Insights and Recent submissions.
 *
 * The endpoint narrows by viewer: a visitor gets cases holding something a
 * reader may see, the owner all of theirs, empty included. For a visitor an
 * empty list renders nothing (like the coverage map and Insights). For the
 * owner an empty list is a first-run surface with the action that fills it;
 * otherwise **New case** lives in the profile's actions.
 *
 * `See all` goes to `/search` scoped to this analyst's cases, through
 * the same builder as the submissions list's control. Its `type=case`
 * mirrors the one filter `search.search_cases` reads; change both.
 *
 * A failed read hides the section, as `ProfileMap` and `ProfileInsights` do.
 */
export function CasesSection({
  username,
  isOwn,
}: {
  username: string;
  isOwn: boolean;
}) {
  const { data } = useApiResource<Case[]>(
    userCasesPath(username, PREVIEW_SIZE),
  );

  // The profile hides this section rather than blocking on it.
  if (!data) return null;

  const cases = data.slice(0, PREVIEW_SIZE);
  if (cases.length === 0 && !isOwn) return null;

  return (
    <Card as="section">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="basis-56 grow min-w-0 space-y-1">
          <SectionEyebrow title="Cases" margin="none" />
          {cases.length > 0 && (
            <p className="text-xs text-neutral-500">
              {`Named groups of ${username}'s events, newest first.`}
            </p>
          )}
        </div>
        {cases.length > 0 && (
          // `type=case` is the one scope `author` narrows rather than
          // empties, so the expansion serves the set the section previewed.
          <SeeAllLink
            href={profileSearchHref(username, {}, "case")}
            className="shrink-0"
          />
        )}
      </div>

      {cases.length > 0 ? (
        <div className="space-y-2">
          {cases.map((item) => (
            <Item key={item.id} variant="list" {...caseItem(item)} />
          ))}
        </div>
      ) : (
        // Owner only (the visitor case returned above).
        <EmptyState
          variant="plain"
          icon={ACTION_ICONS.collect}
          lead="No cases yet."
          cta={
            <Link href={newCaseHref()} className={buttonClasses("secondary")}>
              <ActionIcon action="newCase" />
              New case
            </Link>
          }
        >
          Group your events into a named set: the sites around one place, or a
          series of events over days.
        </EmptyState>
      )}
    </Card>
  );
}
