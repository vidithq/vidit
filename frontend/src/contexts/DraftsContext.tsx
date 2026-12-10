"use client";

import { createContext, useContext, type ReactNode } from "react";

import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import {
  draftsPath,
  type PaginatedEventDetails,
} from "@/lib/eventMeta";

interface DraftsValue {
  /** Count of the signed-in user's drafts to review (`draft` events); 0 when logged out or none. */
  count: number;
  /** Re-fetch after a submit or reject so the sidebar dot and profile entry update. */
  refresh: () => void;
}

const DraftsContext = createContext<DraftsValue>({
  count: 0,
  refresh: () => {},
});

/** One shared fetch of "how many drafts await me" for the sidebar dot and profile entry;
 * the endpoint is owner-scoped, so it always reflects the signed-in user. */
export function DraftsProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const { data, refetch } = useApiResource<PaginatedEventDetails>(
    user ? draftsPath(1, 1) : null
  );
  return (
    <DraftsContext.Provider
      value={{ count: data?.total ?? 0, refresh: refetch }}
    >
      {children}
    </DraftsContext.Provider>
  );
}

export function useDraftsCount(): DraftsValue {
  return useContext(DraftsContext);
}
