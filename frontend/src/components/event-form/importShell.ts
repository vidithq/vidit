import type { ReactNode } from "react";

/** How an import entry fills its page: the submit button for the actions, the entry for the body. */
export type ImportShell = (slots: {
  actions: ReactNode;
  body: ReactNode;
  column?: "reading" | "wide";
}) => ReactNode;
