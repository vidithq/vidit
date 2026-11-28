import { GIF_MIME, MAX_GIF_FRAMES } from "./mediaTypes";

/** The frame count of a GIF, read from its block structure without decoding a pixel, or `null`
 *  when the bytes are not a readable GIF. Counts what the server's decoder counts: each image
 *  descriptor before the trailer. */
export function gifFrameCount(bytes: Uint8Array): number | null {
  const signature = String.fromCharCode(...bytes.subarray(0, 6));
  if (signature !== "GIF87a" && signature !== "GIF89a") return null;
  const colorTable = (packed: number) => (packed & 0x80 ? 3 * 2 ** ((packed & 0x07) + 1) : 0);
  let at = 13 + colorTable(bytes[10] ?? 0);
  const skipSubBlocks = () => {
    while (at < bytes.length && bytes[at] !== 0) at += bytes[at] + 1;
    at += 1;
  };
  let frames = 0;
  while (at < bytes.length) {
    const block = bytes[at];
    if (block === 0x3b) break;
    if (block === 0x21) {
      at += 2;
      skipSubBlocks();
    } else if (block === 0x2c) {
      at += 10 + colorTable(bytes[at + 9] ?? 0) + 1;
      skipSubBlocks();
      frames += 1;
    } else {
      break;
    }
  }
  return frames > 0 ? frames : null;
}

/** Why the proof editor refuses a GIF, or `null` when it takes it: an unreadable GIF, or one
 *  past `maxFrames` frames. */
export function gifRefusal(frames: number | null, maxFrames: number): string | null {
  if (frames === null) return "Could not read this GIF. Insert a valid GIF file.";
  if (frames <= maxFrames) return null;
  return `This GIF holds ${frames} frames, and a GIF may hold at most ${maxFrames}. Insert a GIF of ${maxFrames} frames or fewer.`;
}

/** How many frames a picked GIF splits into, when it splits into two or more within
 *  `MAX_GIF_FRAMES`: what its media slot names while the split runs. `null` for any other file. */
export async function gifSplitFrames(file: File): Promise<number | null> {
  if (file.type !== GIF_MIME) return null;
  const frames = gifFrameCount(new Uint8Array(await file.arrayBuffer()));
  return frames !== null && frames > 1 && frames <= MAX_GIF_FRAMES ? frames : null;
}
