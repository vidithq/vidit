import fs from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";
import SHOTS from "./shots.json";

const PUBLIC_DIR = path.resolve(process.cwd(), "public");
const MAX_SHOT_BYTES = 150 * 1024;

describe("guide screenshots contract", () => {
  const entries = Object.entries(SHOTS).flatMap(([page, shots]) =>
    Object.entries(shots).map(([id, shot]) => ({
      key: `${page}/${id}`,
      filePath: path.join(PUBLIC_DIR, page, shot.file),
      markers: shot.markers,
    })),
  );

  it("declares at least one screenshot", () => {
    expect(entries.length).toBeGreaterThan(0);
  });

  it.each(entries)("$key exists in public/ and stays under 150 KB", ({ filePath, markers }) => {
    expect(fs.existsSync(filePath)).toBe(true);
    const { size } = fs.statSync(filePath);
    expect(size).toBeGreaterThan(0);
    expect(size).toBeLessThan(MAX_SHOT_BYTES);
    expect(markers.length).toBeGreaterThan(0);
    for (const marker of markers) {
      expect(marker.name.trim().length).toBeGreaterThan(0);
      expect(marker.note.trim().length).toBeGreaterThan(0);
    }
  });
});
