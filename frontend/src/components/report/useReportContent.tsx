"use client";

import { useState, type ReactNode } from "react";
import { Flag } from "lucide-react";

import {
  REPORT_CONTACT_RETENTION_DAYS,
  REPORT_DETAILS_MAX_LEN,
  REPORT_DETAILS_MIN_LEN,
  REPORT_EMAIL_MAX_LEN,
  REPORT_NAME_MAX_LEN,
  REPORT_NAME_MIN_LEN,
  REPORT_REASON_LABELS,
  isTakedownReason,
  kindNoun,
  reportContent,
  type ContentReportReason,
  type ReportTargetKind,
} from "@/lib/reports";
import { useOptionalAuth } from "@/contexts/AuthContext";
import { useMutation } from "@/hooks/useMutation";
import { Button } from "@/components/ui/Button";
import { CharCounter } from "@/components/ui/CharCounter";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { FieldHelp } from "@/components/ui/FieldHelp";
import { Input, Textarea } from "@/components/ui/Input";
import { OptionSearch } from "@/components/ui/OptionSearch";
import { FORM_LABEL, FORM_SUCCESS_BANNER } from "@/components/ui/form-styles";

/**
 * The reader's "something is wrong with this" control, on every detail surface. One state machine,
 * two nodes: `trigger` is the red flag icon button closing the utilities tier next to the share
 * controls, and `panel` is the `ConfirmDialog` it opens, or the receipt once a report lands.
 *
 * Works signed out: those who most need to flag illegal or mislabelled footage rarely hold an
 * account, so the endpoint takes an anonymous write and `apiFetch` omits the CSRF header with no
 * session cookie.
 *
 * No reason is preselected. `graphic_not_flagged` stays a fast report (optional details, no
 * identity fields). Takedown reasons (`illegal_content`, `copyright`, `privacy`, `other`) collect
 * the DSA article 16 notice elements: substantiated explanation, full name or organization, email
 * address (omitted when reporting CSAM anonymously under Directive 2011/93/EU), and good-faith
 * confirmation.
 *
 * One hook for every reportable kind, parameterised by `kind`.
 */

