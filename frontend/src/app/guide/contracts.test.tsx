import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => import("@/test/navigationStub"));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import GuideTourPage from "./tour/page";
import SubmitGuidePage from "./submit/page";
import AssistGuidePage from "./assist/page";
import RecordsGuidePage from "./records/page";
import ImportGuidePage from "../import/page";
import BotGuidePage from "../bot/page";
import MethodologyPage from "../methodology/page";

const PAGES = {
  "/guide/tour": GuideTourPage,
  "/guide/submit": SubmitGuidePage,
  "/guide/assist": AssistGuidePage,
  "/guide/records": RecordsGuidePage,
  "/import": ImportGuidePage,
  "/bot": BotGuidePage,
  "/methodology": MethodologyPage,
} as const;

type GuidePath = keyof typeof PAGES;

// Anchors linked by workflow pages (`guideHref`), redirects (`/archive`), emails, and bots.
const REQUIRED_ANCHORS: readonly [GuidePath, string][] = [
  ["/guide/tour", "layout"],
  ["/guide/tour", "visibility"],
  ["/guide/tour", "reading-an-event"],
  ["/guide/tour", "working-with-others"],
  ["/guide/submit", "prepare"],
  ["/guide/submit", "statuses"],
  ["/guide/submit", "after-publish"],
  ["/guide/assist", "overview"],
  ["/guide/assist", "workspace"],
  ["/guide/assist", "outcomes"],
  ["/guide/assist", "bot"],
  ["/guide/records", "overview"],
  ["/guide/records", "sources"],
  ["/guide/records", "sites"],
  ["/guide/records", "cases"],
  ["/import", "archive"],
  ["/import", "paste"],
  ["/import", "bot"],
  ["/import", "osa"],
  ["/import", "detection"],
  ["/bot", "account"],
  ["/bot", "import"],
  ["/bot", "assist"],
  ["/bot", "clips"],
  ["/bot", "note"],
  ["/bot", "replies"],
];

describe("guide anchor contracts", () => {
  it("resolves every required anchor and every cross-guide hash link", () => {
    const idsByPath = new Map<GuidePath, Set<string>>();
    const crossLinks: { from: GuidePath; target: GuidePath; hash: string }[] = [];

    for (const [route, Component] of Object.entries(PAGES) as [GuidePath, () => React.ReactNode][]) {
      const { container, unmount } = render(<>{Component()}</>);
      const ids = new Set(
        Array.from(container.querySelectorAll("[id]"))
          .map((el) => el.getAttribute("id"))
          .filter((id): id is string => Boolean(id)),
      );
      idsByPath.set(route, ids);

      for (const anchor of Array.from(container.querySelectorAll("a[href]"))) {
        const href = anchor.getAttribute("href") ?? "";
        if (!href.includes("#")) continue;
        const [rawPath, hash] = href.split("#");
        const target = (rawPath || route) as GuidePath;
        if (target in PAGES && hash) {
          crossLinks.push({ from: route, target, hash });
        }
      }
      unmount();
    }

    for (const [route, id] of REQUIRED_ANCHORS) {
      expect(idsByPath.get(route)?.has(id), `Missing #${id} on ${route}`).toBe(true);
    }

    for (const { from, target, hash } of crossLinks) {
      expect(
        idsByPath.get(target)?.has(hash),
        `Broken link from ${from} to ${target}#${hash}`,
      ).toBe(true);
    }
  });
});
