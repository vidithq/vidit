"use client";

import { renderProof } from "@/components/records/ProofBody";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { PageLoading, PageShell } from "@/components/ui/PageShell";
import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { useMutation } from "@/hooks/useMutation";
import { TERMS_PATH, acceptTerms, type Terms } from "@/lib/terms";

/** The Terms of Service of the instance, with the acceptance of a signed-in analyst who still
 *  owes it. */
export function TermsDocument() {
  const { user, refresh } = useAuth();
  const { data: terms, error, loading, refetch } = useApiResource<Terms | null>(TERMS_PATH);
  const accept = useMutation(acceptTerms, {
    fallback: "Could not record your acceptance.",
    onSuccess: refresh,
  });

  return (
    <PageShell
      title="Terms of Service"
      subtitle={terms && `Version ${terms.version}`}
      back
      backFallback="/about"
      stickyActions={
        terms && user?.needs_terms_acceptance ? (
          <Button
            action="accept"
            variant="primary"
            disabled={accept.loading}
            onClick={() => void accept.run(terms.version)}
          >
            {accept.loading ? "Accepting…" : "Accept the Terms of Service"}
          </Button>
        ) : undefined
      }
    >
      <ErrorNotice error={accept.error} />
      {error ? (
        <ErrorNotice error={error} onRetry={refetch} />
      ) : loading ? (
        <PageLoading variant="line" />
      ) : (
        <Card as="section">
          <div className="space-y-3 text-sm text-neutral-300 leading-relaxed [&_ol]:space-y-2 [&_strong]:text-neutral-100">
            {terms ? (
              renderProof(terms.html)
            ) : (
              <p>The operator of this instance has not published Terms of Service.</p>
            )}
          </div>
        </Card>
      )}
    </PageShell>
  );
}