const REASONS = Object.keys(REPORT_REASON_LABELS) as ContentReportReason[];
const SIMPLE_EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function useReportContent(
  kind: ReportTargetKind,
  targetId: string,
): {
  trigger: ReactNode;
  panel: ReactNode;
} {
  const auth = useOptionalAuth();
  const signedInEmail = auth?.user?.email ?? "";

  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState<ContentReportReason | null>(null);
  const [details, setDetails] = useState("");
  const [reporterName, setReporterName] = useState("");
  const [reporterEmail, setReporterEmail] = useState(signedInEmail);
  const [anonymousCsam, setAnonymousCsam] = useState(false);
  const [goodFaith, setGoodFaith] = useState(false);
  const [sent, setSent] = useState(false);
  const [sentEmail, setSentEmail] = useState<string | null>(null);
  const noun = kindNoun(kind);

  // The hook outlives the row it reports on (the map panel and client navigation swap `targetId`
  // under a mounted component). Reset so no draft or receipt carries to the next row.
  const targetKey = `${kind}:${targetId}`;
  const [prevTarget, setPrevTarget] = useState(targetKey);
  if (targetKey !== prevTarget) {
    setPrevTarget(targetKey);
    setOpen(false);
    setReason(null);
    setDetails("");
    setReporterName("");
    setReporterEmail(signedInEmail);
    setAnonymousCsam(false);
    setGoodFaith(false);
    setSent(false);
    setSentEmail(null);
  }

  const takedown = isTakedownReason(reason);
  const csamAnon = reason === "illegal_content" && anonymousCsam;
  const needsContact = takedown && !csamAnon;
  const trimmedDetails = details.trim();
  const trimmedName = reporterName.trim();
  const trimmedEmail = reporterEmail.trim().toLowerCase();

  const canSubmit =
    reason !== null &&
    (!takedown ||
      (trimmedDetails.length >= REPORT_DETAILS_MIN_LEN &&
        goodFaith &&
        (!needsContact ||
          (trimmedName.length >= REPORT_NAME_MIN_LEN &&
            SIMPLE_EMAIL_RE.test(trimmedEmail)))));

  const reportMutation = useMutation(
    () => {
      if (!reason) throw new Error("Reason is required");
      return reportContent(kind, targetId, {
        reason,
        details: trimmedDetails || null,
        ...(takedown
          ? {
              good_faith_confirmed: goodFaith,
              anonymous_csam: csamAnon,
              reporter_name: csamAnon ? null : trimmedName || null,
              reporter_email: csamAnon ? null : trimmedEmail || null,
            }
          : {}),
      });
    },
    {
      fallback: "Report failed",
      onSuccess: () => {
        setSentEmail(needsContact && trimmedEmail ? trimmedEmail : null);
        setSent(true);
        setOpen(false);
        setDetails("");
        setReporterName("");
        setAnonymousCsam(false);
        setGoodFaith(false);
      },
    }
  );

  const busy = reportMutation.loading;

  // The receipt replaces both nodes for the rest of the visit: a second report of the same row adds nothing.
  if (sent) {
    return {
      trigger: null,
      panel: (
        <div className={FORM_SUCCESS_BANNER} role="status">
          {sentEmail
            ? `Report received. A confirmation was sent to ${sentEmail}, and the decision will be sent to that address.`
            : `Report received. An admin reviews it and decides what happens to the ${noun}.`}
        </div>
      ),
    };
  }

  const trigger = (
    <Button
      icon
      variant="dangerGhost"
      aria-label="Report"
      title="Report"
      aria-haspopup="dialog"
      onClick={() => {
        reportMutation.reset();
        setReporterEmail((prev) => prev || signedInEmail);
        setOpen(true);
      }}
    >
      <Flag size={14} />
    </Button>
  );

  if (!open) return { trigger, panel: null };

  return {
    trigger,
    panel: (
      <ConfirmDialog
        title={`Report this ${noun}`}
        confirmLabel="Send report"
        confirmAction="report"
        busyLabel="Sending…"
        busy={busy}
        confirmDisabled={!canSubmit}
        error={reportMutation.error}
        onConfirm={() => void reportMutation.run()}
        onCancel={() => setOpen(false)}
      >
        <p>
          No account needed. Choose a reason and explain what is wrong so an admin
          can review this {noun}.
        </p>

        <div className="space-y-1.5 pt-1">
          <span className="flex items-center gap-1.5">
            <label htmlFor="report_reason" className={FORM_LABEL}>
              Reason
            </label>
            <FieldHelp concept="report_reason" />
          </span>
          <OptionSearch
            single
            id="report_reason"
            aria-label="Reason"
            placeholder="Select a reason"
            options={REASONS.map((value) => ({ value, label: REPORT_REASON_LABELS[value] }))}
            selected={reason ? [reason] : []}
            onChange={(next) => {
              const picked = (next[0] as ContentReportReason | undefined) ?? null;
              setReason(picked);
              if (picked !== "illegal_content") setAnonymousCsam(false);
            }}
          />
        </div>

        {reason !== null && (
          <div className="space-y-1.5 pt-1">
            <span className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-1.5">
                <label htmlFor="report_details" className={FORM_LABEL}>
                  Details
                </label>
                <FieldHelp concept="report_details" />
              </span>
              <CharCounter length={details.length} max={REPORT_DETAILS_MAX_LEN} />
            </span>
            <Textarea
              id="report_details"
              rows={3}
              maxLength={REPORT_DETAILS_MAX_LEN}
              value={details}
              onChange={(e) => setDetails(e.target.value)}
              placeholder={
                takedown
                  ? `Explain why this ${noun} is illegal or infringes a right (at least ${REPORT_DETAILS_MIN_LEN} characters).`
                  : "Optional. Anything the admin needs to judge this, in your own words."
              }
            />
            {takedown && trimmedDetails.length > 0 && trimmedDetails.length < REPORT_DETAILS_MIN_LEN && (
              <p className="text-xs text-neutral-500">
                At least {REPORT_DETAILS_MIN_LEN} characters required.
              </p>
            )}
          </div>
        )}

        {reason === "illegal_content" && (
          <label className="flex cursor-pointer items-start gap-2 pt-0.5 text-xs text-neutral-400">
            <input
              type="checkbox"
              className="mt-0.5 accent-orange-400"
              checked={anonymousCsam}
              onChange={(e) => setAnonymousCsam(e.target.checked)}
            />
            <span>
              Report anonymously (child sexual abuse material, DSA art. 16). Name
              and email are not required.
            </span>
          </label>
        )}

        {needsContact && (
          <div className="space-y-2.5 pt-1">
            <div className="space-y-1.5">
              <span className="flex items-center gap-1.5">
                <label htmlFor="report_reporter_name" className={FORM_LABEL}>
                  Full name or organization
                </label>
                <FieldHelp concept="report_contact" />
              </span>
              <Input
                id="report_reporter_name"
                type="text"
                autoComplete="name"
                maxLength={REPORT_NAME_MAX_LEN}
                value={reporterName}
                onChange={(e) => setReporterName(e.target.value)}
                placeholder="Jane Doe or Example NGO"
              />
            </div>

            <div className="space-y-1.5">
              <label htmlFor="report_reporter_email" className={FORM_LABEL}>
                Email address
              </label>
              <Input
                id="report_reporter_email"
                type="email"
                autoComplete="email"
                maxLength={REPORT_EMAIL_MAX_LEN}
                value={reporterEmail}
                onChange={(e) => setReporterEmail(e.target.value)}
                placeholder="you@example.org"
              />
              <p className="text-xs text-neutral-500">
                Used only for the receipt and decision emails. Erased{" "}
                {REPORT_CONTACT_RETENTION_DAYS} days after resolution.
              </p>
            </div>
          </div>
        )}

        {takedown && (
          <label className="flex cursor-pointer items-start gap-2 pt-1 text-xs text-neutral-300">
            <input
              type="checkbox"
              className="mt-0.5 accent-orange-400"
              checked={goodFaith}
              onChange={(e) => setGoodFaith(e.target.checked)}
            />
            <span>
              I confirm in good faith that the information and allegations in this
              report are accurate and complete.
            </span>
          </label>
        )}
      </ConfirmDialog>
    ),
  };
}
