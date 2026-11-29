import type { Conflict } from "@/types";

// The conflict escape row's name. Mirrors backend
// `alembic/versions/g5i7k9m1o3q5_baseline.py` `CONFLICT_ESCAPE_NAME`; change both.
export const CONFLICT_OTHER_NAME = "Other";

/**
 * Display label: the name plus its years ("Name (2014-present)", "Name (1982)", "Name
 * (1990-1991)"). The suffix is skipped with no start year or when the name already carries a
 * 4-digit year (Wikipedia names). Years are rendered here, never stored in the name.
 */
export function conflictLabel(c: Conflict): string {
  if (c.start_year === null || /\d{4}/.test(c.name)) return c.name;
  const end = c.is_ongoing ? "present" : c.end_year;
  const suffix =
    end === null || end === c.start_year
      ? `${c.start_year}`
      : `${c.start_year}-${end}`;
  return `${c.name} (${suffix})`;
}

export function conflictOption(c: Conflict) {
  return { value: c.id, label: conflictLabel(c) };
}

// Wikipedia death-toll tier ranking; rows without a tier (historical or
// manual entries) sort after all tiered ones.
const TIER_RANK: Record<NonNullable<Conflict["tier"]>, number> = {
  major: 0,
  minor: 1,
  conflict: 2,
};

/**
 * Referential display order: tier rank (major < minor < conflict < none), then name; "Other"
 * is pinned last. The server orders ongoing-then-name, so this runs client side. Returns a
 * new array.
 */
export function sortConflicts(list: Conflict[]): Conflict[] {
  return [...list].sort((a, b) => {
    const aOther = a.name === CONFLICT_OTHER_NAME;
    const bOther = b.name === CONFLICT_OTHER_NAME;
    if (aOther !== bOther) return aOther ? 1 : -1;
    const rank =
      (a.tier === null ? 3 : TIER_RANK[a.tier]) -
      (b.tier === null ? 3 : TIER_RANK[b.tier]);
    if (rank !== 0) return rank;
    return a.name.localeCompare(b.name);
  });
}
