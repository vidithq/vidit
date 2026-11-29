import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ANA, signedInAs } from "@/test/auth";
import { useAuth } from "@/test/authStub";
import { MAX_EVENT_GEOLOCATORS } from "@/lib/geolocatorCredit";
import { eventDetail } from "@/test/eventDetail";

import { apiFetch } from "@/test/apiStub";

const mocks = vi.hoisted(() => ({
  invites: [] as { user: { id: string; username: string }; invited_at: string }[],
  error: null as { title: string | null; message: string; fields: Record<string, string> } | null,
  refetch: vi.fn(),
}));

vi.mock("@/lib/api", () => import("@/test/apiStub"));
vi.mock("@/hooks/useApiResource", () => ({
  useApiResource: () => ({ data: mocks.invites, error: mocks.error, refetch: mocks.refetch }),
}));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import { GeolocatorsByline, useDraftGeolocatorsByline } from "./useGeolocatorsByline";

const BO = { id: "u2", username: "bo" };
const CY = { id: "u3", username: "cy" };

const shared = { ...eventDetail("e1", "Bridge strike"), geolocators: [ANA, BO] };

/** Open the add button's popover and commit `username` with Enter. */
function pick(username: string) {
  const add = screen.getByRole("button", { name: "Invite a geolocator" });
  if (add.getAttribute("aria-expanded") !== "true") fireEvent.click(add);
  const field = within(screen.getByRole("dialog", { name: "Invite a geolocator" })).getByRole(
    "combobox",
  );
  fireEvent.change(field, { target: { value: username } });
  fireEvent.keyDown(field, { key: "Enter" });
}

