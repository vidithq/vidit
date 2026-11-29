import path from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Set before the workers start, since a worker cannot change the zone. West of UTC, a date
// rendered in local time falls on the day before, so such a bug fails here on every machine.
process.env.TZ = "America/New_York";

export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    // Each test file runs in its own VM context, so files stay isolated, while
    // the per-file environment setup that took close to half the run under the
    // default pool drops to a few percent. jsdom's unforgeable globals, such
    // as `window.location`, cannot be spied on in a VM context: mock a module
    // seam instead, as `hardNavigate` in `lib/navigation.ts` allows.
    pool: "vmThreads",
    environmentOptions: {
      // Pin the origin so safeNext's same-origin check is deterministic
      // in tests regardless of jsdom's default URL.
      jsdom: { url: "http://localhost:3000" },
    },
    env: {
      // Sentinel, same trick as .github/workflows/ci.yml's build step: lib/api.ts
      // hard-fails on import when unset, but no test sends real traffic.
      NEXT_PUBLIC_API_URL: "https://api.invalid",
    },
    mockReset: true,
    setupFiles: ["./vitest.setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "src"),
    },
  },
});
