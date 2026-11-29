"use client";

import { useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { useMutation } from "@/hooks/useMutation";
import { loginNext } from "@/lib/navigation";
import { followUser, unfollowUser } from "@/lib/users";
import { Button } from "@/components/ui/Button";
import { ErrorNotice } from "@/components/ui/ErrorNotice";

interface FollowButtonProps {
  username: string;
  initialFollowing: boolean;
  /** Called with the new state as soon as the click lands, and with the old one if the request fails. */
  onChange?: (following: boolean) => void;
}

export default function FollowButton({
  username,
  initialFollowing,
  onChange,
}: FollowButtonProps) {
  const [following, setFollowing] = useState(initialFollowing);
  const pendingWasFollowingRef = useRef(initialFollowing);
  const { user } = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  const toggle = useMutation(
    async (wasFollowing: boolean) => {
      try {
        await (wasFollowing ? unfollowUser(username) : followUser(username));
      } catch (err) {
        setFollowing(wasFollowing);
        onChange?.(wasFollowing);
        throw err;
      }
    },
    {
      onError: () =>
        pendingWasFollowingRef.current
          ? "Couldn't unfollow, try again"
          : "Couldn't follow, try again",
    },
  );

  const toggleFollow = () => {
    // Following requires an account and the profile page is public, so the proxy can't intercept:
    // route through login and return here.
    if (!user) {
      router.push(loginNext(pathname ?? "/"));
      return;
    }
    const wasFollowing = following;
    pendingWasFollowingRef.current = wasFollowing;
    setFollowing(!wasFollowing);
    onChange?.(!wasFollowing);
    void toggle.run(wasFollowing);
  };

  return (
    <div className="inline-flex flex-col items-end gap-1">
      <Button
        action={toggle.loading ? undefined : following ? "following" : "follow"}
        variant={following ? "secondary" : "primary"}
        onClick={toggleFollow}
        disabled={toggle.loading}
      >
        {toggle.loading && <Loader2 size={14} className="animate-spin" />}
        {following ? "Following" : "Follow"}
      </Button>
      {toggle.error && <ErrorNotice error={toggle.error} />}
    </div>
  );
}
