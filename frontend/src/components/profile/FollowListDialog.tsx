"use client";

import { useCallback, useState } from "react";
import { User } from "lucide-react";

import { Avatar } from "@/components/ui/Avatar";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { EmptyState } from "@/components/ui/EmptyState";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { LinkRow } from "@/components/ui/LinkRow";
import { LoadMoreRow } from "@/components/ui/LoadMoreRow";
import { MediaOverlay } from "@/components/ui/MediaLightbox";
import { PageLoading } from "@/components/ui/PageShell";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { useCursorList } from "@/hooks/useCursorList";
import { profileHref } from "@/lib/routes";
import { userFollowsPath, type FollowListKind } from "@/lib/users";
import type { AuthorRef } from "@/types";

const PAGE_SIZE = 20;

const TAB_OPTIONS: { value: FollowListKind; label: string }[] = [
  { value: "followers", label: "Followers" },
  { value: "following", label: "Following" },
];

/**
 * Dialog showing an analyst's followers and followed accounts, switched via tabs and cursor-paged
 * in place with `LoadMoreRow`.
 */
export function FollowListDialog({
  username,
  initialTab,
  onClose,
}: {
  username: string;
  initialTab: FollowListKind;
  onClose: () => void;
}) {
  const [tab, setTab] = useState<FollowListKind>(initialTab);
  const buildPath = useCallback(
    (cursor: string | null) => userFollowsPath(username, tab, { cursor, limit: PAGE_SIZE }),
    [username, tab],
  );
  const walk = useCursorList<AuthorRef>(buildPath);
  const { items, error, loading, reload } = walk;

  return (
    <MediaOverlay variant="dialog" label={`${username} connections`} onClose={onClose}>
      <Card
        dense
        className="flex max-h-[calc(100dvh-3rem)] w-[min(28rem,calc(100vw-3rem))] flex-col border-orange-500/40 text-sm"
      >
        <div className="flex items-center justify-between gap-3">
          <h2 className="min-w-0 truncate text-base font-medium text-neutral-100">{username}</h2>
          <Button action="cancel" variant="ghost" data-overlay-close="" onClick={onClose}>
            Close
          </Button>
        </div>

        <SegmentedControl<FollowListKind>
          fullWidth
          aria-label="Follow lists"
          options={TAB_OPTIONS}
          value={tab}
          onChange={setTab}
        />

        <div className="min-h-0 flex-1 space-y-2 overflow-y-auto">
          {loading ? (
            <PageLoading variant="compact" />
          ) : error && items.length === 0 ? (
            <ErrorNotice error={error} onRetry={reload} />
          ) : items.length === 0 ? (
            <EmptyState>
              {tab === "followers" ? "No followers yet." : "Not following anyone yet."}
            </EmptyState>
          ) : (
            <>
              <ul className="space-y-2">
                {items.map((person) => (
                  <li key={person.id}>
                    <LinkRow
                      variant="arrow"
                      icon={User}
                      leading={
                        <Avatar
                          src={person.avatar_url}
                          username={person.username}
                          size="size-7"
                          decorative
                        />
                      }
                      value={person.username}
                      href={profileHref(person.username)}
                      external={false}
                      onClick={onClose}
                    />
                  </li>
                ))}
              </ul>
              <LoadMoreRow walk={walk} />
            </>
          )}
        </div>
      </Card>
    </MediaOverlay>
  );
}
