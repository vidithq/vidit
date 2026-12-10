"use client";

import { AuthProvider } from "@/contexts/AuthContext";
import { AssistConfigProvider } from "@/contexts/AssistConfigContext";
import { MapStateProvider } from "@/contexts/MapStateContext";
import { DraftsProvider } from "@/contexts/DraftsContext";
import { NotificationsProvider } from "@/contexts/NotificationsContext";
import PathTracker from "@/components/PathTracker";
import PreferencesSync from "@/components/PreferencesSync";

export function Providers({ children }: { children: React.ReactNode }) {
  return (
    <AuthProvider>
      <AssistConfigProvider>
        <DraftsProvider>
          <NotificationsProvider>
            <MapStateProvider>
              <PathTracker />
              <PreferencesSync />
              {children}
            </MapStateProvider>
          </NotificationsProvider>
        </DraftsProvider>
      </AssistConfigProvider>
    </AuthProvider>
  );
}
