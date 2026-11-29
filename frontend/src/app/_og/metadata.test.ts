import { describe, expect, it } from "vitest";

import { staticPageMetadata } from "./metadata";

describe("staticPageMetadata", () => {
  it("preserves the root OpenGraph and Twitter image metadata on static pages", () => {
    const meta = staticPageMetadata({
      path: "/guide",
      title: "Getting started",
      description: "Guide description",
    });

    expect(meta.openGraph?.images).toEqual([
      expect.objectContaining({
        url: "/opengraph-image",
        width: 1200,
        height: 630,
        type: "image/png",
      }),
    ]);
    expect(meta.twitter?.images).toEqual([
      expect.objectContaining({
        url: "/twitter-image",
        width: 1200,
        height: 630,
        type: "image/png",
      }),
    ]);
  });
});
