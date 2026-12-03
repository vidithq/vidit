import type { ReactNode } from "react";

import { ErrorNotice } from "@/components/ui/ErrorNotice";
import { LoadMoreRow } from "@/components/ui/LoadMoreRow";
import { PageLoading } from "@/components/ui/PageShell";

type Walk = Parameters<typeof LoadMoreRow>[0]["walk"] & {
  items: readonly unknown[];
  loading: boolean;
};

export function VersionHistory({ walk, children }: { walk?: Walk; children: ReactNode }) {
  if (!walk) {
    return <div className="grid gap-2 sm:grid-cols-[auto_1fr] sm:gap-x-3">{children}</div>;
  }
  const historyError = walk.items.length === 0 ? walk.error : null;
  return (
    <>
      {historyError && <ErrorNotice error={historyError} />}
      {walk.loading ? (
        <PageLoading variant="line" />
      ) : (
        <>
          {/* Subgrid aligns the name pill column across every row. */}
          <div className="grid gap-2 sm:grid-cols-[auto_1fr] sm:gap-x-3">{children}</div>
          <LoadMoreRow walk={walk} />
        </>
      )}
    </>
  );
}
