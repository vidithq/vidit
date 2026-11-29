import { PageError, PageLoading } from "@/components/ui/PageShell";
import type { ReadableError } from "@/lib/errors";

export type VersionGateState =
  | { status: "loading" }
  | { status: "error"; error: ReadableError; onRetry?: () => void };

export function VersionGate({ state }: { state: VersionGateState }) {
  return state.status === "error" ? (
    <PageError error={state.error} onRetry={state.onRetry} />
  ) : (
    <PageLoading />
  );
}
