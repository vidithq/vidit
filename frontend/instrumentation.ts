// Next.js instrumentation hook: fires once per runtime boot for the Node.js
// and Edge runtimes. The client bundle has its own entry
// (`instrumentation-client.ts`) that Next.js + `withSentryConfig` wire up
// automatically.
import * as Sentry from "@sentry/nextjs";

import { SENTRY_DATA_COLLECTION } from "./src/lib/sentry";

export async function register() {
  if (
    process.env.NEXT_RUNTIME === "nodejs" ||
    process.env.NEXT_RUNTIME === "edge"
  ) {
    const dsn = process.env.SENTRY_DSN ?? process.env.NEXT_PUBLIC_SENTRY_DSN;
    if (dsn) {
      Sentry.init({
        dsn,
        environment: process.env.SENTRY_ENVIRONMENT ?? "development",
        tracesSampleRate: Number(process.env.SENTRY_TRACES_SAMPLE_RATE ?? 0),
        dataCollection: SENTRY_DATA_COLLECTION,
      });
    }
  }
}

// `onRequestError` is Next.js 15+'s hook for errors thrown by *nested* React
// Server Components: the regular `app/error.tsx` boundary only catches
// errors in the leaf route's render, so a throw deep inside a nested RSC tree
// would surface to the user without ever reaching Sentry. The plain
// re-export shape is what `@sentry/nextjs` documents
// (https://docs.sentry.io/platforms/javascript/guides/nextjs/manual-setup/#errors-from-nested-react-server-components).
export const onRequestError = Sentry.captureRequestError;
