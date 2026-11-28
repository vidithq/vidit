import { describe, expect, it } from "vitest";

import { MAX_GIF_FRAMES } from "@/lib/mediaTypes";
import { tinyGif } from "@/test/gif";
import { gifFrameCount, gifRefusal, gifSplitFrames } from "./proofImages";

describe("gifFrameCount", () => {
  it.each([1, 4, 7])("counts the %i frames of a GIF", (frames) => {
    expect(gifFrameCount(tinyGif(frames))).toBe(frames);
  });

  it("reads no GIF out of other bytes or a GIF with no frame", () => {
    expect(gifFrameCount(new TextEncoder().encode("not a gif"))).toBeNull();
    expect(gifFrameCount(tinyGif(0))).toBeNull();
  });

  it("counts the frames before a truncation inside the last one", () => {
    const whole = tinyGif(3);
    expect(gifFrameCount(whole.subarray(0, whole.length - 25))).toBe(2);
  });
});

describe("gifRefusal", () => {
  it("takes a GIF up to the frame cap and words the refusal past it", () => {
    expect(gifRefusal(6, MAX_GIF_FRAMES)).toBeNull();
    expect(gifRefusal(7, MAX_GIF_FRAMES)).toBe(
      "This GIF holds 7 frames, and a GIF may hold at most 6. Insert a GIF of 6 frames or fewer.",
    );
    expect(gifRefusal(null, MAX_GIF_FRAMES)).toBe("Could not read this GIF. Insert a valid GIF file.");
  });
});

describe("gifSplitFrames", () => {
  const file = (bytes: BlobPart, type = "image/gif") => new File([bytes], "scan.gif", { type });

  it.each([2, MAX_GIF_FRAMES])("names the %i frames a GIF splits into", async (frames) => {
    expect(await gifSplitFrames(file(tinyGif(frames)))).toBe(frames);
  });

  it.each([
    ["a GIF of one frame", file(tinyGif(1))],
    ["a GIF past the frame cap", file(tinyGif(MAX_GIF_FRAMES + 1))],
    ["an unreadable GIF", file("not a gif")],
    ["a file that is not a GIF", file(tinyGif(3), "image/png")],
  ])("names no split for %s", async (_name, picked) => {
    expect(await gifSplitFrames(picked)).toBeNull();
  });
});
