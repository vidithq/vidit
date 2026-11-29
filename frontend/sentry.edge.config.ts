// Edge-runtime Sentry init, loaded by `instrumentation.ts` when NEXT_RUNTIME === "edge".
// Delegates directly to `sentry.server.config.ts` since both read the same env vars and options.
import "./sentry.server.config";
