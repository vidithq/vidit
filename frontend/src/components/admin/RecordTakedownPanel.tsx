"use client";

import { useState } from "react";

import { ActionReceipt } from "@/components/admin/ActionReceipt";
import { ACTION_ICONS, Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { Input } from "@/components/ui/Input";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { SegmentedControl } from "@/components/ui/SegmentedControl";
import { FORM_LABEL } from "@/components/ui/form-styles";
import { useMutation } from "@/hooks/useMutation";
import { idIn, setTakedown, type TakedownKind } from "@/lib/admin";
import { formatInstant } from "@/lib/format";

const KIND_META: Record<TakedownKind, { label: string; placeholder: string }> = {
  case: { label: "Case", placeholder: "Case ID or link" },
  site: { label: "Site", placeholder: "Site ID or link" },
  source: { label: "Source", placeholder: "Source ID or link" },
  assist_run: { label: "Assist run", placeholder: "Assist run ID or link" },
};

interface TakedownReceipt {
  kind: TakedownKind;
  label: string;
  hidden_at: string | null;
}

/** Withhold or restore a case, site, source, or assist run by pasted ID or link. */
export function RecordTakedownPanel() {
  const [kind, setKind] = useState<TakedownKind>("case");
  const [text, setText] = useState("");
  const [receipt, setReceipt] = useState<TakedownReceipt | null>(null);
  const id = idIn(text);

  const moderate = useMutation(
    async (hidden: boolean): Promise<TakedownReceipt> => {
      const targetId = id ?? "";
      if (kind === "case") {
        const res = await setTakedown("case", targetId, hidden);
        return { kind, label: res.title, hidden_at: res.hidden_at };
      }
      if (kind === "site") {
        const res = await setTakedown("site", targetId, hidden);
        return { kind, label: res.name, hidden_at: res.hidden_at };
      }
      if (kind === "source") {
        const res = await setTakedown("source", targetId, hidden);
        return { kind, label: res.title || res.source_id, hidden_at: res.hidden_at };
      }
      const res = await setTakedown("assist_run", targetId, hidden);
      return { kind, label: res.assist_run_id, hidden_at: res.hidden_at };
    },
    {
      fallback: "Moderation failed",
      onSuccess: setReceipt,
    },
  );

  const disabled = moderate.loading || id === null;

  return (
    <Card as="section">
      <header className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <SectionEyebrow title="Withhold or restore a record" margin="none" />
          <p className="text-xs text-neutral-500 mt-0.5">
            Withhold removes the record from every read except an admin&apos;s. Restore puts it back.
          </p>
        </div>
        <SegmentedControl<TakedownKind>
          aria-label="Record type"
          value={kind}
          onChange={(next) => {
            setKind(next);
            setText("");
            moderate.reset();
          }}
          options={[
            { value: "case", label: "Case" },
            { value: "site", label: "Site" },
            { value: "source", label: "Source" },
            { value: "assist_run", label: "Assist run" },
          ]}
        />
      </header>

      <div className="space-y-1">
        <label className={FORM_LABEL} htmlFor="record-takedown-id">
          {KIND_META[kind].label} (ID or link)
        </label>
        <Input
          variant="compact"
          id="record-takedown-id"
          placeholder={KIND_META[kind].placeholder}
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            moderate.reset();
          }}
        />
      </div>

      {moderate.error && <ErrorNotice error={moderate.error} />}

      <div className="flex flex-wrap gap-2">
        <Button
          action="show"
          variant="secondary"
          disabled={disabled}
          onClick={() => void moderate.run(false)}
        >
          Restore
        </Button>
        <ConfirmButton
          action="hide"
          label="Withhold"
          disabled={disabled}
          onConfirm={() => moderate.run(true)}
        />
      </div>

      {receipt && (
        <ActionReceipt
          action={receipt.hidden_at ? "Withheld" : "Restored"}
          danger={receipt.hidden_at !== null}
          header={
            <>
              <ACTION_ICONS.case size={12} className="text-orange-400" />
              <span className="font-medium">
                {KIND_META[receipt.kind].label}: {receipt.label}
              </span>
            </>
          }
        >
          <div className="text-neutral-500">
            {receipt.hidden_at
              ? `Hidden since ${formatInstant(receipt.hidden_at)}.`
              : "Visible on every public read."}
          </div>
        </ActionReceipt>
      )}
    </Card>
  );
}