describe("<GeolocatorsByline>", () => {
  beforeEach(() => {
    useAuth.mockReturnValue(signedInAs("ana", ANA));
    apiFetch.mockResolvedValue(undefined);
    mocks.invites = [{ user: CY, invited_at: "2026-10-15T09:00:00Z" }];
    mocks.error = null;
    mocks.refetch.mockReset();
  });

  it("shows the owner, a co-geolocator and a pending invitation on one line", () => {
    render(<GeolocatorsByline event={shared} onChanged={vi.fn()} />);

    const pictures = screen.getByRole("list", { name: "Co-geolocators" });
    expect(within(pictures).getByRole("link", { name: "bo" })).toBeInTheDocument();
    expect(within(pictures).getByRole("link", { name: "cy, invitation pending" })).toBeInTheDocument();
    // The owner leads the line and has no picture of their own to remove.
    expect(screen.queryByRole("button", { name: "Remove ana" })).toBeNull();
    // Nothing opens in the page: no card, no heading.
    expect(screen.queryByRole("heading")).toBeNull();
  });

  it("removes a co-geolocator on the second click of its trash, with no dialog", async () => {
    const onChanged = vi.fn();
    render(<GeolocatorsByline event={shared} onChanged={onChanged} />);

    const remove = screen.getByRole("button", { name: "Remove bo" });
    expect(remove.querySelector("svg.lucide-trash-2, svg.lucide-trash2")).not.toBeNull();
    fireEvent.click(remove);
    expect(apiFetch).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove bo" }));
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/events/e1/geolocators/bo", { method: "DELETE" }),
    );
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it("withdraws an invitation at once from its cross", async () => {
    render(<GeolocatorsByline event={shared} onChanged={vi.fn()} />);

    const withdraw = screen.getByRole("button", { name: "Withdraw the invitation of cy" });
    expect(withdraw.querySelector("svg.lucide-x")).not.toBeNull();
    fireEvent.click(withdraw);
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/events/e1/geolocator-invites/cy", {
        method: "DELETE",
      }),
    );
  });

  it("shows a refused removal under the byline", async () => {
    apiFetch.mockRejectedValue(new Error("Not your event"));
    render(<GeolocatorsByline event={shared} onChanged={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Withdraw the invitation of cy" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Not your event");
  });

  it("states the geolocator limit where the owner invites", () => {
    render(<GeolocatorsByline event={shared} onChanged={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: "Invite a geolocator" }));
    expect(screen.getByRole("dialog", { name: "Invite a geolocator" })).toHaveTextContent(
      `at most ${MAX_EVENT_GEOLOCATORS} geolocators`,
    );
  });

  it("invites from the popover, which closes once the invitation lands", async () => {
    render(<GeolocatorsByline event={shared} onChanged={vi.fn()} />);

    pick("dee");
    await waitFor(() =>
      expect(apiFetch).toHaveBeenCalledWith("/events/e1/geolocator-invites", {
        method: "POST",
        body: JSON.stringify({ username: "dee" }),
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("keeps the popover open on a refusal and says why", async () => {
    apiFetch.mockRejectedValue(new Error("No analyst with that username"));
    render(<GeolocatorsByline event={shared} onChanged={vi.fn()} />);

    pick("nobody");
    const dialog = screen.getByRole("dialog", { name: "Invite a geolocator" });
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("No analyst with that username");
  });

  it("refuses a pick past the cap without asking the server", () => {
    // The owner, bo, cy pending, and seven more pending: ten held.
    mocks.invites = [CY, ...Array.from({ length: 7 }, (_, i) => ({ id: `p${i}`, username: `p${i}` }))].map(
      (user) => ({ user, invited_at: "2026-10-15T09:00:00Z" }),
    );
    render(<GeolocatorsByline event={shared} onChanged={vi.fn()} />);

    pick("dee");
    expect(screen.getByRole("alert")).toHaveTextContent(`at most ${MAX_EVENT_GEOLOCATORS} geolocators`);
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("surfaces invite fetch errors with Retry and clears stale invite errors on query edit or close", async () => {
    mocks.error = { title: "Server fault", message: "Could not load invites.", fields: {} };
    render(<GeolocatorsByline event={shared} onChanged={vi.fn()} />);

    expect(screen.getByRole("alert")).toHaveTextContent("Could not load invites.");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(mocks.refetch).toHaveBeenCalledTimes(1);

    mocks.error = null;
    apiFetch.mockRejectedValueOnce(new Error("No analyst with that username"));
    pick("nobody");
    const dialog = screen.getByRole("dialog", { name: "Invite a geolocator" });
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("No analyst with that username");

    // Editing the query clears the stale refusal.
    const field = within(dialog).getByRole("combobox");
    fireEvent.change(field, { target: { value: "d" } });
    expect(within(dialog).queryByRole("alert")).toBeNull();

    // Closing the popover clears any stale refusal before reopening.
    apiFetch.mockRejectedValueOnce(new Error("No analyst with that username"));
    fireEvent.keyDown(field, { key: "Enter" });
    expect(await within(dialog).findByRole("alert")).toHaveTextContent("No analyst with that username");
    fireEvent.keyDown(document, { key: "Escape" });
    fireEvent.click(screen.getByRole("button", { name: "Invite a geolocator" }));
    expect(within(screen.getByRole("dialog", { name: "Invite a geolocator" })).queryByRole("alert")).toBeNull();
  });
});

function Draft({ onInvitees }: { onInvitees: (names: string[]) => void }) {
  const { byline, invitees } = useDraftGeolocatorsByline();
  onInvitees(invitees);
  return <>{byline}</>;
}

describe("useDraftGeolocatorsByline", () => {
  beforeEach(() => {
    useAuth.mockReturnValue(signedInAs("ana", ANA));
  });

  it("collects the picks in the byline, sends nothing, and removes a pick at once", () => {
    let invitees: string[] = [];
    render(<Draft onInvitees={(names) => (invitees = names)} />);

    pick("dee");
    pick("eve");
    expect(invitees).toEqual(["dee", "eve"]);
    expect(screen.getByRole("img", { name: "dee, invited when you publish" })).toBeInTheDocument();
    expect(apiFetch).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Remove eve" }));
    expect(invitees).toEqual(["dee"]);
  });

  it("refuses yourself and a repeat in the popover", () => {
    render(<Draft onInvitees={() => {}} />);

    pick("ana");
    expect(screen.getByRole("alert")).toHaveTextContent("already a geolocator");
    pick("dee");
    pick("dee");
    expect(screen.getByRole("alert")).toHaveTextContent("already invited");
  });

  it("stops at the cap, the reader included", () => {
    let invitees: string[] = [];
    render(<Draft onInvitees={(names) => (invitees = names)} />);

    for (let i = 1; i < MAX_EVENT_GEOLOCATORS; i++) pick(`p${i}`);
    expect(invitees).toHaveLength(MAX_EVENT_GEOLOCATORS - 1);
    pick("one-more");
    expect(screen.getByRole("alert")).toHaveTextContent(`at most ${MAX_EVENT_GEOLOCATORS} geolocators`);
    expect(invitees).toHaveLength(MAX_EVENT_GEOLOCATORS - 1);
  });
});
