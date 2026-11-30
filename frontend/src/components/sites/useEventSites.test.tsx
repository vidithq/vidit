import { act, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";
import { eventDetail } from "@/test/eventDetail";

vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

let links: unknown[];
vi.mock("@/lib/api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/api")>()),
  apiFetch: (path: string) => {
    if (path.endsWith("/site-links")) return Promise.resolve(links);
    return Promise.resolve(undefined);
  },
}));

import type { EventDetail } from "@/types";
import { useEventSites } from "./useEventSites";

const ALPHA = { id: "s1", name: "Site Alpha", kind: "airbase" };

function Harness({ event }: { event: EventDetail }) {
  const { block } = useEventSites(event);
  return <>{block}</>;
}

async function renderBlock(event = eventDetail("e1", "Strike on the apron")) {
  await act(async () => {
    render(<Harness event={event} />);
  });
}

beforeEach(() => {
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

  it("renders nothing when the event has no link", async () => {
    links = [];
    await renderBlock();
    expect(screen.queryByText("Linked sites")).not.toBeInTheDocument();
  });

  it("leaves the owner's rows without controls because the edit form manages links", async () => {
    authState.user = userRow();
    await renderBlock();
    expect(screen.getByRole("link", { name: "Site Alpha" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Link site|Unlink|Change the effect/ })).not.toBeInTheDocument();
  });
});
