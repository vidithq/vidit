"use client";

import { useEffect, useState } from "react";

import { sourcesBlockWrite } from "@/components/sources/SourcesField";
import { useMutation } from "@/hooks/useMutation";
import type { MissingField } from "@/lib/eventMeta";
import { UPLOADS_RUNNING_MESSAGE, sourceWriteError, uploadsRunning } from "@/lib/sources";

import type { EventFormState } from "./EventFormFields";
import { usePublishAction, type PublishAction } from "@/components/records/PublishActions";

export const CITING_PAUSED = Symbol("citing_paused");
export const CITING_ASK_NOTE = Symbol("citing_ask_note");

export interface CitingPublishOverride {
  pickedEventIds: string[];
  sourceIdsByEvent: Record<string, string[]>;
  note: string;
}

interface EventWriteOverride {
  citing?: CitingPublishOverride;
  warningsConfirmed?: boolean;
  draftConfirmed?: boolean;
}

/** What a failed write prints when the server names no reason, one sentence per write kind. */
export const WRITE_FALLBACK = {
  publish: "Couldn't publish.",
  version: "Couldn't publish this version.",
} as const;

/** Why a write holds while a proof image is staging through `POST /uploads`. */
export const PROOF_UPLOADS_RUNNING_MESSAGE = "Wait for the proof images to finish uploading.";

/** One write of an event form, as `PublishActions` reads it. */
export interface EventWrite {
  action: PublishAction;
  busy: boolean;
  error: string | null;
  /** What the write's floor still misses, live: the count on its button. */
  missing: MissingField[];
  reset: () => void;
  commit: (override?: EventWriteOverride) => void;
}

/** The slice of `EventFormState` read by `useEventWrite`. */
export interface EventWriteForm {
  publishMissing: EventFormState["publishMissing"];
  taxonomy: Pick<EventFormState["taxonomy"], "blockedMessage">;
  fields: Pick<EventFormState["fields"], "sources">;
  proofUploading: EventFormState["proofUploading"];
  flagIncomplete: EventFormState["flagIncomplete"];
  clearIncomplete: EventFormState["clearIncomplete"];
}

/**
 * One write of an event form: the mutation, the gate every click runs, and the click's arming
 * (`usePublishAction`). The gate runs in one order on every form:
 *
 * 1. Clear the banner and the red outlines.
 * 2. Wait for the conflict options: before they load, a missing conflict cannot be told from one
 *    still loading, so the banner says which.
 * 3. A running proof image upload holds the write before the floor: the image is not in the
 *    proof yet, so the floor would report it missing. The hold clears itself when the upload ends.
 * 4. The floor: every missing field turns red at once.
 * 5. The sources' hold (`sourcesBlockWrite`): a running source upload, which the floor already
 *    counts as a file, or a pasted snapshot that cannot be one.
 * 6. `extraCheck`, the surface's own refusal.
 *
 * A refusal at 2, 3, 5 or 6 prints in the banner.
 */
export function useEventWrite<R>(
  form: EventWriteForm,
  {
    post,
    fallback,
    onSuccess,
    onError,
    confirm,
    ask,
    extraCheck,
    beforeWrite,
  }: {
    post: (
      override?: EventWriteOverride,
    ) => Promise<R | typeof CITING_PAUSED | typeof CITING_ASK_NOTE>;
    /** One of `WRITE_FALLBACK`. */
    fallback: string;
    onSuccess: (result: R) => void;
    /** Maps a refusal the source errors do not cover; `undefined` falls through to them. */
    onError?: (err: unknown) => string | undefined;
    /** The armed sentence: set, a first click arms (see `usePublishAction`). */
    confirm?: string;
    /** A first click opens the button's panel (see `usePublishAction`). */
    ask?: boolean;
    /** The last gate: a message holds the write and prints in the banner. */
    extraCheck?: () => string | null;
    /** Runs once validation passes; returning false opens a click-time dialog instead of starting the write. */
    beforeWrite?: () => boolean;
  },
): EventWrite {
  const askState = useState(false);
  const mutation = useMutation<
    R | typeof CITING_PAUSED | typeof CITING_ASK_NOTE,
    [override?: EventWriteOverride]
  >((override?: EventWriteOverride) => post(override), {
    fallback,
    onError: (err) => onError?.(err) ?? sourceWriteError(err),
    onSuccess: (result) => {
      if (result === CITING_PAUSED) return;
      if (result === CITING_ASK_NOTE) {
        askState[1](true);
        return;
      }
      onSuccess(result);
    },
  });
  const missing = form.publishMissing;

  const hold = (message: string) => {
    mutation.setError(message);
    return false;
  };

  const uploading = form.proofUploading || uploadsRunning(form.fields.sources);
  const { error: held, reset: clearHold } = mutation;
  useEffect(() => {
    if (!uploading && (held === PROOF_UPLOADS_RUNNING_MESSAGE || held === UPLOADS_RUNNING_MESSAGE)) {
      clearHold();
    }
  }, [uploading, held, clearHold]);

  const action = usePublishAction({
    check: () => {
      mutation.reset();
      form.clearIncomplete();
      if (form.taxonomy.blockedMessage !== null) {
        return hold(form.taxonomy.blockedMessage);
      }
      if (form.proofUploading) return hold(PROOF_UPLOADS_RUNNING_MESSAGE);
      if (missing.length) {
        form.flagIncomplete(missing);
        return false;
      }
      const blocked =
        sourcesBlockWrite(form.fields.sources) ?? extraCheck?.() ?? null;
      if (blocked !== null) return hold(blocked);
      return beforeWrite ? beforeWrite() : true;
    },
    write: () => void mutation.run(),
    confirm,
    ask,
    askState,
  });

  return {
    action,
    busy: mutation.loading,
    error: mutation.error,
    missing,
    reset: mutation.reset,
    commit: (override?: EventWriteOverride) => void mutation.run(override),
  };
}
