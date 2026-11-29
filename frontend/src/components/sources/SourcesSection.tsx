"use client";

import Link from "next/link";
import { Link2 } from "lucide-react";

import { sourceItem } from "@/components/items";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { Item } from "@/components/ui/Item";
import { SeeAllLink } from "@/components/ui/LoadMoreRow";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { useApiResource } from "@/hooks/useApiResource";
import { NEW_SOURCE_HREF } from "@/lib/routes";
import { profileSearchHref } from "@/lib/search";
import { userSourcesPath, type StandaloneSourceListItem } from "@/lib/sources";

const PREVIEW_SIZE = 5;

export function SourcesSection({
  username,
  isOwn,
}: {
  username: string;
  isOwn: boolean;
}) {
  const { data } = useApiResource<StandaloneSourceListItem[]>(
    userSourcesPath(username, PREVIEW_SIZE),
  );

  if (!Array.isArray(data)) return null;

  const sources = data.slice(0, PREVIEW_SIZE);
  if (sources.length === 0 && !isOwn) return null;

  return (
    <Card as="section">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <SectionEyebrow title="Sources" margin="none" />
        <div className="flex flex-wrap items-center gap-2">
          {isOwn && sources.length > 0 && (
            <Link href={NEW_SOURCE_HREF} className={buttonClasses("secondary")}>
              <ActionIcon action="link" />
              New source
            </Link>
          )}
          {sources.length > 0 && (
            <SeeAllLink
              href={profileSearchHref(username, {}, "source")}
              className="shrink-0"
            />
          )}
        </div>
      </div>

      {sources.length > 0 ? (
        <div className="space-y-2">
          {sources.map((item) => (
            <Item key={item.id} variant="list" {...sourceItem(item)} />
          ))}
        </div>
      ) : (
        <EmptyState
          variant="plain"
          icon={Link2}
          lead="No sources yet."
          cta={
            <Link href={NEW_SOURCE_HREF} className={buttonClasses("secondary")}>
              <ActionIcon action="link" />
              New source
            </Link>
          }
        />
      )}
    </Card>
  );
}
