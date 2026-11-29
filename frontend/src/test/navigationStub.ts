import { vi } from "vitest";

export const push = vi.fn();
export const replace = vi.fn();
export const back = vi.fn();
export const notFound = vi.fn((): never => {
  throw new Error("NEXT_NOT_FOUND");
});
export const redirect = vi.fn();

export const navState = {
  params: {} as Record<string, string | string[] | undefined>,
  pathname: "/",
  search: "" as string | URLSearchParams,
};

let cachedQuery: { raw: string; params: URLSearchParams } | null = null;

export function resetNavigationStub(): void {
  navState.params = {};
  navState.pathname = "/";
  navState.search = "";
  cachedQuery = null;
}

const router = { push, replace, back };

/** Stands in for `next/navigation` with configurable router, params, pathname, search params,
 *  `notFound`, and `redirect` spies. Mock it with
 *  `vi.mock("next/navigation", () => import("@/test/navigationStub"))`. */
export const useRouter = () => router;
export const useParams = () => navState.params;
export const usePathname = () => navState.pathname;
export const useSearchParams = () => {
  if (typeof navState.search !== "string") return navState.search;
  if (!cachedQuery || cachedQuery.raw !== navState.search) {
    cachedQuery = { raw: navState.search, params: new URLSearchParams(navState.search) };
  }
  return cachedQuery.params;
};
