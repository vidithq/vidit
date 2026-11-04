import { apiFetch } from "./api";
import type { components } from "./api-types";

export type ApiToken = components["schemas"]["ApiTokenRead"];

/** The mint response: the one read that carries the secret, in `token`. */
export type ApiTokenCreated = components["schemas"]["ApiTokenCreated"];

export type ApiTokenList = components["schemas"]["ApiTokenList"];

export const API_TOKENS_PATH = "/auth/tokens";

/** Mint a personal API token. Refused with `token_limit` once the account holds ten. */
export function createApiToken(name: string): Promise<ApiTokenCreated> {
  return apiFetch<ApiTokenCreated>(API_TOKENS_PATH, {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

export function revokeApiToken(id: string): Promise<void> {
  return apiFetch<void>(`${API_TOKENS_PATH}/${id}`, { method: "DELETE" });
}
