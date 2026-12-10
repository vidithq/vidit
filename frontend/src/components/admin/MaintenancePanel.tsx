"use client";

import { useState } from "react";

import { sendCompletionDigests, type AdminMaintenanceResult } from "@/lib/admin";
import { useMutation } from "@/hooks/useMutation";
import { ActionReceipt } from "@/components/admin/ActionReceipt";
import { Card } from "@/components/ui/Card";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";

const DIGEST_LABEL = "Send completion digests";

const COUNT_LABELS: Record<keyof AdminMaintenanceResult, string> = {
  analysts_notified: "Analysts emailed",
  drafts_pending: "Drafts the emails covered",
  digest_send_failures: "Failed sends",
};

/**
 * On-demand completion digest dispatch (`POST /admin/maintenance/send-completion-digests`):
 * audited and capped at 200 analysts per run. Run again to reach the remaining analysts.
 */
export function MaintenancePanel() {
  const [receipt, setReceipt] = useState<AdminMaintenanceResult | null>(null);
  const run = useMutation(sendCompletionDigests, {
    fallback: "Maintenance job failed",
    onSuccess: setReceipt,
  });

  return (
    <Card as="section">
      <header>
        <SectionEyebrow title="Maintenance" margin="none" />
        <p className="text-xs text-neutral-500 mt-0.5">
          Email each analyst holding unpublished drafts their count, 200 analysts per run.
        </p>
      </header>

      {run.error && <ErrorNotice error={run.error} />}

      <div className="flex flex-wrap gap-2">
        <ConfirmButton
          action="send"
          label={DIGEST_LABEL}
          disabled={run.loading}
          onConfirm={() => run.run()}
        />
      </div>

      {receipt && (
        <ActionReceipt action="Done" header={<span className="font-medium">{DIGEST_LABEL}</span>}>
          {(Object.keys(COUNT_LABELS) as (keyof AdminMaintenanceResult)[]).map((key) => (
            <div key={key} className="text-neutral-500">
              {COUNT_LABELS[key]}: {receipt[key]}
            </div>
          ))}
        </ActionReceipt>
      )}
    </Card>
  );
}
