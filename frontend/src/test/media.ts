import type { Media } from "@/types";

export const mediaItem = (overrides: Partial<Media> = {}): Media => ({
  id: "m1",
  role: "source",
  kind: "image",
  storage_url: "/media/a.jpg",
  original_filename: "a.jpg",
  sha256: "0".repeat(64),
  ...overrides,
});
