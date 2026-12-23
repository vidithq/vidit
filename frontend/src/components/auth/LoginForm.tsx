"use client";

import { useState } from "react";
import { useSearchParams } from "next/navigation";
import { useAuth } from "@/contexts/AuthContext";
import { useMutation } from "@/hooks/useMutation";
import Link from "next/link";
import { AuthCard } from "@/components/auth/AuthCard";
import { TEXT_LINK } from "@/components/ui/styles";
import { FORM_LABEL_COMPACT, FORM_SUCCESS_BANNER } from "@/components/ui/form-styles";
import { Button } from "@/components/ui/Button";
import { IncompleteFormAnnouncer } from "@/components/ui/IncompleteFormAnnouncer";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { Input } from "@/components/ui/Input";
import { blankFields, useIncompleteForm } from "@/hooks/useIncompleteForm";
import { ErrorNotice } from "@/components/ui/ErrorNotice";

interface Props {
  onSuccess: () => void;
}

export default function LoginForm({ onSuccess }: Props) {
  const { login } = useAuth();
  const params = useSearchParams();
  // Set by /reset-password on success: shows a one-time confirmation that the new password is live.
  const justReset = params.get("reset") === "ok";
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [emailInvalid, setEmailInvalid] = useState(false);
  const incomplete = useIncompleteForm<"email" | "password">();
  const { invalidKeys } = incomplete;

  const submitLogin = useMutation(() => login(email, password), {
    fallback: "Login failed",
    onSuccess: () => onSuccess(),
  });
  const { error, setError, reset } = submitLogin;
  const submitting = submitLogin.loading;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const missing = blankFields([
      { key: "email", label: "Email", value: email },
      { key: "password", label: "Password", value: password },
    ]);
    if (missing.length) {
      setEmailInvalid(false);
      reset();
      incomplete.flagIncomplete(missing);
      return;
    }
    incomplete.clearIncomplete();
    if (!email.includes("@")) {
      setEmailInvalid(true);
      setError("Sign in with your email address, not your username.");
      return;
    }
    setEmailInvalid(false);
    await submitLogin.run();
  };

  return (
    <AuthCard title="Sign in to Vidit" subtitle="OSINT/GEOINT geolocation platform">
      <form onSubmit={handleSubmit} noValidate className="space-y-4">
        <IncompleteFormAnnouncer
          attempt={incomplete.validationAttempt}
          missing={incomplete.missingFields.map((m) => m.label)}
        />
        {justReset && !error && (
          <div className={FORM_SUCCESS_BANNER}>
            Password reset, sign in with your new password.
          </div>
        )}
        {error && (
          <ErrorNotice error={error} />
        )}

        <div className="space-y-1">
          <FieldLabel
            htmlFor="email"
            label="Email"
            invalid={invalidKeys.has("email") || emailInvalid}
            className={FORM_LABEL_COMPACT}
          />
          <Input
            id="email"
            invalid={invalidKeys.has("email") || emailInvalid}
            type="email"
            autoComplete="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => {
              setEmail(e.target.value);
              setEmailInvalid(false);
            }}
          />
        </div>

        <div>
          <div className="flex items-baseline justify-between mb-1">
            <FieldLabel
              htmlFor="password"
              label="Password"
              invalid={invalidKeys.has("password")}
              className={FORM_LABEL_COMPACT}
            />
            <Link
              href="/forgot-password"
              className={`text-[10px] ${TEXT_LINK}`}
            >
              Forgot?
            </Link>
          </div>
          <Input
            id="password"
            invalid={invalidKeys.has("password")}
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </div>

        <Button
          action="signIn"
          variant="primary"
          fullWidth
          type="submit"
          disabled={submitting}
        >
          {submitting ? "Signing in..." : "Sign in"}
        </Button>
      </form>

      <p className="text-center text-xs text-neutral-400">
        No account?{" "}
        <Link href="/register" className={TEXT_LINK}>
          Register with an invite code
        </Link>
      </p>

      <p className="text-center text-[11px] text-neutral-500">
        Didn&apos;t receive your confirmation email?{" "}
        <Link
          href="/resend-confirmation"
          className={TEXT_LINK}
        >
          Resend it
        </Link>
      </p>
    </AuthCard>
  );
}
