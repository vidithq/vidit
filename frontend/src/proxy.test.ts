import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";

import { CSRF_COOKIE } from "@/lib/api-constants";
import { config, proxy } from "./proxy";

function req(path: string, signedIn = false): NextRequest {
  const headers = new Headers({ host: "localhost:3000" });
  if (signedIn) headers.set("cookie", `${CSRF_COOKIE}=token`);
  return new NextRequest(`http://localhost:3000${path}`, { headers });
}

describe("proxy source route access", () => {
  it("allows anonymous reads of /sources/<id>", () => {
    const res = proxy(req("/sources/550e8400-e29b-41d4-a716-446655440000"));
    expect(res.headers.get("location")).toBeNull();
  });

  it("redirects signed-out visits to /sources/new and /sources/<id>/edit to login", () => {
    const createRes = proxy(req("/sources/new"));
    expect(createRes.headers.get("location")).toBe(
      "http://localhost:3000/login?next=%2Fsources%2Fnew",
    );

    const editRes = proxy(req("/sources/550e8400-e29b-41d4-a716-446655440000/edit"));
    expect(editRes.headers.get("location")).toBe(
      "http://localhost:3000/login?next=%2Fsources%2F550e8400-e29b-41d4-a716-446655440000%2Fedit",
    );
  });

  it("allows signed-in visits to /sources/new and /sources/<id>/edit", () => {
    expect(proxy(req("/sources/new", true)).headers.get("location")).toBeNull();
    expect(
      proxy(req("/sources/550e8400-e29b-41d4-a716-446655440000/edit", true)).headers.get("location"),
    ).toBeNull();
  });
});

describe("proxy profile drafts route access", () => {
  it("keeps public analyst profile pages accessible signed out", () => {
    expect(proxy(req("/profile/ana")).headers.get("location")).toBeNull();
  });

  it("redirects signed-out visits to /profile/<username>/drafts to login", () => {
    expect(proxy(req("/profile/ana/drafts")).headers.get("location")).toBe(
      "http://localhost:3000/login?next=%2Fprofile%2Fana%2Fdrafts",
    );
    expect(proxy(req("/profile/ana/drafts?id=d1")).headers.get("location")).toBe(
      "http://localhost:3000/login?next=%2Fprofile%2Fana%2Fdrafts%3Fid%3Dd1",
    );
  });

  it("allows signed-in visits to /profile/<username>/drafts", () => {
    expect(proxy(req("/profile/ana/drafts", true)).headers.get("location")).toBeNull();
  });
});

describe("proxy assist route access", () => {
  it("allows anonymous reads of /assist/<uuid>", () => {
    const res = proxy(req("/assist/550e8400-e29b-41d4-a716-446655440000"));
    expect(res.headers.get("location")).toBeNull();
  });

  it("redirects signed-out visits to /assist and non-uuid assist paths to login", () => {
    expect(proxy(req("/assist")).headers.get("location")).toBe(
      "http://localhost:3000/login?next=%2Fassist",
    );
    expect(proxy(req("/assist/new")).headers.get("location")).toBe(
      "http://localhost:3000/login?next=%2Fassist%2Fnew",
    );
    expect(
      proxy(req("/assist/550e8400-e29b-41d4-a716-446655440000/edit")).headers.get("location"),
    ).toBe(
      "http://localhost:3000/login?next=%2Fassist%2F550e8400-e29b-41d4-a716-446655440000%2Fedit",
    );
  });

  it("allows signed-in visits to /assist", () => {
    expect(proxy(req("/assist", true)).headers.get("location")).toBeNull();
  });
});

describe("proxy guide route access", () => {
  it.each(["/guide", "/guide/tour", "/guide/submit", "/guide/assist", "/guide/records"])(
    "redirects signed-out visits to %s to login",
    (path) => {
      expect(proxy(req(path)).headers.get("location")).toBe(
        `http://localhost:3000/login?next=${encodeURIComponent(path)}`,
      );
    },
  );

  it.each(["/guide", "/guide/tour", "/guide/submit", "/guide/assist", "/guide/records"])(
    "allows signed-in visits to %s",
    (path) => {
      expect(proxy(req(path, true)).headers.get("location")).toBeNull();
    },
  );

  it.each(["/methodology", "/import", "/bot"])(
    "keeps public reference page %s accessible signed out",
    (path) => {
      expect(proxy(req(path)).headers.get("location")).toBeNull();
    },
  );
});

describe("proxy static asset matcher", () => {
  const matcherRe = new RegExp(`^${config.matcher[0]}$`);

  it("bypasses public landing specimen assets", () => {
    expect(matcherRe.test("/landing/example-source.mp4")).toBe(false);
    expect(matcherRe.test("/landing/example-proof.webp")).toBe(false);
    expect(matcherRe.test("/landing/example-author.webp")).toBe(false);
    expect(matcherRe.test("/landing/example-source-poster.webp")).toBe(false);
  });

  it("still intercepts protected application routes", () => {
    expect(matcherRe.test("/submit")).toBe(true);
    expect(matcherRe.test("/landing-extra")).toBe(true);
  });
});
