"use client";

import { useState } from "react";

import { SourceBlock } from "@/components/sources/SourceBlock";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { ConfirmButton } from "@/components/ui/ConfirmButton";
import { ErrorNotice, FieldError } from "@/components/ui/ErrorNotice";
import { FieldLabel } from "@/components/ui/FieldLabel";
import { Input } from "@/components/ui/Input";
import { OptionSearch } from "@/components/ui/OptionSearch";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { useMutation } from "@/hooks/useMutation";
import { addCaseSource, removeCaseSource } from "@/lib/cases";
import {
  CAPTURE_DEVICE_LABELS,
  CAPTURE_DEVICES,
  SOURCE_TITLE_MAX_LEN,
  SOURCE_URL_MAX_LEN,
  sourceName,
  type CaptureDevice,
  type Source,
} from "@/lib/sources";

const CAPTURE_DEVICE_OPTIONS = CAPTURE_DEVICES.map((value) => ({
  value,
  label: CAPTURE_DEVICE_LABELS[value],
}));

/**
 * Collected sources attached directly to a case (`case_sources`). Hidden for non-owners when empty.
 * Reuses `SourceBlock` for every collected source and lets the owner add a URL source or detach
 * existing ones with an in-place red trash confirm.
 */
export function CaseSources({
  caseId,
  caseTitle,
  sources,
  isOwner,
  onChanged,
}: {
  caseId: string;
  caseTitle: string;
  sources: Source[];
  isOwner: boolean;
  onChanged: () => void;
}) {
  const [adding, setAdding] = useState(false);
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [captureDevice, setCaptureDevice] = useState<CaptureDevice | null>(null);
  const [urlError, setUrlError] = useState<string | null>(null);
  const [removingId, setRemovingId] = useState<string | null>(null);

  const add = useMutation(
    () =>
      addCaseSource(caseId, {
        source: {
          title: title.trim(),
          capture_device: captureDevice,
          is_graphic: false,
          links: [
            {
              url: url.trim(),
              posted_at: null,
              posted_at_precision: "instant",
              snapshot_url: null,
            },
          ],
          tag_ids: [],
        },
      }),
    {
      fallback: "Failed to add the source",
      onSuccess: () => {
        setUrl("");
        setTitle("");
        setCaptureDevice(null);
        setUrlError(null);
        setAdding(false);
        onChanged();
      },
    },
  );

  const remove = useMutation(
    async (sourceId: string) => {
      setRemovingId(sourceId);
      try {
        await removeCaseSource(caseId, sourceId);
      } finally {
        setRemovingId(null);
      }
    },
    {
      fallback: "Failed to remove the source",
      onSuccess: () => onChanged(),
    },
  );

  if (!isOwner && sources.length === 0) return null;

  const heading = sources.length > 0 ? `Sources (${sources.length})` : "Sources";

  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <SectionEyebrow title={heading} margin="none" />
        {isOwner && !adding && (
          <Button
            action="add"
            variant="secondary"
            onClick={() => {
              add.reset();
              setUrlError(null);
              setAdding(true);
            }}
          >
            Add source
          </Button>
        )}
      </div>

      {remove.error && <ErrorNotice error={remove.error} />}

      {isOwner && adding && (
        <Card dense>
          <form
            className="space-y-4"
            noValidate
            onSubmit={(e) => {
              e.preventDefault();
              if (add.loading) return;
              if (!url.trim()) {
                setUrlError("Enter a source URL.");
                return;
              }
              setUrlError(null);
              void add.run();
            }}
          >
            <div className="space-y-1.5">
              <FieldLabel label="Source URL" htmlFor="case_source_url" invalid={urlError !== null} />
              <Input
                id="case_source_url"
                type="url"
                value={url}
                maxLength={SOURCE_URL_MAX_LEN}
                invalid={urlError !== null}
                onChange={(e) => {
                  setUrl(e.target.value);
                  if (urlError) setUrlError(null);
                }}
                placeholder="https://t.me/channel/12345"
              />
              <FieldError alert>{urlError}</FieldError>
            </div>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
                <FieldLabel label="Source title" htmlFor="case_source_title" />
                <Input
                  id="case_source_title"
                  value={title}
                  maxLength={SOURCE_TITLE_MAX_LEN}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="Optional title"
                />
              </div>
              <div className="space-y-1.5">
                <FieldLabel label="Capture device" htmlFor="case_source_device" />
                <OptionSearch
                  single
                  id="case_source_device"
                  aria-label="Collected source capture device"
                  placeholder="Search capture devices"
                  options={CAPTURE_DEVICE_OPTIONS}
                  selected={captureDevice ? [captureDevice] : []}
                  onChange={(next) => setCaptureDevice((next[0] ?? null) as CaptureDevice | null)}
                />
              </div>
            </div>
            {add.error && <ErrorNotice error={add.error} />}
            <div className="flex flex-wrap items-center justify-end gap-2">
              <Button
                action="cancel"
                variant="ghost"
                disabled={add.loading}
                onClick={() => {
                  add.reset();
                  setUrlError(null);
                  setAdding(false);
                }}
              >
                Cancel
              </Button>
              <Button action="add" type="submit" variant="primary" disabled={add.loading}>
                {add.loading ? "Adding…" : "Add source"}
              </Button>
            </div>
          </form>
        </Card>
      )}

      {sources.length > 0 && (
        <div className="space-y-4">
          {sources.map((source, index) => (
            <SourceBlock
              key={source.id}
              source={source}
              index={index}
              alt={source.title || caseTitle}
              wide
              actions={
                isOwner && (
                  <ConfirmButton
                    icon
                    label={`Remove ${source.title || sourceName(index)}`}
                    disabled={removingId === source.id}
                    onConfirm={() => void remove.run(source.id)}
                  />
                )
              }
            />
          ))}
        </div>
      )}
    </section>
  );
}
