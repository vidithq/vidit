import { describe, it, expect } from "vitest";
import { nextCursor, withCursor } from "./pagination";

describe("withCursor", () => {
  it("returns base unchanged when cursor is null", () => {
    expect(withCursor("/admin/invite-codes", null)).toBe("/admin/invite-codes");
    expect(withCursor("/admin/assist-runs?limit=30", null)).toBe("/admin/assist-runs?limit=30");
  });

  it("appends cursor with ? when base has no query string", () => {
    expect(withCursor("/admin/invite-codes", "abc+1/2")).toBe(
      "/admin/invite-codes?cursor=abc%2B1%2F2"
    );
  });

  it("appends cursor with & when base already has query parameters", () => {
    expect(withCursor("/admin/assist-runs?limit=30", "abc+1/2")).toBe(
      "/admin/assist-runs?limit=30&cursor=abc%2B1%2F2"
    );
    expect(withCursor("/admin/audit-log?limit=20&scope=admin", "cur1")).toBe(
      "/admin/audit-log?limit=20&scope=admin&cursor=cur1"
    );
  });
});

describe("nextCursor", () => {
  it("pulls the cursor out of a rel=next link", () => {
    expect(
      nextCursor('<https://api.example.org/api/v1/events?limit=2&cursor=abc123>; rel="next"')
    ).toBe("abc123");
  });

  it("keeps the cursor whole when it carries base64url padding characters", () => {
    const cursor = "WyIyMDI2LTA4LTExVDEwOjAwOjAwKzAwOjAwIiwiZi0xIl0";
    expect(nextCursor(`<https://api.example.org/api/v1/events?cursor=${cursor}>; rel="next"`)).toBe(
      cursor
    );
  });

  it("keeps a link whose URL carries commas", () => {
    // The next-page URL repeats every filter, and `bbox` is four comma-separated floats:
    // splitting on `,` shredded it.
    expect(
      nextCursor(
        '<https://a.test/events?bbox=-90,-180,90,180&cursor=abc>; rel="next"'
      )
    ).toBe("abc");
  });

  it("reads the next relation out of a multi-relation header", () => {
    expect(
      nextCursor('<https://a.test/x?cursor=p>; rel="prev", <https://a.test/x?cursor=n>; rel="next"')
    ).toBe("n");
  });

  it("returns null when there is no header, no next relation, or no cursor", () => {
    // The three ways a page says "nothing more to ask for".
    expect(nextCursor(null)).toBeNull();
    expect(nextCursor('<https://a.test/x?cursor=p>; rel="prev"')).toBeNull();
    expect(nextCursor('<https://a.test/x>; rel="next"')).toBeNull();
  });

  it("returns null for a header it cannot parse", () => {
    expect(nextCursor("garbage")).toBeNull();
    expect(nextCursor('<not a url>; rel="next"')).toBeNull();
  });
});
