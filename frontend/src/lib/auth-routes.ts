// Auth-flow routes: `<Sidebar>` and `<BetaBanner>` hide here so sign-in and register render
// without chrome, and `proxy.ts` includes the same prefixes in `PUBLIC_PREFIXES`.
export const AUTH_ROUTE_PREFIXES = [
  "/login",
  "/register",
  "/registration-pending",
  "/confirm-registration",
  "/resend-confirmation",
  "/forgot-password",
  "/reset-password",
] as const;

export function isAuthRoute(pathname: string): boolean {
  return AUTH_ROUTE_PREFIXES.some((prefix) => pathname.startsWith(prefix));
}
