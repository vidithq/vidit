"use client";

import { Button } from "@/components/ui/Button";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { useMutation } from "@/hooks/useMutation";
import type { InviteAnswer } from "@/lib/geolocatorCredit";

/** Accept and Decline controls for event geolocator and organization invitations. */
export function InviteAnswerButtons({
  answer: post,
  onAnswered,
}: {
  answer: (choice: InviteAnswer) => Promise<unknown>;
  onAnswered: () => void;
}) {
  const answer = useMutation(post, {
    fallback: "Failed to answer the invitation",
    onSuccess: onAnswered,
  });
  return (
    <>
      <Button action="accept" onClick={() => void answer.run("accept")} disabled={answer.loading}>
        Accept
      </Button>
      <Button
        action="remove"
        variant="ghost"
        onClick={() => void answer.run("decline")}
        disabled={answer.loading}
      >
        Decline
      </Button>
      {answer.error && <ErrorNotice error={answer.error} className="basis-full" />}
    </>
  );
}
