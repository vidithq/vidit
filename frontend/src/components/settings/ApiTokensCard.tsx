"use client";

import { useState } from "react";
import { Copy } from "lucide-react";

import { useApiResource } from "@/hooks/useApiResource";
import { useCopyToClipboard } from "@/hooks/useCopyToClipboard";
import { blankFields, useIncompleteForm } from "@/hooks/useIncompleteForm";
import { useMutation } from "@/hooks/useMutation";
import { API_TOKEN_NAME_MAX_LEN } from "@/lib/api-constants";
import {
  API_TOKENS_PATH,
  createApiToken,
  revokeApiToken,
  type ApiTokenCreated,
  type ApiTokenList,
} from "@/lib/apiTokens";
import { formatDate } from "@/lib/format";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { CopyButton } from "@/components/ui/CopyButton";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { IncompleteFormAnnouncer } from "@/components/ui/IncompleteFormAnnouncer";
import { Input } from "@/components/ui/Input";
import { Pill } from "@/components/ui/Pill";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { FORM_SUCCESS_BANNER, LIST_TILE } from "@/components/ui/form-styles";

/** The new secret, shown once: the API keeps only its hash, so a reload drops it for good. */
function NewToken({ created }: { created: ApiTokenCreated }) {
  const { copied, copy } = useCopyToClipboard();
  return (
    <div className={`${FORM_SUCCESS_BANNER} space-y-2`}>
      <p>Copy this token now. It is not shown again.</p>
      <div className="flex items-center gap-2">
        <code className="min-w-0 flex-1 break-all font-mono text-xs">{created.token}</code>
        <CopyButton
          label={`Copy the token ${created.name}`}
          announce="Token copied"
          icon={<Copy size={14} />}
          copied={copied}
          onClick={() => void copy(created.token)}
        />
      </div>
    </div>
  );
}

/** Personal API tokens: name and create one, copy its secret once, and revoke one. */
export function ApiTokensCard() {
  const { data, error, refetch } = useApiResource<ApiTokenList>(API_TOKENS_PATH);
  const [name, setName] = useState("");
  const [created, setCreated] = useState<ApiTokenCreated | null>(null);
  const incomplete = useIncompleteForm<"name">();

  const create = useMutation(() => createApiToken(name.trim()), {
    fallback: "Could not create the token. Try again.",
    onSuccess: (token) => {
      setName("");
      setCreated(token);
      refetch();
    },
  });

  const revoke = useMutation((id: string) => revokeApiToken(id), {
    fallback: "Could not revoke the token. Try again.",
    onSuccess: (_result, id) => {
      if (created?.id === id) setCreated(null);
      refetch();
    },
  });

  const tokens = Array.isArray(data?.items) ? data.items : [];

  const onSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    revoke.reset();
    const missing = blankFields([{ key: "name", label: "Token name", value: name }]);
    if (missing.length) {
      create.reset();
      incomplete.flagIncomplete(missing);
      return;
    }
    incomplete.clearIncomplete();
    void create.run();
  };

  return (
    <Card>
      <SectionEyebrow title="API tokens" concept="api_tokens" margin="none" />

      <ErrorNotice error={error} onRetry={refetch} />
      <ErrorNotice error={create.error ?? revoke.error} />

      <form onSubmit={onSubmit} noValidate className="flex flex-wrap items-center gap-3">
        <IncompleteFormAnnouncer
          attempt={incomplete.validationAttempt}
          missing={incomplete.missingFields.map((m) => m.label)}
        />
        <Input
          aria-label="Token name"
          placeholder="Token name"
          autoComplete="off"
          maxLength={API_TOKEN_NAME_MAX_LEN}
          invalid={incomplete.invalidKeys.has("name")}
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="min-w-0 flex-1"
        />
        <Button action="add" type="submit" variant="primary" disabled={create.loading}>
          {create.loading ? "Creating…" : "Create token"}
        </Button>
      </form>

      {created && <NewToken created={created} />}

      {tokens.length > 0 && (
        <ul className="space-y-2">
          {tokens.map((token) => (
            <li key={token.id} className={`${LIST_TILE} flex items-center gap-2`}>
              <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1">
                <span className="min-w-0 break-words text-sm text-neutral-100">{token.name}</span>
                <Pill className="font-mono">{token.prefix}</Pill>
                <span className="text-xs text-neutral-500">
                  Created {formatDate(token.created_at)}
                  {" · "}
                  {token.last_used_at ? `Used ${formatDate(token.last_used_at)}` : "Never used"}
                </span>
              </div>
              <ConfirmButton
                icon
                label={`Revoke ${token.name}`}
                disabled={revoke.loading}
                onConfirm={() => {
                  create.reset();
                  void revoke.run(token.id);
                }}
              />
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
