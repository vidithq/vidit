"use client";

import Link from "next/link";
import { Mail } from "lucide-react";
import { AuthCard } from "@/components/auth/AuthCard";
import { SingleEmailFlow } from "@/components/auth/SingleEmailFlow";
import { TEXT_LINK } from "@/components/ui/styles";
import { CONFIRMATION_TOKEN_MINUTES } from "@/lib/api-constants";
import { formatMinutes } from "@/lib/format";

/** Resend surface for users who closed `/registration-pending`; same UX whether or not the address matched, so it cannot enumerate. */
export default function ResendConfirmationPage() {
  return (
    <AuthCard
      icon={Mail}
      title="Resend confirmation link"
      subtitle="If an account is pending confirmation for your email, we'll send a fresh link to your inbox."
      footer={
        <>
          Already confirmed?{" "}
          <Link href="/login" className={TEXT_LINK}>
            Sign in
          </Link>
        </>
      }
    >
      <SingleEmailFlow
        endpoint="/auth/resend-confirmation"
        submitLabel="Send a fresh link"
        placeholder="the address you registered with"
        renderSent={(email, reset) => (
          <div className="space-y-4">
            <p className="text-xs text-neutral-300">
              Sent. Check your inbox at{" "}
              <span className="text-orange-300">{email}</span>. The link
              expires in {formatMinutes(CONFIRMATION_TOKEN_MINUTES)}.
            </p>
            <p className="text-[11px] text-neutral-500">
              We don&apos;t say whether this address has an account waiting for
              confirmation. If it has none, no email arrives.
            </p>
            <button
              type="button"
              onClick={reset}
              className={`text-[11px] ${TEXT_LINK}`}
            >
              Send to a different address
            </button>
          </div>
        )}
      />
    </AuthCard>
  );
}
