import type { Conflict, Tag } from "@/types";

export const tagRow = (overrides: Partial<Tag> = {}): Tag => ({
  id: "t1",
  name: "Drone",
  ...overrides,
});

export const TAGS: Tag[] = [tagRow()];

export const conflictRow = (overrides: Partial<Conflict> = {}): Conflict => ({
  id: "c1",
  name: "Russian invasion of Ukraine",
  wikidata_id: "Q110999040",
  start_year: 2022,
  end_year: null,
  is_ongoing: true,
  tier: "major",
  ...overrides,
});

export const CONFLICTS: Conflict[] = [conflictRow()];
