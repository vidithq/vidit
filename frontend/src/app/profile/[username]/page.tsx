"use client";

import { useState } from "react";
import { useParams } from "next/navigation";
import { useAssistConfig } from "@/contexts/AssistConfigContext";
import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { assistRunsPath, type AssistRunListItem } from "@/lib/assist";
import { eventListPath } from "@/lib/eventMeta";
import { profileHref } from "@/lib/routes";
import { userPath, type PublicProfile } from "@/lib/users";
import type { EventListItem } from "@/types";
import { CasesSection } from "@/components/cases/CasesSection";
import { SourcesSection } from "@/components/sources/SourcesSection";
import { BioField } from "@/components/profile/BioField";
import { LinkedAccountsFields } from "@/components/profile/LinkedAccounts";
import {
  OwnProfileActions,
  ProfileActions,
  ProfileEditActions,
  ProfileHeaderEditFields,
  ProfileIdentity,
  ProfileTitle,
} from "@/components/profile/ProfileHeader";
import { ProfileInsights } from "@/components/profile/ProfileInsights";
import { ProfileMap } from "@/components/profile/ProfileMap";
import { RecentSubmissions } from "@/components/profile/RecentSubmissions";
import { DetectionsEntry } from "@/components/profile/DetectionsEntry";
import FollowButton from "@/components/profile/FollowButton";
import { AssistRuns } from "@/components/profile/AssistRuns";
import { OpenRequests } from "@/components/profile/OpenRequests";
import { useProfileEdit } from "@/components/profile/useProfileEdit";
import { PageError, PageLoading, PageShell } from "@/components/ui/PageShell";
import { useDetectionsCount } from "@/contexts/DetectionsContext";

export default function ProfilePage() {
  const params = useParams();
  const { user: currentUser, loading: authLoading, refresh } = useAuth();
  const { enabled: assistEnabled } = useAssistConfig();

  // Public read surface (`GET /users/{username}` is anonymous); only owner affordances gate on `currentUser`.
  const username = typeof params.username === "string" ? params.username : "";
  const {
    data: profile,
    error,
    refetch: refetchProfile,
  } = useApiResource<PublicProfile>(username ? userPath(username) : null);
  // Error deliberately unread: a failed list renders empty rather than blocking the profile card.
  const { data: submissionsData } = useApiResource<EventListItem[]>(
    username
      ? eventListPath({ author: username, show: ["geolocated"], sort: "occurred", limit: 5 })
      : null
  );
  const submissions = submissionsData ?? [];
  // The analyst's open calls, from the requests board's public list; error deliberately unread.
  const { data: openRequests } = useApiResource<EventListItem[]>(
    username
      ? eventListPath({
          view: "requested",
          show: ["requested"],
          author: username,
          // Same five rows as the submissions block.
          limit: 5,
        })
      : null
  );
  // The analyst's geolocation assist runs; skipped unless assist is enabled for the viewer; error deliberately unread.
  const { data: assistRuns } = useApiResource<AssistRunListItem[]>(
    assistEnabled && username ? assistRunsPath({ author: username, limit: 5 }) : null,
  );
  // Shared with the sidebar dot; owner-scoped server-side, so it is the signed-in user's count (gated to the own-profile render).
  const { count: detectionCount } = useDetectionsCount();

  // The reader's own Follow or Unfollow click, applied to the count before the answer lands. Tagged with its
  // profile so another analyst's page doesn't read it; the count adds the gap between this and the loaded state.
  const [followed, setFollowed] = useState<{ username: string; following: boolean } | null>(null);

  const edit = useProfileEdit({
    username,
    profile,
    refreshAuth: refresh,
    refetchProfile,
  });

  // Wait for auth so owner affordances do not pop in after an anonymous-looking first paint.
  if (authLoading) {
    return <PageLoading />;
  }

  if (error) {
    return <PageError error={error} onRetry={refetchProfile} backHref="/map" />;
  }

  if (!profile) {
    return <PageLoading />;
  }

  const isOwn = !!currentUser && profile.username === currentUser.username;
  const followersShift =
    followed?.username === profile.username
      ? Number(followed.following) - Number(profile.is_following)
      : 0;
  const shownProfile = { ...profile, followers_count: profile.followers_count + followersShift };

  // Portfolio order: identity block (`ProfileIdentity`, organization logos and linked-account icons
  // included) and header actions (`ProfileActions`, with Follow for visitors, Edit for the
  // owner, Share for everyone, and Sign out for the owner), then the coverage map, Insights, cases,
  // recent submissions, open requests.
  // The detections entry is the exception: pending work, so it stays above the fold on the owner's profile.
  // Editing collapses the page to the form alone, with Cancel and Save pinned in the sticky actions.
  // `wide` without a rail: the map, the charts and the lists fill the column the rail pages take.
  return (
    <PageShell
      back
      column="wide"
      title={<ProfileTitle name={profile.username} edit={edit} />}
      subtitle={edit.editing ? undefined : <ProfileIdentity profile={shownProfile} organizations={profile.organizations} />}
      actions={
        !edit.editing && (
          <ProfileActions
            canEdit={isOwn}
            edit={edit}
            share={{ path: profileHref(profile.username) }}
            icons={isOwn && <OwnProfileActions />}
          >
            {!isOwn && (
              <FollowButton
                username={profile.username}
                initialFollowing={profile.is_following}
                onChange={(following) => setFollowed({ username: profile.username, following })}
              />
            )}
          </ProfileActions>
        )
      }
      stickyActions={edit.editing ? <ProfileEditActions edit={edit} /> : undefined}
    >
      <ProfileHeaderEditFields name={profile.username} edit={edit} />

      {!edit.editing && isOwn && detectionCount > 0 && (
        <DetectionsEntry username={profile.username} count={detectionCount} />
      )}

      <BioField edit={edit} />

      <LinkedAccountsFields edit={edit} />

      {!edit.editing && (
        <>
          <ProfileMap username={profile.username} />

          <ProfileInsights username={profile.username} />

          <CasesSection username={profile.username} isOwn={isOwn} />

          <SourcesSection username={profile.username} isOwn={isOwn} />

          <RecentSubmissions
            profile={profile}
            submissions={submissions}
            isOwn={isOwn}
          />

          {openRequests && openRequests.length > 0 && (
            <OpenRequests profile={profile} requests={openRequests} />
          )}

          {assistEnabled && assistRuns && assistRuns.length > 0 && (
            <AssistRuns profile={profile} runs={assistRuns} />
          )}
        </>
      )}
    </PageShell>
  );
}
