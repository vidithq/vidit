"use client";

import { createContext, useContext, type ReactNode } from "react";

import { useAuth } from "@/contexts/AuthContext";
import { useApiResource } from "@/hooks/useApiResource";
import { assistConfigPath, type AssistConfigRead } from "@/lib/assist";

interface AssistConfigValue {
  config: AssistConfigRead | null;
  enabled: boolean;
  loading: boolean;
  refresh: () => void;
}

const AssistConfigContext = createContext<AssistConfigValue>({
  config: null,
  enabled: false,
  loading: false,
  refresh: () => {},
});

/**
 * Shared fetch of `GET /api/v1/assist/config` for the sidebar nav entry and `/assist` workspace.
 * Scoped to signed-in sessions because the sidebar link and creation workspace require auth.
 */
export function AssistConfigProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const { data, loading, refetch } = useApiResource<AssistConfigRead>(
    user ? assistConfigPath() : null,
  );
  return (
    <AssistConfigContext.Provider
      value={{
        config: data,
        enabled: data?.enabled === true,
        loading: !!user && loading,
        refresh: refetch,
      }}
    >
      {children}
    </AssistConfigContext.Provider>
  );
}

export function useAssistConfig(): AssistConfigValue {
  return useContext(AssistConfigContext);
}
