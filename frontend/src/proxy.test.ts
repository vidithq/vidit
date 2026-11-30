import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";

import { CSRF_COOKIE } from "@/lib/api-constants";
import { proxy } from "./proxy";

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

  it("redirects signed-out visits to /profile/<username>/drafts and legacy /detections routes to login", () => {
    expect(proxy(req("/profile/ana/drafts")).headers.get("location")).toBe(
      "http://localhost:3000/login?next=%2Fprofile%2Fana%2Fdrafts",
    );
    expect(proxy(req("/profile/ana/drafts?id=d1")).headers.get("location")).toBe(
      "http://localhost:3000/login?next=%2Fprofile%2Fana%2Fdrafts%3Fid%3Dd1",
    );
    expect(proxy(req("/profile/ana/detections")).headers.get("location")).toBe(
      "http://localhost:3000/login?next=%2Fprofile%2Fana%2Fdetections",
    );
    expect(proxy(req("/profile/ana/detections/review")).headers.get("location")).toBe(
      "http://localhost:3000/login?next=%2Fprofile%2Fana%2Fdetections%2Freview",
    );
  });

  it("allows signed-in visits to /profile/<username>/drafts and legacy /detections routes", () => {
    expect(proxy(req("/profile/ana/drafts", true)).headers.get("location")).toBeNull();
    expect(proxy(req("/profile/ana/detections", true)).headers.get("location")).toBeNull();
    expect(proxy(req("/profile/ana/detections/review", true)).headers.get("location")).toBeNull();
  });
});
