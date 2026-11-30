import { useState } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";
import { eventDetail, source } from "@/test/eventDetail";

vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

const calls: { path: string; method: string }[] = [];
let links: unknown[];
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  apiFetch: (path: string, options?: RequestInit) => {
    calls.push({ path, method: options?.method ?? "GET" });
    if (path.endsWith("/site-links")) return Promise.resolve(links);
    if (path.startsWith("/sites/suggestions"))
      return Promise.resolve([{ id: "s2", name: "Site Bravo", kind: "depot", distance_m: 640 }]);
    return Promise.resolve(undefined);
  },
}));

import type { EventDetail } from "@/types";
import { useEventSites } from "./useEventSites";
import { pickOption } from "@/test/options";

const ALPHA = { id: "s1", name: "Site Alpha", kind: "airbase" };

/** Stand-in for the overflow menu hosting `linkPanel`, plus the side column block. */
function Harness({ event }: { event: EventDetail }) {
  const { block, linkPanel } = useEventSites(event);
  const [open, setOpen] = useState(false);
  return (
    <>
      <div role="group" aria-label="Event actions">
        {linkPanel && (
          <button type="button" onClick={() => setOpen(true)}>
            Link site
          </button>
        )}
      </div>
      {open && linkPanel?.(() => setOpen(false))}
      {block}
    </>
  );
}

async function renderBlock(event = eventDetail("e1", "Strike on the apron")) {
  await act(async () => {
    render(<Harness event={event} />);
  });
}

const row = () => screen.getByRole("group", { name: "Event actions" });

beforeEach(() => {
  calls.length = 0;
  links = [{ site: ALPHA, effect: "damage", linked_at: "2026-01-01T00:00:00Z" }];
});

describe("useEventSites", () => {
  it("shows a reader the live link and its effect, with no controls", async () => {
    await renderBlock();
    expect(screen.getByRole("heading", { name: /^Linked sites/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Site Alpha" })).toBeInTheDocument();
    expect(screen.getByText("Damage")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Link site" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Unlink from Site Alpha" })).not.toBeInTheDocument();
  });

  it("renders nothing for a reader when the event has no link", async () => {
    links = [];
    await renderBlock();
    expect(screen.queryByText("Linked sites")).not.toBeInTheDocument();
  });

  it("gives the owner Link site panel access, and no block before a link exists", async () => {
    authState.user = userRow();
    links = [];
    await renderBlock();
    expect(row()).toContainElement(screen.getByRole("button", { name: "Link site" }));
    expect(screen.queryByText("Linked sites")).not.toBeInTheDocument();
  });

  it("offers no link on an event that is not published", async () => {
    authState.user = userRow();
    await renderBlock({ ...eventDetail("e1", "Strike on the apron"), status: "detected" });
    expect(screen.queryByRole("button", { name: "Link site" })).not.toBeInTheDocument();
  });

  it("leaves the owner's rows without controls: the edit form changes the links", async () => {
    authState.user = userRow();
    await renderBlock();
    expect(screen.getByRole("link", { name: "Site Alpha" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Unlink|Change the effect/ })).not.toBeInTheDocument();
  });

  it("links the owner's event to a suggested site with the picked effect", async () => {
    authState.user = userRow();
    await renderBlock();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Link site" }));
    });
    fireEvent.click(screen.getByRole("button", { name: /Site Bravo/ }));
    expect(screen.getByRole("button", { name: "Remove Site Bravo" })).toBeInTheDocument();
    expect(screen.getByText(/640 m from the event/)).toBeInTheDocument();
    // No effect is picked for the analyst: the link waits for one.
    expect(screen.getByRole("button", { name: "Link" })).toBeDisabled();
    pickOption("Effect on the site", "Destruction");
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Link" }));
    });
    expect(calls).toContainEqual({ path: "/events/e1/site-links", method: "POST" });
    // The event has no satellite source, so nothing is filed on the site.
    expect(calls.some((c) => c.method !== "GET" && c.path.startsWith("/sites/"))).toBe(false);
  });

  it("files the event's satellite source on the site when the owner asks", async () => {
    authState.user = userRow();
    const satellite = source({
      id: "sat",
      capture_device: "satellite",
      role: "indirect",
      captured_at: "2026-03-15T10:20:00Z",
      media: { id: "m1", role: "source", storage_url: "", kind: "image", sha256: "", original_filename: "a.jpg" },
    });
    await renderBlock({ ...eventDetail("e1", "Strike on the apron"), sources: [source(), satellite] });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Link site" }));
    });
    fireEvent.click(screen.getByRole("button", { name: /Site Bravo/ }));
    pickOption("Effect on the site", "Damage");
    fireEvent.click(screen.getByRole("switch", { name: "Also file source 2 on the site" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Link" }));
    });
    expect(calls).toContainEqual({ path: "/sites/s2/sources", method: "POST" });
  });
});
