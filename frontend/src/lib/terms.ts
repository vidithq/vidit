import { apiFetch } from "./api";
import type { components } from "./api-types";
import type { User } from "@/types";

/** `GET /terms`: the Terms of Service in force, or `null` on an instance without terms. */
export type Terms = components["schemas"]["TermsRead"];

export const TERMS_PATH = "/terms";

export function acceptTerms(version: string): Promise<User> {
  return apiFetch<User>(`${TERMS_PATH}/acceptance`, {
    method: "POST",
    body: JSON.stringify({ version }),
  });
}
