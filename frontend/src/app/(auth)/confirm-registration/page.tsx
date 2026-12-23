"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { apiFetch } from "@/lib/api";
import { readError, type ReadableError } from "@/lib/errors";
import { useAuth } from "@/contexts/AuthContext";
import { AuthCard } from "@/components/auth/AuthCard";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { TEXT_LINK } from "@/components/ui/styles";
import { PageLoading } from "@/components/ui/PageShell";
import { CONFIRMATION_TOKEN_MINUTES } from "@/lib/api-constants";
import { formatMinutes } from "@/lib/format";
import { submitHref } from "@/lib/routes";

type State = "confirming" | "success" | "invalid" | "unanswered";
type DisplayState = State | "signed_in";

// Below this the token cannot be one the backend minted, so no request is spent on it.
const MIN_TOKEN_LENGTH = 10;

/** Consumes the single-use token on mount; the backend sets session and CSRF cookies in the same
 * response. A refused token reads as expired or invalid, whatever the refusal; no answer offers
 * Retry, since the token is still unspent. */
function ConfirmInner() {
  const params = useSearchParams();
  const token = params.get("token") ?? "";
  const tooShort = token.length < MIN_TOKEN_LENGTH;
  const [state, setState] = useState<State>(tooShort ? "invalid" : "confirming");
  const [fault, setFault] = useState<ReadableError | null>(null);
  const [attempt, setAttempt] = useState(0);
  const { user, loading: authLoading, refresh } = useAuth();

  // The token is single use: a second request for one attempt (a Strict Mode re-run) would find
  // it spent and report the link invalid.
  const ranFor = useRef(-1);

  useEffect(() => {
    if (tooShort || ranFor.current === attempt) return;
    ranFor.current = attempt;
    apiFetch("/auth/confirm-registration", {
      method: "POST",
      body: JSON.stringify({ token }),
    })
      .then(async () => {
        try {
          await refresh();
        } catch {
          /* non-fatal: the next page load catches up */
        }
        setState("success");
      })
      .catch((err: unknown) => {
        const readable = readError(err);
        setFault(readable);
        setState(readable.title ? "unanswered" : "invalid");
      });
  }, [token, tooShort, refresh, attempt]);

  const displayState: DisplayState =
    state === "invalid" && authLoading
      ? "confirming"
      : state === "invalid" && user !== null
        ? "signed_in"
        : state;

  const title = {
    confirming: "Confirming your account…",
    success: "Account confirmed",
    signed_in: "Already signed in",
    invalid: "Link expired or invalid",
    unanswered: "Account not confirmed yet",
  }[displayState];

  return (
    <AuthCard title={title}>
      {displayState === "confirming" && (
        <p className="text-xs text-neutral-400">One moment.</p>
      )}

      {displayState === "success" && (
        <>
          <p className="text-xs text-neutral-400">
            Welcome to Vidit. Bring the geolocations you already posted on X
            onto the map, or start with a short tour of the site.
          </p>
          <div className="flex flex-col gap-2">
            <Link href={submitHref("bulk")} className={buttonClasses("primary", { fullWidth: true })}>
              <ActionIcon action="import" />
              Import your X archive
            </Link>
            <Link href="/guide" className={buttonClasses("secondary", { fullWidth: true })}>
              <ActionIcon action="guide" />
              Read Getting started
            </Link>
          </div>
        </>
      )}

      {displayState === "signed_in" && (
        <>
          <p className="text-xs text-neutral-400">
            Your account is already confirmed and active.
          </p>
          <div className="flex flex-col gap-2">
            <Link href="/map" className={buttonClasses("primary", { fullWidth: true })}>
              <ActionIcon action="map" />
              Open map
            </Link>
            <Link href="/guide" className={buttonClasses("secondary", { fullWidth: true })}>
              <ActionIcon action="guide" />
              Read Getting started
            </Link>
          </div>
        </>
      )}

      {displayState === "invalid" && (
        <>
          <p className="text-xs text-neutral-400">
            A confirmation link works once and expires after{" "}
            {formatMinutes(CONFIRMATION_TOKEN_MINUTES)}.
          </p>
          <p className="text-xs">
            <Link href="/resend-confirmation" className={TEXT_LINK}>
              Get a new confirmation link
            </Link>
          </p>
        </>
      )}

      {displayState === "unanswered" && (
        <ErrorNotice
          error={fault}
          onRetry={() => {
            setState("confirming");
            setAttempt((n) => n + 1);
          }}
        />
      )}
    </AuthCard>
  );
}

export default function ConfirmRegistrationPage() {
  return (
    <Suspense
      fallback={<PageLoading variant="line" />}
    >
      <ConfirmInner />
    </Suspense>
  );
}
