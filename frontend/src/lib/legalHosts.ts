import { parseHttp } from "./format";

export interface LegalHost {
  name: string;
  role: string;
  address: string;
  site?: string;
}

function readRequiredString(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function readOptionalSite(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const trimmed = value.trim();
  if (!trimmed) return undefined;
  return parseHttp(trimmed) ? trimmed : undefined;
}

export function parseLegalHosts(raw: string | undefined): LegalHost[] {
  if (!raw?.trim()) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return [];
  }
  if (!Array.isArray(parsed)) return [];
  const hosts: LegalHost[] = [];
  for (const item of parsed) {
    if (typeof item !== "object" || item === null) continue;
    const record = item as Record<string, unknown>;
    const name = readRequiredString(record.name);
    const role = readRequiredString(record.role);
    const address = readRequiredString(record.address);
    if (!name || !role || !address) continue;
    const site = readOptionalSite(record.site);
    hosts.push(site ? { name, role, address, site } : { name, role, address });
  }
  return hosts;
}

/** Hosting providers configured via `NEXT_PUBLIC_LEGAL_HOSTS`. Static env read
 *  so Next.js inlines the value into client and server bundles at build time. */
export function getLegalHosts(): LegalHost[] {
  return parseLegalHosts(process.env.NEXT_PUBLIC_LEGAL_HOSTS);
}
